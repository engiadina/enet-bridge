"""Synthetic eNet Server project exports (.iex) for the tests – built from scratch in the layout iex.py reads
(never from a real export): .rec tables with a field schema and fixed-length records, .blb slot files for lists and
values, .collection/<ID>.rec tables for lists, zipped into project/<UUID> inside the outer ZIP."""
from __future__ import annotations

import io
import struct
import zipfile
from typing import Any

STR_MAX = 40  # characters of a string field
SHORT = 85  # field size of type IDs: tag + u32 length + ASCII
KINDS = {"i32": (0x01, 5), "i64": (0x02, 9), "str": (0x0A, 5 + 2 * STR_MAX), "short": (0x0B, SHORT)}
HEADER = 0x200


def rec(table_id: int, columns: dict[str, str], rows: list[dict[str, Any]]) -> bytes:
    """A .rec table: header (length @8, table ID @0x10, field count and record size @0x38, fields @0x4C)."""
    fields = b""
    for name, kind in columns.items():
        ftype, fsize = KINDS[kind]
        raw_name = name.encode("utf-16-be")
        entry = struct.pack(">H", len(name)) + raw_name + struct.pack(">II", ftype, fsize)
        fields += struct.pack(">I", 4 + len(entry)) + entry
    recsize = 4 + sum(KINDS[k][1] for k in columns.values())
    head = bytearray(HEADER)
    struct.pack_into(">I", head, 8, HEADER)
    struct.pack_into(">I", head, 0x10, table_id)
    struct.pack_into(">II", head, 0x38, len(columns), recsize)
    head[0x4C:0x4C + len(fields)] = fields
    body = b""
    for row in rows:
        r = b"\x00\x00\x00\x01" if row.get("_valid", True) else b"\x00\x00\x00\x00"
        for name, kind in columns.items():
            r += _field(kind, row.get(name))
        body += r
    return bytes(head) + body


def _field(kind: str, v: Any) -> bytes:
    size = KINDS[kind][1]
    if v is None:
        return b"\x80" + bytes(size - 1)
    if kind == "i32":
        return b"\x00" + struct.pack(">i", v)
    if kind == "i64":
        return b"\x00" + struct.pack(">q", v)
    if kind == "str":
        data = v.encode("utf-16-be")
        return (b"\x00" + struct.pack(">HH", STR_MAX, len(v)) + data).ljust(size, b"\x00")
    data = v.encode()
    return (b"\x00" + struct.pack(">I", len(data)) + data).ljust(size, b"\x00")


def blb(slots: list[bytes], size: int = 64) -> bytes:
    """A .blb: header 0x18 with the slot size @0x0C, slot = u32 length + i32 next + data."""
    head = bytearray(0x18)
    struct.pack_into(">I", head, 0x0C, size)
    out = bytes(head)
    for data in slots:
        out += (struct.pack(">Ii", len(data), -1) + data).ljust(size, b"\x00")
    return out


def refs(*references: int) -> bytes:
    """blb slot with a reference list: `4e` + u32 count + int64 references."""
    return b"\x4e" + struct.pack(">I", len(references)) + b"".join(struct.pack(">q", r) for r in references)


def value(text: str) -> bytes:
    """blb slot of a DeviceValue: 5 bytes prefix + "type:value"."""
    return b"\x00" * 5 + text.encode()


class Export:
    """Collects the files of a project database and writes the .iex."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.ids: dict[str, int] = {}
        self._collections = 900

    def table_id(self, name: str) -> int:
        return self.ids.setdefault(name, 100 + len(self.ids))

    def ref(self, name: str, idx: int) -> int:
        return self.table_id(name) << 32 | idx

    def add(self, name: str, columns: dict[str, str], rows: list[dict[str, Any]]) -> None:
        self.files[name] = rec(self.table_id(name), columns, rows)

    def add_blb(self, name: str, slots: list[bytes]) -> None:
        self.files[name] = blb(slots)

    def collection(self, *references: int) -> int:
        """List as its own table .collection/<ID>.rec; reference = ID << 32 | 0x7fffffff."""
        self._collections += 1
        self.files[f".collection/{self._collections}.rec"] = rec(
            self._collections, {".ref": "i64"}, [{".ref": r} for r in references] + [{".ref": 0, "_valid": False}])
        return self._collections << 32 | 0x7FFFFFFF

    def write(self, path) -> None:
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            for name, data in self.files.items():
                z.writestr(f"db/{name}", data)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("project/", b"")
            z.writestr("project/00000000-0000-0000-0000-000000000001", inner.getvalue())
