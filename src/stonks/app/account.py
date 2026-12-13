"""The signed-in person's own account: quotas, data export and deletion
(open sign-up, docs/design/open-signup.md 5.11). One service for every
transport, like the rest of ``app/``."""

from __future__ import annotations

from pathlib import Path

from stonks.accounts.data_export import EXPORT_JOB, DataExportService, ExportInfo
from stonks.accounts.erasure import AccountErasure
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.jobs import JobContext, JobRunner
from stonks.auth.errors import StepUpRequired
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.quotas.service import QuotaService, QuotaUse
from stonks.signup.mailer import TransactionalMailer, mailer_from_env

DELETE_PHRASE = "DELETE"


def data_dir(context: AppContext) -> Path:
    """Where exports live: next to the state file (the data directory)."""
    return Path(context.settings.state.path).parent


class AccountService:
    def __init__(self, context: AppContext, runner: JobRunner, quotas: QuotaService) -> None:
        self._ctx = context
        self._runner = runner
        self.quotas = quotas
        self.exports = DataExportService(context.state, data_dir=lambda: data_dir(context))
        runner.register(EXPORT_JOB, self._handle_export, restart="rerun")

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
        """The account email queue (the account deleted email)."""
        return mailer_from_env()

    def deletion_blockers(self, principal: Principal) -> dict:
        """What stops the person deleting the account now (the dialog
        shows it before they type the phrase)."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._ctx.state() as state:
            erasure = AccountErasure(state)
            portfolios = erasure.blockers(principal.user_id)
            last_admin = False
            if principal.role.is_admin:
                n = state.sql(
                    "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND status = 'active'"
                    " AND kind = 'human' AND deleted_at IS NULL"
                )[0]["n"]
                last_admin = n <= 1
        return {"portfolios": portfolios, "last_admin": last_admin}

    def delete_me(self, principal: Principal, confirm: str, *, ip: str | None = None) -> None:
        require(principal, Permission.ACCOUNT_DELETE)
        if confirm != DELETE_PHRASE:
            raise ValidationError("type DELETE to confirm")
        with self._ctx.state() as state:
            AccountErasure(state, data_dir=data_dir(self._ctx), mailer=self._mailer()).erase(
                principal.user_id, actor=principal.actor, by="self", ip=ip
            )
