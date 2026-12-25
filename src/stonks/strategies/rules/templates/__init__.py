"""Starting points for a strategy, each titled by its idea (REQ-FLOW-START-2).

Each says what it does, when it fails and who might be on the other side of
its trades, in English and Greek. They are never sorted or picked by a past
return (P1), and a build check proves each one trades often enough on the
stored test bars that a first test is never "too few trades to judge".

Each public module of this package holds one template as ``TEMPLATE``, so a
new template is one new module and no list is edited (REQ-STRAT-XC-7).
``order`` sets where the Studio lists it.
"""

from __future__ import annotations

from types import ModuleType

from stonks.core.discovery import DuplicatePluginError, public_modules
from stonks.strategies.rules.templates._base import RuleTemplate, Said

__all__ = ["FIRST_TEMPLATE", "TEMPLATES", "RuleTemplate", "Said", "discover_templates"]


def discover_templates(package: ModuleType | str = __name__) -> dict[str, RuleTemplate]:
    """``id -> template`` for the ``TEMPLATE`` of every public module of
    ``package``, by ``order`` then id. A module without one is skipped."""
    found: dict[str, tuple[str, RuleTemplate]] = {}
    for module in public_modules(package, skip=()):
        template = getattr(module, "TEMPLATE", None)
        if not isinstance(template, RuleTemplate):
            continue
        if template.id in found:
            raise DuplicatePluginError(
                f"template id {template.id!r} is used by both {found[template.id][0]} "
                f"and {module.__name__}"
            )
        found[template.id] = (module.__name__, template)
    ordered = sorted((t for _, t in found.values()), key=lambda t: (t.order, t.id))
    return {t.id: t for t in ordered}


#: In the order a person reads them, never by a past return (P1).
TEMPLATES: dict[str, RuleTemplate] = discover_templates()
#: The template a person's first visit to the Studio opens (REQ-FLOW-START-1).
FIRST_TEMPLATE = "rsi_mean_reversion"
