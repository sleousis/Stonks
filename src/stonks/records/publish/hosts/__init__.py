"""The seam to the place public files live, apart from Stonks
(REQ-LEAD-PUB-3).

A :class:`PublicHost` gets the files of one or more public folders and
keeps exactly those: a file it holds from an earlier version and is not
given again is taken away, and a folder given no files goes. All folders of
one call change or none does. Hosts register with :func:`register_host` and are found in
this package's modules, so a new host is one new module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import ClassVar

from stonks.core.discovery import import_once, register_into
from stonks.records.settings import PublishSettings


class PublicHostError(RuntimeError):
    """The host did not take the files. The message is a plain sentence
    shown to the record's owner."""


class PublicHost(ABC):
    name: ClassVar[str]

    @classmethod
    @abstractmethod
    def from_settings(cls, settings: PublishSettings) -> PublicHost:
        """Raises :class:`PublicHostError` while it is not set up."""

    @abstractmethod
    def put(self, folders: Mapping[str, Mapping[str, bytes]]) -> None:
        """Make each folder's files its whole public content, and take away
        a folder with none. Raises :class:`PublicHostError` and leaves every
        folder as it was when it cannot."""


_HOSTS: dict[str, type[PublicHost]] = {}


def register_host(cls: type[PublicHost]) -> type[PublicHost]:
    """Class decorator adding a public host by its ``name``."""
    return register_into(_HOSTS, cls.name, cls, what="public host")


def registered_hosts() -> list[str]:
    import_once("stonks.records.publish.hosts")
    return sorted(_HOSTS)


def build_host(settings: PublishSettings) -> PublicHost:
    """The host ``settings.host`` names, built from the settings."""
    import_once("stonks.records.publish.hosts")
    cls = _HOSTS.get(settings.host)
    if cls is None:
        raise PublicHostError(
            f"no public host {settings.host!r}: pick one of {', '.join(sorted(_HOSTS))}"
        )
    return cls.from_settings(settings)


__all__ = [
    "PublicHost",
    "PublicHostError",
    "build_host",
    "register_host",
    "registered_hosts",
]
