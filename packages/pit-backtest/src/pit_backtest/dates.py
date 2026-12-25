"""Cached integer date encoding for zero-overhead simulation loops."""
from __future__ import annotations

from datetime import date

_ISO_TO_I32: dict[str, int] = {}
_ISO_TO_ORD: dict[str, int] = {}
_I32_TO_ISO: dict[int, str] = {}
_ORD_TO_I32: dict[int, int] = {}


def iso_to_i32(val: str) -> int:
    s = val[:10]
    hit = _ISO_TO_I32.get(s)
    if hit is not None:
        return hit
    out = int(s[0:4]) * 10000 + int(s[5:7]) * 100 + int(s[8:10])
    _ISO_TO_I32[s] = out
    _I32_TO_ISO[out] = s
    return out


def i32_to_iso(val: int) -> str:
    hit = _I32_TO_ISO.get(val)
    if hit is not None:
        return hit
    yr = val // 10000
    mo = (val // 100) % 100
    dy = val % 100
    s = f"{yr:04d}-{mo:02d}-{dy:02d}"
    _I32_TO_ISO[val] = s
    return s


def iso_to_ord(val: str) -> int:
    s = val[:10]
    hit = _ISO_TO_ORD.get(s)
    if hit is not None:
        return hit
    d = date.fromisoformat(s)
    o = d.toordinal()
    i32 = d.year * 10000 + d.month * 100 + d.day
    _ISO_TO_ORD[s] = o
    _ISO_TO_I32[s] = i32
    _I32_TO_ISO[i32] = s
    _ORD_TO_I32[o] = i32
    return o


def ord_to_i32(val: int) -> int:
    hit = _ORD_TO_I32.get(val)
    if hit is not None:
        return hit
    d = date.fromordinal(val)
    i32 = d.year * 10000 + d.month * 100 + d.day
    _ORD_TO_I32[val] = i32
    _I32_TO_ISO[i32] = d.isoformat()
    return i32


def add_calendar_months(yr: int, mo: int, delta_months: int) -> tuple[int, int]:
    total = (yr * 12 + (mo - 1)) + delta_months
    return total // 12, (total % 12) + 1
