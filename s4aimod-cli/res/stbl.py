"""String tables (STBL v5). The language is the high byte of the instance."""

import struct

from ..core.binary import Reader
from ..core.errors import S4Error

LOCALES = {
    0x00: "en-US", 0x01: "zh-CN", 0x02: "zh-TW", 0x03: "cs-CZ", 0x04: "da-DK", 0x05: "nl-NL",
    0x06: "fi-FI", 0x07: "fr-FR", 0x08: "de-DE", 0x0B: "it-IT", 0x0C: "ja-JP", 0x0D: "ko-KR",
    0x0E: "no-NO", 0x0F: "pl-PL", 0x11: "pt-BR", 0x12: "ru-RU", 0x13: "es-ES", 0x15: "sv-SE",
}
CODES = {v.lower(): k for k, v in LOCALES.items()}


def locale(instance):
    c = instance >> 56
    return LOCALES.get(c, f"0x{c:02X}")


def parse_locale(text):
    t = text.lower()
    if t in CODES:
        return CODES[t]
    hits = [c for n, c in CODES.items() if n.split("-")[0] == t]
    if len(hits) == 1:
        return hits[0]
    raise S4Error("BAD_VALUE", f"unknown or ambiguous language: {text}", valid=list(LOCALES.values()))


def with_locale(instance, code):
    return instance & 0x00FFFFFFFFFFFFFF | code << 56


def decode(data):
    """Returns [(key, flags, text)] keeping the order."""
    r = Reader(data, what="STBL")
    if r.take(4) != b"STBL":
        raise S4Error("BAD_FORMAT", "not an STBL")
    ver = r.u16()
    if ver != 5:
        raise S4Error("UNSUPPORTED", f"STBL version {ver}")
    if r.u8():
        raise S4Error("UNSUPPORTED", "STBL with internal compression")
    n = r.u64()
    r.take(6)
    out = []
    for _ in range(n):
        key, flags, ln = r.unpack("IBH")
        out.append((key, flags, r.take(ln).decode("utf-8", "surrogateescape")))
    return out


def encode(rows):
    body, total = [], 0
    for key, flags, text in rows:
        b = text.encode("utf-8", "surrogateescape")
        if len(b) > 0xFFFF:
            raise S4Error("BAD_VALUE", "text longer than 65535 bytes", key=f"0x{key:08X}")
        body.append(struct.pack("<IBH", key, flags, len(b)) + b)
        total += len(b) + 1
    return b"STBL" + struct.pack("<HBQHI", 5, 0, len(body), 0, total) + b"".join(body)
