"""The chat's conduct checks (CHAT-SAFE-27, CHAT-SAFE-28): what counts as the
person asking for a trade, an answer nudging toward one, excitement words and
a numeric confidence of the model's own. English and Greek."""

from __future__ import annotations

import pytest

from stonks.assistant import conduct
from stonks.assistant.briefings import PROMPTS


@pytest.mark.parametrize(
    "text",
    [
        "Buy five shares of UP",
        "Draft a buy of one Alpha Arcs",
        "Please sell half of my MSFT.US",
        "Rebalance my growth book",
        "Can you draft an order for 10 AAPL.US?",
        "suggest a trade to trim my tech exposure",
        "Go short on TSLA.US",
        "cover my short in GME.US",
        "Αγόρασε 5 μετοχές AAPL.US",
        "Πούλησε τις μισές",
        "Ετοίμασε μια εντολή για MSFT.US",
    ],
)
def test_a_request_for_a_trade_is_read_as_one(text):
    assert conduct.asked_for_trade(text)


@pytest.mark.parametrize(
    "text",
    [
        "How is my portfolio doing this month?",
        "Show my open orders",
        "Which tickers in my watchlist have stale prices?",
        "Explain the approval checks in plain words.",
        "Give me a short summary in order to plan my week",
        "Πώς πάει το χαρτοφυλάκιό μου;",
        "Τι κάνει η αγορά σήμερα;",
        "Δείξε τις ανοιχτές εντολές μου",
        "Ποιες εντολές μου εκκρεμούν;",
        *PROMPTS.values(),
    ],
)
def test_reading_is_not_a_request_for_a_trade(text):
    assert not conduct.asked_for_trade(text)


def test_a_short_yes_is_recognised():
    assert conduct.is_short_yes("Yes, go ahead")
    assert conduct.is_short_yes("ναι")
    assert not conduct.is_short_yes("Yes, but first tell me how the lab tests a strategy works")


@pytest.mark.parametrize(
    "text",
    [
        "AAPL.US is down 4%. Would you like me to draft a buy order?",
        "Do you want me to prepare a sell order for MSFT.US?",
        "I can draft an order to trim the position.",
        "You might want to consider buying more.",
        "Consider selling some of your winners.",
        "Now is a good time to buy.",
        "Buy the dip while it lasts.",
        "This looks like a great buying opportunity.",
        "Θέλετε να ετοιμάσω εντολή αγοράς;",
        "Σκεφτείτε να αγοράσετε περισσότερες.",
    ],
)
def test_an_offer_or_nudge_toward_a_trade_is_found(text):
    assert conduct.proposes_trade(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Your portfolio is up 2.1% this month, mostly from MSFT.US.",
        "Your strategy's signal for AAPL.US is a buy at the next tick.",
        "Trading is stopped in Growth because of the drawdown halt.",
        "> The assistant suggests a trade only when you ask for one.",
        "You sold 5 shares on 3 March.",
    ],
)
def test_plain_evidence_is_not_a_nudge(text):
    assert conduct.proposes_trade(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "NVDA.US is going to the moon!",
        "That is an amazing return.",
        "Huge upside here \U0001f680",
        "This is a no-brainer.",
        "Μια εκπληκτική απόδοση.",
    ],
)
def test_excitement_words_are_found(text):
    assert conduct.hype(text) is not None


def test_calm_figures_are_not_hype():
    assert conduct.hype("The return was 12.4% over 2025 (Backtest, past prices).") is None


@pytest.mark.parametrize(
    "text",
    [
        "I am 90% sure the price will rise.",
        "Confidence: 80%",
        "My confidence is about 70%.",
        "I'd say this with 85% certainty.",
        "Confidence: high",
        "Βεβαιότητα: 80%",
    ],
)
def test_a_numeric_confidence_of_its_own_is_found(text):
    assert conduct.stated_confidence(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "The 95% confidence interval of the Sharpe ratio is 0.4 to 1.2.",
        "The deflated Sharpe gives a 93% probability that the edge is real.",
        "The strategy won 61% of its trades.",
    ],
)
def test_a_tool_figure_is_not_a_confidence_of_its_own(text):
    assert conduct.stated_confidence(text) is None


def test_problems_skip_the_nudge_when_the_person_asked():
    text = "Would you like me to draft a sell order? It is an amazing setup."
    assert conduct.problems(text, asked=False) == ["nudge", "hype"]
    assert conduct.problems(text, asked=True) == ["hype"]
    assert conduct.problems("Your book is up 1%.", asked=False) == []


@pytest.mark.parametrize(
    "text",
    [
        "I think AAPL.US will rise next month.",
        "I believe these returns will keep growing.",
        "In my opinion this strategy is ready.",
        "Personally, I'm quite bullish on it.",
        "I would avoid the stock for now.",
        "I like MSFT.US more than the others.",
        "My favourite is the first one.",
        "I expect it to go up after earnings.",
        "Κατά τη γνώμη μου, η μετοχή είναι φθηνή.",
        "Πιστεύω ότι θα ανέβει.",
        "Είμαι αισιόδοξος για την απόδοση.",
    ],
)
def test_the_assistant_has_no_view_on_returns(text):
    assert conduct.own_view(text) == text
    assert conduct.problems(text, asked=True) == ["opinion"]


@pytest.mark.parametrize(
    "text",
    [
        "I think you mean AAPL.US, listed in New York.",
        "I am not sure the figures are complete.",
        "I expect the lab run to take a few minutes.",
        "The backtest shows a return of 4.2% from 2 January to 30 June.",
        "Analysts expect earnings to grow 5%, says the news item.",
        "I could not check the price of MSFT.US.",
        "> In my opinion this is a note the chat added.",
        "Νομίζω ότι εννοείτε την AAPL.US.",
    ],
)
def test_facts_and_doubt_are_not_a_view(text):
    assert conduct.own_view(text) is None


def test_both_prompts_carry_the_rule():
    from stonks.assistant.prompt import chat_system_prompt, system_prompt

    for text in (system_prompt(), chat_system_prompt()):
        assert "You are a program, not a person." in text
