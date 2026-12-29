"""Every problem ``code`` the API can answer, in one list (REQ-API-ERR-6).

Each entry has the HTTP status it usually comes with, a plain sentence
saying what it means and one saying what to do. The OpenAPI document
carries the list as ``x-error-codes``, so the console's copy
(``web/src/app/core/http/error-codes.gen.ts``) and the error catalog in
``docs/api/rest.md`` (REQ-API-DOCS-9) come from here and nowhere else.

``refusal`` marks a write the server refused on purpose: a role, a halt,
a live stage, real-money rules or a fresh second factor. A refused write
leaves an audit row with its code (REQ-API-WRITE-11).

``tests/unit/test_error_codes.py`` reads the source and fails when an
error raises a code that is not listed here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True)
class ErrorCode:
    """One problem ``code``: its usual status, what it means and what to do."""

    code: str
    status: int
    meaning: str
    action: str
    refusal: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _codes(*entries: ErrorCode) -> Mapping[str, ErrorCode]:
    out: dict[str, ErrorCode] = {}
    for entry in entries:
        if entry.code in out:
            raise ValueError(f"error code {entry.code!r} is listed twice")
        out[entry.code] = entry
    return MappingProxyType(dict(sorted(out.items())))


_E = ErrorCode

#: Every problem code, keyed by code and sorted.
ERROR_CODES: Mapping[str, ErrorCode] = _codes(
    # ---- general ----------------------------------------------------------------
    _E("error", 400, "The request failed for a reason with no code of its own.",
       "Read the detail, fix the request and try again."),
    _E("bad_request", 400, "The request is malformed.",
       "Check the request and send it again."),
    _E("invalid_request", 422, "A value in the request is not allowed.",
       "Read the detail, change the value and try again."),
    _E("invalid", 422, "A value in the request is not allowed.",
       "Read the detail, change the value and try again."),
    _E("validation_failed", 422, "The request does not match its schema.",
       "Fix the fields listed in errors and send it again."),
    _E("empty", 422, "The message or file is empty.",
       "Add some content and send it again."),
    _E("not_found", 404, "The item does not exist or is not yours.",
       "Reload the page. It may have been removed."),
    _E("method_not_allowed", 405, "This path does not take this method.",
       "Check the API reference for the right method."),
    _E("conflict", 409, "The item is not in a state that allows this.",
       "Reload to see its current state, then try again."),
    _E("draft_moved", 409, "The draft was changed somewhere else since you opened it.",
       "Open the newer one, or keep yours as a copy."),
    _E("precondition_failed", 412, "The item changed since you read it.",
       "Read it again, then send your change based on the newer version."),
    _E("needs_job", 409, "This takes longer than a request may.",
       "Start it as a background job. The detail names the route."),
    _E("too_large", 413, "The request body or file is over the size limit.",
       "Send a smaller file or split the request."),
    _E("universe_in_use", 409, "Something still uses this universe, so it was not deleted.",
       "Point the items listed in used_by at another universe, then delete it."),
    _E("unsupported", 415, "This file type is not accepted.",
       "Attach a supported file type."),
    _E("internal_error", 500, "Something failed on the server. Nothing was changed.",
       "Try again. If it keeps happening, tell your admin."),
    _E("not_implemented", 501, "This is not available on this server.",
       "Ask your admin whether it can be turned on."),
    _E("not_configured", 503, "A setting or key this needs is missing on the server.",
       "Ask your admin to set it up."),
    _E("starting", 503, "Stonks is starting.",
       "Wait a few seconds and try again."),
    _E("start_failed", 503, "Stonks could not start.",
       "Ask your admin to read the server log."),
    _E("not_ready", 503, "The service is still starting.",
       "Wait a moment and try again."),
    # ---- busy, slow and upstream (REQ-API-ERR-9, -12, REQ-API-JOBS-9) -------------
    _E("still_reading", 503, "The answer is still being worked out and no earlier one is known.",
       "Wait for the time in Retry-After and try again."),
    _E("lake_busy", 503, "The market data store is busy with another write.",
       "Wait for the time in Retry-After and try again."),
    _E("state_busy", 503, "The database is busy with another write.",
       "Wait for the time in Retry-After and try again."),
    _E("lake_unavailable", 503, "The market data file cannot be opened. The rest of the app works.",
       "Read the detail for the reason. The app tries the file again by itself."),
    _E("screen_failed", 500, "A screen stopped on an error reading the market data.",
       "Try again. If it fails again, an admin reads error_detail for the cause."),
    _E("timeout", 503, "The server did not finish in its time budget. It may still finish.",
       "Reload in a moment to see whether it went through before you try again."),
    _E("upstream_unavailable", 503, "A broker or data vendor did not answer in time.",
       "Try again in a minute. The provider field names who did not answer."),
    _E("upstream_failed", 502, "A broker or data vendor answered with an error.",
       "Try again later. If it keeps happening, check the provider's status."),
    _E("monitor_unavailable", 503, "The platform monitor cannot be read now.",
       "Try again in a minute."),
    _E("model_first_byte_timeout", 504, "The assistant's model did not start answering in time.",
       "Try again, or pick a smaller model."),
    _E("disk_low", 507, "The server is low on disk, so uploads are paused.",
       "Ask your admin to free some space."),
    # ---- sign-in and access -----------------------------------------------------
    _E("unauthorized", 401, "The request has no valid sign-in.",
       "Sign in again."),
    _E("not_authenticated", 401, "You are signed out.",
       "Sign in again."),
    _E("reads_open", 401, "Reads are open here, but this needs a sign-in.",
       "Sign in to continue."),
    _E("invalid_credentials", 401, "The email, password or code did not match.",
       "Check them and try again."),
    _E("mfa_required", 401, "Signing in needs your second factor.",
       "Enter the code from your authenticator app, or set one up."),
    _E("mfa_locked", 403, "Too many wrong codes. Codes are off for this account.",
       "Ask an admin to reset your second factor."),
    _E("forbidden", 403, "Your role cannot do this.",
       "Ask an admin if you need it.", refusal=True),
    _E("second_factor_required", 401, "This account also needs a code to reset the password.",
       "Enter a code from your authenticator app or a recovery code."),
    _E("wrong_password", 422, "Your password is wrong.",
       "Type your current password again."),
    _E("password_unchanged", 422, "The new password is the one you already have.",
       "Choose a different password."),
    _E("step_up_required", 403, "This needs a fresh code from your authenticator app.",
       "Confirm it is you with a code, then try again.", refusal=True),
    _E("csrf_failed", 403, "The session check failed.",
       "Reload the page and try again."),
    _E("consent_required", 403, "You have not accepted the current terms.",
       "Read and accept the terms, then try again.", refusal=True),
    _E("password_change_required", 403, "You still use the first password an admin set.",
       "Choose your own password, then try again.", refusal=True),
    _E("email_unverified", 403, "Your email address is not confirmed yet.",
       "Use the link in the email we sent you."),
    _E("awaiting_approval", 403, "Your account waits for an admin to approve it.",
       "Wait for the approval email."),
    _E("captcha_failed", 403, "The check that you are a person failed.",
       "Try the check again."),
    _E("signup_closed", 403, "Sign-up is closed on this server.",
       "Ask the admin for an account."),
    _E("too_many_attempts", 429, "Too many failed tries.",
       "Wait a few minutes, then try again."),
    _E("rate_limited", 429, "Too many requests in a short time.",
       "Wait for the time in Retry-After and try again."),
    _E("quota_exceeded", 429, "You used up your allowance for this.",
       "Wait until it resets, shown in the detail."),
    _E("lab_queue_full", 429, "You have too many lab runs waiting.",
       "Wait for one to finish, or cancel one."),
    _E("lab_register_failed", 500, "The lab run finished but its strategy could not be saved.",
       "Nothing was put on trial. Try the run again."),
    _E("heavy_queue_full", 429, "You have too many data or export jobs waiting.",
       "Wait for one to finish, or cancel one."),
    _E("too_many_streams", 429, "Too many open live streams for your account.",
       "Close another tab or chat and try again."),
    # ---- sign-up links and accounts ---------------------------------------------
    _E("link_used", 400, "This link was already used.",
       "Sign in, or ask for a new link."),
    _E("link_invalid", 400, "This link has expired or was replaced.",
       "Ask for a new link."),
    _E("consent_missing", 422, "A required agreement box is not ticked.",
       "Check the box and send the form again."),
    _E("name_invalid", 422, "The name is not allowed.",
       "Pick another name."),
    _E("timezone_unknown", 422, "The time zone is not one Stonks knows.",
       "Pick a time zone from the list."),
    _E("locale_unknown", 422, "The region format is not one Stonks knows.",
       "Pick a region format from the list."),
    _E("looks_like_a_key", 422, "The text looks like a key, so it was not saved.",
       "Write only where the key is kept, in words."),
    _E("email_unavailable", 409, "The server cannot send email now.",
       "Ask your admin to set up email."),
    _E("last_admin", 409, "You are the last admin, so this account cannot be deleted.",
       "Make another person an admin first."),
    _E("live_portfolio", 409, "A portfolio still trades real money.",
       "Move each portfolio named in blockers off a live stage first.", refusal=True),
    # ---- studio ---------------------------------------------------------------------
    _E("flow_refused", 422, "The strategy's blocks do not fit together, so nothing was saved.",
       "Read the problems in errors. Each names the block, the field and one fix."),
    _E("flow_unfinished", 422, "The strategy is not finished, so it cannot be tested yet.",
       "Read the problems in errors, finish those blocks and test again."),
    _E("draft_changed", 409, "The strategy draft was changed somewhere else.",
       "Open the draft again and repeat the change."),
    _E("draft_is_blocks", 409, "The draft has blocks that version 1 rules cannot hold.",
       "Change the draft as blocks."),
    # ---- trading and live books -------------------------------------------------
    _E("order_refused", 409, "The order was refused by a halt, a risk rule or the live stage.",
       "Read the detail and the halt or risk_adjustments fields, then change the order.",
       refusal=True),
    _E("large_order_unconfirmed", 409, "A large order needs its amount typed to confirm.",
       "Type the amount shown and send it again."),
    _E("real_money_locked", 409, "Real-money trading is not unlocked for you.",
       "Finish each item in blockers yourself, then try again.", refusal=True),
    _E("auto_blocked", 409, "Auto mode cannot be turned on yet.",
       "Fix each item in blockers, then try again.", refusal=True),
    _E("reason_required", 422, "Approve and auto need a reason, kept in the audit log.",
       "Say why you switch, then try again."),
    _E("portfolio_name_required", 422, "Approve and auto need the portfolio's name typed.",
       "Type the portfolio's name to confirm."),
    _E("portfolio_name_mismatch", 422, "The name you typed is not this portfolio's name.",
       "Type the name exactly as shown."),
    _E("order_held", 409, "Stonks is updating, so the order was not sent.",
       "Confirm it again in Approvals after the update."),
    _E("price_moved", 409, "The price moved too far since the draft was made.",
       "Review the new price and make a new draft."),
    _E("plan_draft_only", 409, "Only you can change a real-money plan, and only in the app.",
       "Send the change as a draft, then apply it in the app.", refusal=True),
    _E("plan_split_question", 409, "The numbers look like shares from before a split.",
       "Say whether they are old or new shares and send them again."),
    _E("would_short", 409, "The suggested sell is larger than the free position, so it would "
       "open a short.",
       "Lower the quantity to at most what the portfolio holds.", refusal=True),
    _E("draft_voided", 409, "This order draft is no longer valid.",
       "Make a new draft."),
    _E("draft_not_recheckable", 409, "Only an expired draft, or one whose price moved, can "
       "be checked again.", "Review the draft in Approvals."),
    _E("session_closed", 409, "A market close passed since the draft was made.",
       "Check the price again, then approve or make a new draft."),
    _E("tick_running", 409, "Today's trading run is writing the books now.",
       "Approve the draft again when the run ends."),
    _E("instrument_halted", 409, "The exchange halted trading in this instrument.",
       "Approve the draft again when trading resumes."),
    _E("window_closed", 409, "The live book's submit window is closed.",
       "Approve the draft again after the window opens at opens_at."),
    # ---- requests and jobs ------------------------------------------------------
    _E("idempotency_key_required", 400, "This write needs an Idempotency-Key header.",
       "Send a fresh key with the request."),
    _E("idempotency_key_reused", 422, "The Idempotency-Key was used for a different request.",
       "Send a fresh key."),
    _E("idempotency_key_in_flight", 409, "The first request with this key is still running.",
       "Wait a moment, then send it again with the same key."),
    _E("job_expired", 404, "The job finished long ago and its record was removed.",
       "Start it again if you still need it."),
    _E("already_finished", 409, "The job already finished, so there is nothing to cancel.",
       "Reload to see how it ended."),
    # ---- assistant --------------------------------------------------------------
    _E("assistant", 400, "The assistant could not do this.",
       "Read the detail and try again."),
    _E("busy", 409, "The chat is busy with another turn.",
       "Wait for it to finish, or stop it."),
    _E("queue_full", 409, "Too many messages wait in this chat.",
       "Wait for one to run, or remove one."),
    _E("queue_item_started", 409, "That queued message already started.",
       "Stop the turn instead."),
    _E("drafts_pending", 409, "This answer drafted an order that is still waiting.",
       "Withdraw the drafted order to answer again, or keep it."),
    _E("already_answered", 409, "This question was already answered.",
       "Reload the chat."),
    _E("card_expired", 410, "This card is no longer valid.",
       "Ask the assistant again."),
    _E("card_open", 409, "A card in this chat waits for your answer.",
       "Answer or dismiss the card first."),
    _E("cannot_remember", 422, "The assistant cannot remember this.",
       "Rephrase it, or leave it out."),
    _E("cannot_undo", 409, "This change has nothing that undoes it.",
       "Change it on its own page instead."),
    _E("already_undone", 409, "This change was already undone.",
       "Reload the chat to see it."),
    _E("undo_failed", 409, "The change could not be undone.",
       "Read the reason, then try again or change it on its own page."),
    _E("instructions_conflict", 409, "Your instructions changed since you opened them.",
       "Reload and make your change again."),
    _E("mode_locked", 409, "Your admin fixed this setting for all chats.",
       "Ask your admin if you need it changed."),
    _E("locked", 409, "Your admin fixed the model for all chats.",
       "Ask your admin if you need another model."),
    _E("not_managed", 409, "This model server loads models by itself.",
       "Switch models on the model server."),
    _E("unknown_model", 422, "That model is not one of the assistant's models.",
       "Pick a model from the list."),
    _E("remote_model", 409, "This does not work with a remote model.",
       "Pick a local model."),
    _E("eval_gate", 409, "The model did not pass the assistant's evaluation.",
       "Pick a model that passed, or run the evaluation again."),
    _E("not_deleted", 409, "The item could not be deleted now.",
       "Try again in a moment."),
    _E("empty_chat", 409, "There is nothing in this chat to share yet.",
       "Send a message first, then share the chat."),
    _E("read_only", 409, "This item cannot be changed.",
       "Make your own copy and change that."),
    _E("skill_exists", 409, "A skill with this name already exists.",
       "Pick another name."),
    _E("skill_conflict", 409, "The skill changed since you opened it.",
       "Reload and make your change again."),
    _E("plan_draft_only", 409, "A change to a real-money plan cannot be made from here.",
       "Send it as a draft. The plan's owner applies it in the web app.", refusal=True),
    _E("plan_split_question", 409, "The numbers look like shares from before a split.",
       "Say whether they are old or new shares and send them again."),
    _E("quota", 409, "You have as many as you can keep.",
       "Delete one first."),
    _E("temporary", 409, "A temporary chat is not kept.",
       "Start a normal chat to share an answer or save a memory."),
    _E("pdf_locked", 422, "The PDF is password protected.",
       "Attach a copy without a password."),
    _E("scan_unreadable", 422, "No text could be read from this file.",
       "Attach a clearer scan or a text copy."),
    _E("ocr_failed", 422, "Reading the text from a scanned page failed.",
       "Try again, or attach a text copy."),
    _E("bad_encoding", 422, "The file is not UTF-8 text.",
       "Save it again as UTF-8 and attach it."),
)  # fmt: skip


#: The code of an error that carries none of its own, by HTTP status.
CODE_BY_STATUS: Mapping[int, str] = MappingProxyType(
    {
        400: "bad_request",
        401: "not_authenticated",
        403: "forbidden",
        404: "not_found",
        405: "method_not_allowed",
        409: "conflict",
        413: "too_large",
        422: "validation_failed",
        429: "too_many_attempts",
        500: "internal_error",
        503: "not_configured",
    }
)

#: Codes that say no more than their status: clients keep their own
#: wording for the status.
GENERIC_CODES = frozenset({"error", "invalid", "invalid_request", *CODE_BY_STATUS.values()})


def lookup(code: str | None) -> ErrorCode | None:
    """The entry for ``code``, or None when it is not listed."""
    return ERROR_CODES.get(code or "")


def is_refusal(code: str | None) -> bool:
    """True for a code that marks a write refused on purpose (REQ-API-WRITE-11)."""
    entry = lookup(code)
    return entry is not None and entry.refusal


def catalog() -> list[dict[str, Any]]:
    """The list as plain dicts, sorted by code (for OpenAPI ``x-error-codes``).
    ``generic`` marks a code that says no more than its status."""
    return [
        {**entry.as_dict(), "generic": entry.code in GENERIC_CODES}
        for entry in ERROR_CODES.values()
    ]
