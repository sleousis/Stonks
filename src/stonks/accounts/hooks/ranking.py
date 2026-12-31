"""Saved ranking systems (REQ-LEAD-RANK-1), what they were copied from
(REQ-LEAD-RANK-8), every version of them (REQ-LEAD-RANK-6) and trained ranking models (REQ-LEAD-RANK-18)."""

from __future__ import annotations

from typing import ClassVar

from stonks.accounts.hooks.base import AccountDataHook, EraseContext, ExportContext, Rows


class RankingHook(AccountDataHook):
    area = "ranking"
    personal: ClassVar[tuple[tuple[str, str], ...]] = (
        ("ranking_systems", "owner_id"),
        ("ranking_lineage", "owner_id"),
        ("ranking_models", "owner_id"),
    )
    handles: ClassVar[tuple[str, ...]] = ("ranking_model_versions", "ranking_versions")

    def erase(self, ctx: EraseContext) -> None:
        self._drop_versions(ctx)
        super().erase(ctx)

    def discard(self, ctx: EraseContext) -> None:
        self._drop_versions(ctx)
        super().discard(ctx)

    def export(self, ctx: ExportContext) -> dict[str, Rows]:
        out = super().export(ctx)
        out["ranking_model_versions"] = ctx.rows(
            "ranking_model_versions",
            "model_id IN (SELECT id FROM ranking_models WHERE owner_id = ?)",
            [ctx.user_id],
        )
        out["ranking_versions"] = ctx.rows(
            "ranking_versions",
            "ranking_id IN (SELECT id FROM ranking_systems WHERE owner_id = ?)",
            [ctx.user_id],
        )
        return out

    @staticmethod
    def _drop_versions(ctx: EraseContext) -> None:
        """The versions of the person's systems and models, and their files."""
        if ctx.has("ranking_versions"):
            ctx.delete(
                "ranking_versions",
                "ranking_id IN (SELECT id FROM ranking_systems WHERE owner_id = ?)",
                [ctx.user_id],
            )
        if not ctx.has("ranking_models"):
            return
        if ctx.data_dir is not None:
            ctx.files.extend(
                ctx.data_dir / "artifacts" / "ranking_models" / str(r["id"])
                for r in ctx.state.sql(
                    "SELECT id FROM ranking_models WHERE owner_id = ?", [ctx.user_id]
                )
            )
        ctx.delete(
            "ranking_model_versions",
            "model_id IN (SELECT id FROM ranking_models WHERE owner_id = ?)",
            [ctx.user_id],
        )
