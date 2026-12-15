"""Starter rule specs offered to the Studio rule builder as templates.

Each public module of this package holds one template as ``TEMPLATE``, so a
new template is one new module and no list is edited (REQ-STRAT-XC-7).
``order`` sets where the Studio lists it.
"""

from __future__ import annotations

from types import ModuleType

from stonks.core.discovery import DuplicatePluginError, public_modules
from stonks.strategies.rules.templates._base import RuleTemplate

__all__ = ["TEMPLATES", "RuleTemplate", "discover_templates"]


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


TEMPLATES: dict[str, RuleTemplate] = discover_templates()
