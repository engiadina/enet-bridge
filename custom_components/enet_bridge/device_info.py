"""Device info as a plain dict, for Home Assistant before and after device infos became dataclasses.

HA 2026.12 turned DeviceInfo/ChildDeviceInfo from TypedDicts into dataclasses; reading them like a dict (`**info`,
`info.get(...)`, `info[...]`) still works there but is deprecated (stops working in 2027.12). The minimum version of
the integration (2026.10) still has the TypedDicts, which have no `as_dict()`.
"""
from __future__ import annotations

from typing import Any


def as_dict(info: Any) -> dict[str, Any]:
    """The set fields of a device info (unset fields are left out, like unpacking the TypedDict)."""
    if info is None:
        return {}
    return info.as_dict() if hasattr(info, "as_dict") else dict(info)
