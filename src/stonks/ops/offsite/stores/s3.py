"""``s3``: any S3-compatible bucket (Backblaze B2, Cloudflare R2, AWS S3)
through ``boto3``. No ``boto3`` type leaves this module.

Keys come from ``STONKS_OFFSITE_ACCESS_KEY_ID`` and
``STONKS_OFFSITE_SECRET_ACCESS_KEY`` only, never TOML. Give the key access
to this one bucket. B2 and R2 do not take the newer default checksum
headers of ``boto3``, so they are sent only when an operation needs them.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from stonks.ops.offsite.store import ObjectInfo, ObjectStore, ObjectStoreError, register_store

if TYPE_CHECKING:
    from stonks.ops.config import OffsiteConfig

ACCESS_KEY_ENV = "STONKS_OFFSITE_ACCESS_KEY_ID"
SECRET_KEY_ENV = "STONKS_OFFSITE_SECRET_ACCESS_KEY"

_PART = 64 << 20


@register_store("s3")
class S3ObjectStore(ObjectStore):
    def __init__(self, client: Any, bucket: str, *, endpoint: str | None = None) -> None:
        self._client = client
        self.bucket = bucket
        self._endpoint = endpoint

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
        return cls(client, config.bucket, endpoint=config.endpoint_url)

    def _transfer(self) -> Any:
        from boto3.s3.transfer import TransferConfig

        return TransferConfig(multipart_threshold=_PART, multipart_chunksize=_PART)

    def _call(self, what: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            return fn(*args, **kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "error")
            raise ObjectStoreError(f"{what} failed at {self.describe()}: {code}") from None
        except BotoCoreError as exc:
            raise ObjectStoreError(
                f"{what} failed at {self.describe()}: {type(exc).__name__}"
            ) from None

    def upload(self, key: str, source: Path) -> None:
        # A multipart upload becomes visible only when it completes.
        self._call(
            "upload",
            self._client.upload_file,
            str(source),
            self.bucket,
            key,
            Config=self._transfer(),
        )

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
        self._call("delete", self._client.delete_object, Bucket=self.bucket, Key=key)

    def describe(self) -> str:
        where = f" at {self._endpoint}" if self._endpoint else ""
        return f"bucket {self.bucket}{where}"
