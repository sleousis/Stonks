"""``s3``: any S3-compatible bucket (Backblaze B2, Cloudflare R2, AWS S3)
through ``boto3``. No ``boto3`` type leaves this module.

Keys come from ``STONKS_OFFSITE_ACCESS_KEY_ID`` and
``STONKS_OFFSITE_SECRET_ACCESS_KEY`` only, never TOML. Give the key access
to this one bucket. B2 and R2 do not take the newer default checksum
headers of ``boto3``, so they are sent only when an operation needs them.

With ``lock_days`` (REQ-OPS-BAK-15) every upload is locked with S3 Object
Lock for that many days, so the key that wrote a copy cannot remove it. The
bucket must be created with Object Lock on, which also turns on
versioning: a delete then removes every version of the key, so a pruned
copy leaves nothing hidden behind once its lock ends.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.ops.offsite.store import ObjectInfo, ObjectStore, ObjectStoreError, register_store

if TYPE_CHECKING:
    from stonks.ops.config import OffsiteConfig

ACCESS_KEY_ENV = "STONKS_OFFSITE_ACCESS_KEY_ID"
SECRET_KEY_ENV = "STONKS_OFFSITE_SECRET_ACCESS_KEY"

_PART = 64 << 20


@register_store("s3")
class S3ObjectStore(ObjectStore):
    def __init__(
        self,
        client: Any,
        bucket: str,
        *,
        endpoint: str | None = None,
        lock_days: int = 0,
        lock_mode: str = "compliance",
    ) -> None:
        self._client = client
        self.bucket = bucket
        self._endpoint = endpoint
        self.lock_days = lock_days
        self.lock_mode = lock_mode
        self._lock_checked = False

    @classmethod
    def from_config(cls, config: OffsiteConfig, environ: Mapping[str, str]) -> S3ObjectStore:
        import boto3
        from botocore.config import Config

        if not config.bucket:
            raise ObjectStoreError("[backup.offsite] store 's3' needs a bucket")
        access = (environ.get(ACCESS_KEY_ENV) or "").strip()
        secret = (environ.get(SECRET_KEY_ENV) or "").strip()
        if not access or not secret:
            raise ObjectStoreError(
                f"set {ACCESS_KEY_ENV} and {SECRET_KEY_ENV} (a key for this bucket only) "
                "in the environment or .env"
            )
        client = boto3.client(
            "s3",
            endpoint_url=config.endpoint_url,
            region_name=config.region,
            aws_access_key_id=access,
            aws_secret_access_key=secret,
            config=Config(
                signature_version="s3v4",
                retries={"max_attempts": 6, "mode": "standard"},
                connect_timeout=20,
                read_timeout=120,
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        return cls(
            client,
            config.bucket,
            endpoint=config.endpoint_url,
            lock_days=config.lock_days,
            lock_mode=config.lock_mode,
        )

    def _transfer(self) -> Any:
        from boto3.s3.transfer import TransferConfig

        return TransferConfig(multipart_threshold=_PART, multipart_chunksize=_PART)

    def _call(self, what: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
        from boto3.exceptions import Boto3Error
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return fn(*args, **kwargs)
        except (ClientError, Boto3Error) as exc:
            # A managed upload raises an error of boto3 itself, and only the
            # refusal it was raised from names the reason.
            cause = exc if isinstance(exc, ClientError) else exc.__context__
            code = (
                cause.response.get("Error", {}).get("Code", "error")
                if isinstance(cause, ClientError)
                else type(cause or exc).__name__
            )
            raise ObjectStoreError(f"{what} failed at {self.describe()}: {code}") from None
        except BotoCoreError as exc:
            raise ObjectStoreError(
                f"{what} failed at {self.describe()}: {type(exc).__name__}"
            ) from None

    def _check_lock(self) -> None:
        """Refuse to upload when a lock is asked for but the bucket has no
        Object Lock: the copy would look safe and not be."""
        if self._lock_checked:
            return
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            conf = self._client.get_object_lock_configuration(Bucket=self.bucket)
            enabled = conf.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled")
        except ClientError:
            enabled = None
        except BotoCoreError as exc:
            raise ObjectStoreError(
                f"lock check failed at {self.describe()}: {type(exc).__name__}"
            ) from None
        if enabled != "Enabled":
            raise ObjectStoreError(
                f"{self.describe()} has no Object Lock, so lock_days cannot protect the copy:"
                " create a bucket with Object Lock on, or set lock_days = 0"
            )
        self._lock_checked = True

    def upload(self, key: str, source: Path) -> None:
        if self.lock_days:
            self._check_lock()
        # A multipart upload becomes visible only when it completes.
        self._call(
            "upload",
            self._client.upload_file,
            str(source),
            self.bucket,
            key,
            Config=self._transfer(),
        )
        if self.lock_days:
            until = SYSTEM_CLOCK.now() + timedelta(days=self.lock_days)
            try:
                self._call(
                    "lock",
                    self._client.put_object_retention,
                    Bucket=self.bucket,
                    Key=key,
                    Retention={"Mode": self.lock_mode.upper(), "RetainUntilDate": until},
                )
            except ObjectStoreError as failed:
                # The next push skips a copy that is already there, so one
                # left unlocked would never get its lock. Take it back, and
                # the next push sends and locks it again.
                try:
                    self.delete(key)
                except ObjectStoreError as stuck:
                    raise ObjectStoreError(
                        f"{failed}. The copy {key} is in the bucket without its lock and could"
                        f" not be removed ({stuck}). Delete it by hand, then push again"
                    ) from None
                raise

    def download(self, key: str, dest: Path) -> None:
        self._call(
            "download",
            self._client.download_file,
            self.bucket,
            key,
            str(dest),
            Config=self._transfer(),
        )

    def list(self, prefix: str) -> list[ObjectInfo]:
        out: list[ObjectInfo] = []
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            page = self._call("list", self._client.list_objects_v2, **kwargs)
            out.extend(
                ObjectInfo(o["Key"], int(o.get("Size", 0)), o.get("LastModified"))
                for o in page.get("Contents", [])
            )
            if not page.get("IsTruncated"):
                return sorted(out, key=lambda o: o.key)
            token = page.get("NextContinuationToken")

    def delete(self, key: str) -> None:
        if not self.lock_days:
            self._call("delete", self._client.delete_object, Bucket=self.bucket, Key=key)
            return
        # A locked bucket is versioned: remove every version and delete
        # marker of this exact key. A version still under its lock refuses.
        page = self._call(
            "list versions", self._client.list_object_versions, Bucket=self.bucket, Prefix=key
        )
        versions = [
            v
            for v in [*page.get("Versions", []), *page.get("DeleteMarkers", [])]
            if v.get("Key") == key
        ]
        for v in versions:
            self._call(
                "delete",
                self._client.delete_object,
                Bucket=self.bucket,
                Key=key,
                VersionId=v["VersionId"],
            )

    def describe(self) -> str:
        where = f" at {self._endpoint}" if self._endpoint else ""
        return f"bucket {self.bucket}{where}"
