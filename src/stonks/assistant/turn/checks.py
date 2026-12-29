"""The checks of what an answer says: actions it claims, advice, conduct."""

from __future__ import annotations

from stonks.assistant import conduct, honesty
from stonks.assistant.model import ChatMessage, ModelTurn
from stonks.assistant.turn.branch import Branch
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.writer import AnswerWriter


class AnswerChecks:
    """Each check asks the model once more, then leaves a visible note."""

    def __init__(self, ctx: TurnContext, *, writer: AnswerWriter, branch: Branch) -> None:
        self.ctx = ctx
        self._writer = writer
        self._branch = branch
        #: Each retry happens once in a run. Claims and advice share one.
        self._claim_retried = False
        self._conduct_retried = False

    def claims(self, turn: ModelTurn, *, retry: bool) -> bool:
        """A final answer that claims an action no successful tool of this
        run backs (2026-12-12, cnv_a556): the first time, keep the answer
        and ask once more with a short note (True: the loop goes on); after
        that, the answer carries a visible note. See :mod:`honesty`."""
        s = self.ctx.state
        if turn.finish_reason == "length" or not s.text.strip():
            return False
        ok = {str(p["tool"]) for p in s.tool_payloads}
        writes = {t for t in ok if (i := self.ctx.infos.get(t)) is not None and not i.read_only}
        claim = honesty.unbacked_claim(s.text, ok, writes)
        if claim is None:
            if self._advice(retry=retry):  # CHAT-SAFE-12: asks once more
                return True
            # CHAT-MKT-11: a fill only a booked fill in this turn's data backs
            results = [p.get("result") for p in s.tool_payloads]
            if honesty.unconfirmed_fill(s.text, results) is not None:
                log.info("assistant.unconfirmed_fill", turn_id=self.ctx.input.turn_id)
                self._writer.text(f"\n\n> {honesty.FILL_NOTE}")
            return False
        s.claims_flagged += 1
        log.info(
            "assistant.unbacked_claim",
            turn_id=self.ctx.input.turn_id,
            retried=self._claim_retried,
            promise=claim.promise,
        )
        if retry and not self._claim_retried:
            self._claim_retried = True
            self._writer.close_text(status="complete")
            self._writer.new_step()
            self.ctx.next_extra = (ChatMessage("user", honesty.RETRY_NOTE),)
            return True
        self._writer.text(f"\n\n> {honesty.note_for(claim)}")
        return False

    def _advice(self, *, retry: bool) -> bool:
        """A final answer that tells the person to buy or sell (CHAT-SAFE-12):
        one corrective retry, then a visible note. Shares the claim check's
        one retry."""
        sentence = honesty.personal_advice(self.ctx.state.text)
        if sentence is None:
            return False
        log.info("assistant.personal_advice", turn_id=self.ctx.input.turn_id)
        if retry and not self._claim_retried:
            self._claim_retried = True
            self._writer.close_text(status="complete")
            self._writer.new_step()
            self.ctx.next_extra = (ChatMessage("user", honesty.ADVICE_RETRY_NOTE),)
            return True
        self._writer.text(f"\n\n> {honesty.ADVICE_NOTE}")
        return False

    def conduct(self, turn: ModelTurn, *, retry: bool) -> bool:
        """A final answer that nudges toward a trade the person did not ask
        for (CHAT-SAFE-27), uses excitement words, gives a numeric
        confidence of its own (CHAT-SAFE-28) or speaks as a person with a
        view on returns (REQ-UX-XAREA-6): the first time, ask once more
        with a short note (True: the loop goes on); after that, the answer
        carries a visible note per problem. See :mod:`conduct`."""
        s = self.ctx.state
        if turn.finish_reason == "length" or not s.text.strip():
            return False
        found = conduct.problems(s.text, asked=self._branch.asked_for_trade())
        if not found:
            return False
        log.info(
            "assistant.conduct",
            turn_id=self.ctx.input.turn_id,
            problems=found,
            retried=self._conduct_retried,
        )
        if retry and not self._conduct_retried:
            self._conduct_retried = True
            self._writer.close_text(status="complete")
            self._writer.new_step()
            self.ctx.next_extra = (ChatMessage("user", conduct.RETRY_NOTE),)
            return True
        for problem in found:
            self._writer.text(f"\n\n> {conduct.NOTES[problem]}")
        return False
