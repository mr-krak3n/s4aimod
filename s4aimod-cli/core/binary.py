"""Binary reader with bounds checking and position logging."""

import struct

from .errors import S4Error


class Reader:
    def __init__(self, data, pos=0, what="recurso"):
        self.data, self.pos, self.what = data, pos, what

    def take(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise S4Error("BAD_FORMAT", f"{self.what}: datos truncados",
                          offset=self.pos, wanted=n, size=len(self.data))
        b = self.data[self.pos:self.pos + n]
        self.pos += n
        return b

    def unpack(self, fmt):
        v = struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))
        return v[0] if len(v) == 1 else v

    def u8(self): return self.unpack("B")
    def u16(self): return self.unpack("H")
    def u32(self): return self.unpack("I")
    def u64(self): return self.unpack("Q")
    def i16(self): return self.unpack("h")
    def i32(self): return self.unpack("i")
    def f32(self): return self.unpack("f")


def cstring(data, pos):
    if not 0 <= pos < len(data):
        raise S4Error("BAD_FORMAT", "desplazamiento de cadena fuera del recurso", offset=pos)
    end = data.find(b"\0", pos)
    if end < 0:
        raise S4Error("BAD_FORMAT", "cadena sin terminador", offset=pos)
    return data[pos:end].decode("utf-8", "surrogateescape")
