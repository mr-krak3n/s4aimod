"""Synthetic save game and protobuf schemas for the save reading tests."""

import struct
import zipfile

from s4aimod.core.dbpf import Key, Package

DOUBLE, FLOAT, INT64, UINT64, INT32, FIXED64, FIXED32, BOOL, STRING = range(1, 10)
MESSAGE, BYTES, UINT32, ENUM, SFIXED32, SFIXED64, SINT32, SINT64 = range(11, 19)
OPT, REQ, REP = 1, 2, 3
NS = "EA.Sims4.Persistence"
SAVE_TYPE, ZONE_TYPE = 0x0000000D, 0x00000006

ZONE_A, ZONE_B = 0x0F1913BC64C18C70, 0x0F1913BC64C5D2D5
HOUSE, SIM_A, SIM_B = 0x0A00000000000001, 0x0B00000000000001, 0x0B00000000000002
HOOD = 0x0C00000000000001


def varint(n):
    n &= (1 << 64) - 1
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def f_int(num, v):
    return varint(num << 3) + varint(v)


def f_bytes(num, v):
    v = v.encode() if isinstance(v, str) else v
    return varint(num << 3 | 2) + varint(len(v)) + v


def f_fixed64(num, v):
    return varint(num << 3 | 1) + struct.pack("<Q", v)


def f_float(num, v):
    return varint(num << 3 | 5) + struct.pack("<f", v)


def field(name, num, kind, label=OPT, ref=None):
    out = f_bytes(1, name) + f_int(3, num) + f_int(4, label) + f_int(5, kind)
    return out + (f_bytes(6, "." + ref) if ref else b"")


def message(name, *fields, nested=(), enums=()):
    return (f_bytes(1, name) + b"".join(f_bytes(2, f) for f in fields)
            + b"".join(f_bytes(3, m) for m in nested) + b"".join(f_bytes(4, e) for e in enums))


def enum(name, **values):
    return f_bytes(1, name) + b"".join(f_bytes(2, f_bytes(1, k) + f_int(2, v)) for k, v in values.items())


def proto_file(name, package, messages=(), enums=()):
    """Serialized FileDescriptorProto."""
    return (f_bytes(1, name) + f_bytes(2, package) + b"".join(f_bytes(4, m) for m in messages)
            + b"".join(f_bytes(5, e) for e in enums))


def descriptors():
    """Subset of the game schemas, with their real field numbers."""
    p = NS + "."
    common = proto_file("S4Common.proto", "EA.Sims4", [message("IdList", field("ids", 1, FIXED64, REP))])
    main = proto_file("FileSerialization.proto", NS, [
        message("AccountData", field("nucleus_id", 1, FIXED64, REQ), field("persona_name", 2, STRING, REQ),
                field("email", 3, STRING), field("client_version", 10, STRING)),
        message("SaveSlotData", field("slot_id", 1, FIXED64), field("last_zone", 5, FIXED64),
                field("slot_name", 9, STRING), field("timestamp", 10, UINT64),
                field("active_household_id", 11, UINT64)),
        message("LotCoord", field("x", 1, FLOAT), field("y", 2, FLOAT), field("z", 3, FLOAT)),
        message("ObjectData", field("object_id", 1, FIXED64), field("owner_id", 2, FIXED64),
                field("parent_id", 3, FIXED64), field("position", 5, MESSAGE, ref=p + "LotCoord"),
                field("type", 8, UINT32), field("level", 9, INT32), field("attributes", 12, BYTES),
                field("cost", 13, UINT32), field("guid", 30, UINT64),
                field("unique_inventory", 31, MESSAGE, ref=p + "ObjectList")),
        message("ObjectList", field("objects", 1, MESSAGE, REP, p + "ObjectData")),
        message("ZoneObjectData", field("zone_id", 1, FIXED64), field("architecture_data", 2, BYTES, REP),
                field("objects", 3, MESSAGE, REP, p + "ObjectList"), field("active_data_index", 4, INT32),
                field("sub_venue_keys", 5, FIXED64, REP)),
        message("GameplayHouseholdData", field("billable_household_value", 1, UINT32)),
        message("HouseholdData", field("household_id", 2, FIXED64, REQ), field("name", 3, STRING),
                field("home_zone", 4, FIXED64), field("money", 5, UINT64), field("sims", 11, MESSAGE, ref="EA.Sims4.IdList"),
                field("gameplay_data", 16, MESSAGE, ref=p + "GameplayHouseholdData"),
                field("description", 18, STRING), field("hidden", 26, BOOL), field("is_player", 31, BOOL)),
        message("SimData", field("sim_id", 1, FIXED64, REQ), field("zone_id", 2, FIXED64),
                field("household_id", 4, FIXED64), field("first_name", 5, STRING), field("last_name", 6, STRING),
                field("gender", 7, UINT32), field("age", 8, UINT32), field("voice_pitch", 9, FLOAT),
                field("zone_name", 25, STRING), field("household_name", 22, STRING),
                field("significant_other", 15, FIXED64), field("facial_attr", 18, BYTES),
                field("sim_creation_path", 52, ENUM, ref=p + "SimData.SimCreationPath"),
                field("first_name_key", 55, UINT32), field("last_name_key", 56, UINT32),
                field("extended_species", 60, UINT32),
                enums=[enum("SimCreationPath", SIMCREATION_NONE=0, SIMCREATION_INIT=1)]),
        message("ZoneData", field("zone_id", 1, FIXED64), field("name", 2, STRING), field("world_id", 3, UINT32),
                field("lot_id", 4, UINT32), field("household_id", 6, FIXED64), field("neighborhood_id", 10, FIXED64),
                field("description", 14, STRING), field("spawn_point_ids", 15, FIXED64, REP),
                field("bedroom_count", 16, UINT32), field("bathroom_count", 17, UINT32)),
        message("NeighborhoodData", field("neighborhood_id", 1, FIXED64), field("name", 3, STRING),
                field("region_id", 4, UINT64)),
        message("SaveGameData", field("guid", 1, UINT32), field("save_slot", 2, MESSAGE, ref=p + "SaveSlotData"),
                field("account", 3, MESSAGE, ref=p + "AccountData"),
                field("neighborhoods", 4, MESSAGE, REP, p + "NeighborhoodData"),
                field("households", 5, MESSAGE, REP, p + "HouseholdData"),
                field("sims", 6, MESSAGE, REP, p + "SimData"), field("zones", 7, MESSAGE, REP, p + "ZoneData")),
    ])
    return [common, main]


