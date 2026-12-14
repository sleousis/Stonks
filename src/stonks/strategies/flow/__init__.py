"""A strategy as a document of blocks and connections (docs/design/visual-studio.md).

- :mod:`~stonks.strategies.flow.document`: the document and its limits.
- :mod:`~stonks.strategies.flow.registry`: the blocks, one module each.
- :mod:`~stonks.strategies.flow.checking`: every problem, and the rules it runs as.
- :mod:`~stonks.strategies.flow.edits`: the one function that changes a document.
- :mod:`~stonks.strategies.flow.meaning`: what a strategy does, as one code.
- :mod:`~stonks.strategies.flow.rules_v1`: to and from a version 1 rule spec.
"""

from stonks.strategies.flow.checking import Check, check
from stonks.strategies.flow.document import FlowDocument, FlowView
from stonks.strategies.flow.edits import Applied, FlowEdit, FlowState, apply_edits, diff
from stonks.strategies.flow.meaning import meaning_of, meaning_of_rules
from stonks.strategies.flow.problems import FlowRefused, Problem
from stonks.strategies.flow.registry import block_registry, search_blocks
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.flow.words import Words

__all__ = [
    "Applied",
    "Check",
    "FlowDocument",
    "FlowEdit",
    "FlowRefused",
    "FlowState",
    "FlowView",
    "Problem",
    "Words",
    "apply_edits",
    "block_registry",
    "check",
    "diff",
    "meaning_of",
    "meaning_of_rules",
    "open_rules",
    "search_blocks",
]
