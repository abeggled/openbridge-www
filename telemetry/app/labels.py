"""Which reported values the statistics may name.

Anyone can send a ping, so every free-text value is untrusted. Only values
listed or matched here get a group of their own; the rest counts as ``other``.
Enumerated fields are already limited by ``ping.schema.json``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date

OTHER = "other"
DEV_VERSION = "dev-version"

ADAPTERS = frozenset({
    "anwesenheitssimulation", "go2rtc", "home_assistant", "iobroker", "knx", "message", "modbus_rtu", "modbus_tcp",
    "mqtt", "onewire", "snmp", "webhook", "zeitschaltuhr",
})  # fmt: skip
ARCHES = frozenset({
    "AMD64", "aarch64", "amd64", "arm64", "armv6l", "armv7l", "armv8l", "i386", "i686", "ppc64le", "riscv64", "s390x",
    "unknown", "x86_64",
})  # fmt: skip
OS_IDS = frozenset({
    "almalinux", "alpine", "amzn", "arch", "archarm", "centos", "debian", "devuan", "endeavouros", "fedora", "gentoo",
    "kali", "linuxmint", "manjaro", "nixos", "ol", "opensuse-leap", "opensuse-tumbleweed", "pop", "raspbian", "rhel",
    "rocky", "sles", "ubuntu", "unknown", "void",
})  # fmt: skip

# The version contract of OBS (obs/update/versions.py): CalVer, release candidate, nightly.
_RELEASE = re.compile(r"20\d{2}\.(?:[1-9]|1[0-2])\.\d{1,3}(?:-RC\d{1,3})?", re.IGNORECASE)
_NIGHTLY = re.compile(r"nightly-(20\d{2})(\d{2})(\d{2})(?:-[0-9a-f]{7,40})?")


def version(value: str) -> str:
    """The release; a nightly without its commit, which would be free text again."""
    if value == DEV_VERSION:
        return value
    if _RELEASE.fullmatch(value):
        return value.upper()
    if match := _NIGHTLY.fullmatch(value):
        year, month, day = match.groups()
        try:
            date(int(year), int(month), int(day))
        except ValueError:
            return OTHER
        return f"nightly-{year}{month}{day}"
    return OTHER


def _known(values: frozenset[str]) -> Callable[[str], str]:
    return lambda value: value if value in values else OTHER


LABELS: dict[str, Callable[[str], str]] = {
    "version": version,
    "arch": _known(ARCHES),
    "os_id": _known(OS_IDS),
    "adapters": _known(ADAPTERS),
}


def label(field: str, value: str) -> str:
    """The name *value* is published under."""
    return LABELS[field](value) if field in LABELS else value