def pyc(descriptor):
    """Minimal 3.7 pyc with the descriptor as a latin-1 `str`, like the game's *_pb2."""
    def i32(n):
        return struct.pack("<i", n)

    def text(s):
        b = s.encode("utf-8")
        return b"u" + i32(len(b)) + b

    def raw(b):
        return b"s" + i32(len(b)) + b
    empty = b")\0"
    code = (b"c" + i32(0) * 3 + i32(1) + i32(64) + raw(b"d\0S\0") + b")\2" + text(descriptor.decode("latin-1")) + b"N"
            + empty * 4 + text("x_pb2.py") + text("<module>") + i32(1) + raw(b""))
    return b"\x42\x0d\x0d\x0a" + bytes(12) + code


def write_generated(path, files=None):
    """Imitates Game/Bin/Python/generated.zip."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("protocolbuffers/__init__.pyc", b"")
        for i, d in enumerate(descriptors() if files is None else files):
            z.writestr(f"protocolbuffers/F{i}_pb2.pyc", pyc(d))
    return path


def save_game():
    """SaveGameData: 1 neighborhood, 1 household, 2 sims (the second without a written name) and 2 lots."""
    slot = f_fixed64(1, 7) + f_fixed64(5, ZONE_A) + f_bytes(9, "Mi partida") + f_int(10, 1000) + f_int(11, HOUSE)
    account = f_fixed64(1, 99) + f_bytes(2, "persona") + f_bytes(3, "secreto@example.com") + f_bytes(10, "1.2.3")
    hood = f_fixed64(1, HOOD) + f_bytes(3, "Willow Creek") + f_int(4, 5)
    house = (f_fixed64(2, HOUSE) + f_bytes(3, "Ñandú") + f_fixed64(4, ZONE_A) + f_int(5, 20000)
             + f_bytes(11, f_bytes(1, struct.pack("<2Q", SIM_A, SIM_B))) + f_bytes(16, f_int(1, 321)) + f_int(31, 1))
    sim_a = (f_fixed64(1, SIM_A) + f_fixed64(2, ZONE_A) + f_fixed64(4, HOUSE) + f_bytes(5, "Ana") + f_bytes(6, "Ñandú")
             + f_int(7, 8192) + f_int(8, 16) + f_float(9, 0.5) + f_bytes(22, "Ñandú") + f_bytes(18, b"\0\1\2")
             + f_int(52, 1) + f_int(60, 1))
    sim_b = (f_fixed64(1, SIM_B) + f_fixed64(4, HOUSE) + f_int(7, 4096) + f_int(8, 128) + f_int(55, 0xBEEF)
             + f_int(60, 4))
    zone_a = (f_fixed64(1, ZONE_A) + f_bytes(2, "Casa") + f_int(3, 11) + f_int(4, 22) + f_fixed64(6, HOUSE)
              + f_fixed64(10, HOOD) + f_fixed64(15, 1) + f_fixed64(15, 2) + f_int(16, 3) + f_int(17, 2))
    zone_b = f_fixed64(1, ZONE_B) + f_bytes(2, "Parque") + f_fixed64(10, HOOD)
    return (f_int(1, 123) + f_bytes(2, slot) + f_bytes(3, account) + f_bytes(4, hood) + f_bytes(5, house)
            + f_bytes(6, sim_a) + f_bytes(6, sim_b) + f_bytes(7, zone_a) + f_bytes(7, zone_b)
            + f_bytes(999, b"campo desconocido"))


def zone_objects():
    """ZoneObjectData of ZONE_A: 2 objects; the second holds another inside its inventory."""
    inner = f_fixed64(1, 0x33) + f_int(30, 3003)
    first = f_fixed64(1, 0x11) + f_bytes(5, f_float(1, 1.5) + f_float(3, 2.5)) + f_int(9, -1) + f_int(13, 50) + f_int(30, 1001)
    second = f_fixed64(1, 0x22) + f_int(13, 70) + f_int(30, 2002) + f_bytes(31, f_bytes(1, inner))
    return f_fixed64(1, ZONE_A) + f_bytes(2, b"\0" * 8) + f_bytes(3, f_bytes(1, first) + f_bytes(1, second))


def write_save(path, main=None):
    p = Package()
    p.put(Key(SAVE_TYPE, 0, 0x648B0D83), save_game() if main is None else main)
    p.put(Key(ZONE_TYPE, 0, ZONE_A), zone_objects())
    p.save(path)
    return path
