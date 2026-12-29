"""Account rules for every jurisdiction (roadmap 19.7).

- ``restricted``: no opening order in a ticker on the portfolio's
  restricted list (the owner's own, and names the broker refused before);
- ``short_permission``: no short sale on a cash account, or on a margin
  account whose profile does not allow shorts;
- ``settled_cash``: a cash account buys with settled cash only. Sale
  proceeds do not count until they settle, so the account never buys with
  money it has not received yet (free-riding). No margin, ever;
- ``buying_power``: a margin account's buys fit its available funds;
- ``fx_funding``: a buy in a currency the account holds too little of is
  clipped to what it holds (``fx_policy = refuse``). A cash account never
  borrows a currency. With ``fx_policy = convert`` (REQ-EXEC-SAFE-16) the
  missing amount is converted from the base currency just before the buy:
  the order carries a note with the conversion and its estimated cost, and
  is clipped to what the base currency can convert.

Settled cash and buying power are in the portfolio's currency, and so is
the price they pay (``view.price``). ``fx_funding`` alone works in the
security's currency: what is held in it against ``view.native_price``.

An account whose state could not be read opens nothing, and neither does
one whose cash has no value in the portfolio's currency for want of a
current FX rate.
"""

from __future__ import annotations

from stonks.accounts.rules import (
    EPS,
    AccountBook,
    AccountRule,
    AccountRuleInputs,
    AccountRulesSettings,
    OrderView,
    Verdict,
    register_account_rule,
)
from stonks.execution.fx_conversion import conversion_note, max_foreign_for, plan_conversion


@register_account_rule
class Restricted(AccountRule):
    name = "restricted"
    order = 10
    instrument_only = True

    def check(
        self,
        view: OrderView,
        qty: float,
        book: AccountBook,
        inputs: AccountRuleInputs,
        settings: AccountRulesSettings,
    ) -> Verdict | None:
        reason = inputs.restricted.get(view.ticker)
        if reason is None or not view.opening:
            return None
        return self.verdict(view, "drop", 0.0, f"{view.ticker} is restricted: {reason}")


@register_account_rule
class ShortPermission(AccountRule):
    name = "short_permission"
    order = 20

    def check(
        self,
        view: OrderView,
        qty: float,
        book: AccountBook,
        inputs: AccountRuleInputs,
        settings: AccountRulesSettings,
    ) -> Verdict | None:
        if view.side != "sell" or not view.opening:
            return None
        profile = inputs.profile
        if profile.account_type == "cash":
            return self.verdict(view, "drop", 0.0, "short sales need a margin account")
        if not profile.allow_short:
            return self.verdict(view, "drop", 0.0, "shorts are off for this account")
        return None


@register_account_rule
class AccountKnown(AccountRule):
    """Every other money rule needs the broker's numbers."""

    name = "account_known"
    order = 25

    def check(
        self,
        view: OrderView,
        qty: float,
        book: AccountBook,
        inputs: AccountRuleInputs,
        settings: AccountRulesSettings,
    ) -> Verdict | None:
        if not view.opening:
            return None
        if inputs.account is None:
            return self.verdict(view, "drop", 0.0, "the account could not be read; nothing opens")
        if book.cash_problem is not None:
            return self.verdict(
                view,
                "drop",
                0.0,
                f"the account's cash cannot be valued: {book.cash_problem}; nothing opens",
            )
        return None


@register_account_rule
class SettledCash(AccountRule):
    name = "settled_cash"
    order = 30
    account_types = frozenset({"cash"})

    def check(
        self,
        view: OrderView,
        qty: float,
        book: AccountBook,
        inputs: AccountRuleInputs,
        settings: AccountRulesSettings,
    ) -> Verdict | None:
        if view.side != "buy" or not view.opening or book.settled_cash is None:
            return None
        if view.price is None:
            return self.verdict(
                view, "drop", 0.0, view.problem or "no price to check settled cash against"
            )
        room = max(book.settled_cash, 0.0) / view.price
        return self.clip_to(
            view,
            qty,
            room,
            f"a cash account buys with settled cash only ({book.settled_cash:,.2f} left)",
        )


@register_account_rule
class BuyingPower(AccountRule):
    name = "buying_power"
    order = 35
    account_types = frozenset({"margin"})

    def check(
        self,
        view: OrderView,
        qty: float,
        book: AccountBook,
        inputs: AccountRuleInputs,
        settings: AccountRulesSettings,
    ) -> Verdict | None:
        if view.side != "buy" or not view.opening or book.available_funds is None:
            return None
        if view.price is None:
            return self.verdict(
                view, "drop", 0.0, view.problem or "no price to check buying power against"
            )
        room = max(book.available_funds, 0.0) / view.price
        return self.clip_to(
            view, qty, room, f"available funds {book.available_funds:,.2f} are used up"
        )


@register_account_rule
class FxFunding(AccountRule):
    name = "fx_funding"
    order = 40

    def check(
        self,
        view: OrderView,
        qty: float,
        book: AccountBook,
        inputs: AccountRuleInputs,
        settings: AccountRulesSettings,
    ) -> Verdict | None:
        profile = inputs.profile
        if view.side != "buy" or not view.opening or view.currency == profile.base_currency:
            return None
        price = view.native_price
        if price is None:
            return None  # the cash rules drop an unpriced buy
        held = book.cash_by_currency.get(view.currency, 0.0)
        if profile.fx_policy == "convert":
            return self._convert(view, qty, price, book, inputs, settings, max(held, 0.0))
        room = max(held, 0.0) / price if held > EPS else 0.0
        return self.clip_to(
            view,
            qty,
            room,
            f"only {held:,.2f} {view.currency} held; buys in {view.currency} are not funded "
            f"by a conversion (fx_policy {profile.fx_policy})",
        )

    def _convert(
        self,
        view: OrderView,
        qty: float,
        price: float,
        book: AccountBook,
        inputs: AccountRuleInputs,
        settings: AccountRulesSettings,
        held: float,
    ) -> Verdict | None:
        """``fx_policy = convert``: what is held goes first, the rest is a
        conversion from the base currency, shown on the order. ``price`` and
        ``held`` are in the security's currency."""
        base = inputs.profile.base_currency
        if qty * price <= held + EPS:
            return None
        rate = view.rate
        fx = settings.fx_conversion
        book.fx_rates[view.currency] = rate
        book.fx_settings = fx
        base_cash = book.cash_by_currency.get(base)
        allowed = qty
        if base_cash is not None:
            most = (held + max_foreign_for(base_cash, rate=rate, settings=fx)) / price
            allowed = min(qty, max(most, 0.0))
        if allowed <= EPS:
            return self.verdict(
                view,
                "drop",
                0.0,
                f"{base} cash cannot pay a conversion to {view.currency}",
                limit=max(allowed, 0.0),
                observed=qty,
            )
        plan = plan_conversion(
            allowed * price - held,
            base=base,
            foreign=view.currency,
            rate=rate,
            settings=fx,
        )
        note = conversion_note(plan)
        if allowed < qty - EPS:
            return self.verdict(
                view,
                "clip",
                allowed,
                f"{base} cash covers only this much; {note}",
                limit=allowed,
                observed=qty,
            )
        return self.verdict(view, "note", qty, note)
