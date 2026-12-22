"""Text in both console languages.

The server writes whole sentences in English and Greek, so no client builds
one from pieces it would have to translate (REQ-FLOW-LANG-1).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Words:
    """One text in English and Greek."""

    en: str
    el: str

    def fill(self, **values: Words | str | int | float) -> Words:
        """This text with each ``{name}`` replaced, per language."""

        def pick(lang: str) -> dict[str, object]:
            return {k: getattr(v, lang) if isinstance(v, Words) else v for k, v in values.items()}

        return Words(self.en.format(**pick("en")), self.el.format(**pick("el")))

    def first_upper(self) -> Words:
        return Words(self.en[:1].upper() + self.en[1:], self.el[:1].upper() + self.el[1:])

    def texts(self) -> tuple[str, str]:
        return (self.en, self.el)


def listed(names: list[Words]) -> Words:
    """``A, B and C``."""
    if len(names) == 1:
        return names[0]
    return Words(
        f"{', '.join(n.en for n in names[:-1])} and {names[-1].en}",
        f"{', '.join(n.el for n in names[:-1])} και {names[-1].el}",
    )
