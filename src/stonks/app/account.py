"""The signed-in person's own account: quotas, data export and deletion
(open sign-up, docs/design/open-signup.md 5.11). One service for every
transport, like the rest of ``app/``."""

from __future__ import annotations

from pathlib import Path

from stonks.accounts.data_export import EXPORT_JOB, DataExportService, ExportInfo
from stonks.accounts.deletion import GRACE_DAYS, AccountDeletion
from stonks.accounts.erasure import AccountErasure
from stonks.accounts.users import UserRepository
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.jobs import JobContext, JobRunner
from stonks.auth.errors import StepUpRequired
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.auth.service import AuthService
from stonks.notify.events import Event
from stonks.quotas.service import QuotaService, QuotaUse
from stonks.signup.mailer import TransactionalMailer, mailer_from_env
from stonks.store.state import SqliteState

DELETE_PHRASE = "DELETE"


def _feed_notice(state: SqliteState, event: Event) -> object:
    """Queue ``event`` on the person's feed and their channels."""
    from stonks.notify.router import configured_router

    return configured_router(state).publish(event)


def data_dir(context: AppContext) -> Path:
    """Where exports live: next to the state file (the data directory)."""
    return Path(context.settings.state.path).parent


class AccountService:
    def __init__(
        self, context: AppContext, runner: JobRunner, quotas: QuotaService, auth: AuthService
    ) -> None:
        self._ctx = context
        self._runner = runner
        self._auth = auth
        self.quotas = quotas
        self.exports = DataExportService(
            context.state,
            data_dir=lambda: data_dir(context),
            lake=context.lake,
            publish=_feed_notice,
        )
        runner.register(EXPORT_JOB, self._handle_export, restart="rerun", fair_share=True)

    # ---- quotas ----------------------------------------------------------------

    def my_quotas(self, principal: Principal) -> list[QuotaUse]:
        require(principal, Permission.READ)
        return self.quotas.usage(principal.user_id)

    # ---- data export -------------------------------------------------------------

    def request_export(self, principal: Principal, *, ip: str | None = None) -> ExportInfo:
        require(principal, Permission.ACCOUNT_EXPORT)
        if principal.via != "session" or not principal.mfa_fresh:
            raise StepUpRequired("confirm your second factor in the web app first")
        self.quotas.check(principal.user_id, "data_exports_per_day")
        self._runner.check_submit(EXPORT_JOB, principal.user_id)  # before the export row exists
        info = self.exports.create(principal.user_id, actor=principal.actor, ip=ip)
        job = self._runner.submit(EXPORT_JOB, {"export_id": info.id}, owner_id=principal.user_id)
        self.exports.attach_job(info.id, job.id)
        return self.exports.get(principal.user_id, info.id)

    def list_exports(self, principal: Principal) -> list[ExportInfo]:
        require(principal, Permission.ACCOUNT_EXPORT)
        return self.exports.list(principal.user_id)

    def export_file(self, principal: Principal, export_id: str, *, ip: str | None = None) -> Path:
        require(principal, Permission.ACCOUNT_EXPORT)
        return self.exports.download(principal.user_id, export_id, ip=ip)

    def _handle_export(self, params: dict, ctx: JobContext) -> dict:
        return self.exports.run(str(params["export_id"]))

    # ---- deletion ------------------------------------------------------------------

    @staticmethod
    def _mailer() -> TransactionalMailer:
        """The account email queue (the deletion emails)."""
        return mailer_from_env()

    def deletion_blockers(self, principal: Principal) -> dict:
        """What stops the person deleting the account now, and the positions
        that stay at their broker (the dialog shows both before they type
        the phrase)."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._ctx.state() as state:
            erasure = AccountErasure(state)
            return {
                "portfolios": erasure.blockers(principal.user_id),
                "last_admin": erasure.last_admin(UserRepository(state).get(principal.user_id)),
                "stays_at_broker": erasure.staying(principal.user_id),
                "grace_days": GRACE_DAYS,
            }

    def delete_me(
        self, principal: Principal, confirm: str, password: str, *, ip: str | None = None
    ) -> None:
        """Everything stops now, the data is erased in seven days unless the
        person signs in (REQ-ACCT-REG-9)."""
        require(principal, Permission.ACCOUNT_DELETE)
        if confirm != DELETE_PHRASE:
            raise ValidationError("type DELETE to confirm")
        self._auth.check_own_password(principal, password)
        with self._ctx.state() as state:
            AccountDeletion(state, data_dir=data_dir(self._ctx), mailer=self._mailer()).request(
                principal.user_id, actor=principal.actor, ip=ip
            )
