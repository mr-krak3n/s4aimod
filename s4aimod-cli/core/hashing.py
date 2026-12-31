"""FNV-1 hashes used by the game (over the lowercased text, UTF-8)."""

FNV32_EMPTY = 0x811C9DC5


def _fnv(data, h, prime, mask):
    for b in data:
        h = (h * prime & mask) ^ b
    return h


def _bytes(s):
    return s.lower().encode("utf-8", "surrogateescape")


def fnv32(s):
    return _fnv(_bytes(s), FNV32_EMPTY, 0x01000193, 0xFFFFFFFF)


def fnv24(s):
    h = fnv32(s)
    return (h >> 24) ^ (h & 0xFFFFFF)


def fnv64(s):
    return _fnv(_bytes(s), 0xCBF29CE484222325, 0x100000001B3, 0xFFFFFFFFFFFFFFFF)


def fnv56(s):
    """FNV64 folded to 56 bits: leaves the high byte free (language in STBLs)."""
    h = fnv64(s)
    return (h >> 56) ^ (h & 0xFFFFFFFFFFFFFF)


def high_bit32(s): return fnv32(s) | 0x80000000
def high_bit64(s): return fnv64(s) | 0x8000000000000000
