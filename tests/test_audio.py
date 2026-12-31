"""Tests of s4aimod.res.audio. Those that decode sound need ffmpeg in the PATH."""

import array
import hashlib
import io
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest import mock

from s4aimod import config
from s4aimod.core.errors import S4Error
from s4aimod.res import audio

FFMPEG = config.tool({}, "ffmpeg")


def mp3(rate_index=0, mono=False, frames=40):
    """MPEG-1 layer III MP3 at 128 kbit/s with empty frames."""
    rate = (44100, 48000, 32000)[rate_index]
    head = bytes([0xFF, 0xFB, 0x90 | rate_index << 2, 0xC0 if mono else 0x00])
    return (head + bytes(144 * 128000 // rate - 4)) * frames


def noisy(frames=30, mono=False, rate_index=0, seed=1):
    """MP3 with random data that uses the bit reservoir, and its frames as `_granules` gives them."""
    r, ch, out = random.Random(seed), 1 if mono else 2, []
    mode = 0xC0 | rate_index << 4 | (0xC if mono else 0x4)
    for _ in range(frames):
        frame = [mode]
        for i in (0, 1):
            sizes = [r.randrange(1500) for _ in range(ch)]
            side = 0
            for n in sizes:
                side = side << audio.SIDE | n << audio.SIDE - 12 | r.getrandbits(audio.SIDE - 12)
            frame.append(audio._pack(mode, i, r.getrandbits(4 * ch) if i else 0, side, r.getrandbits(sum(sizes) + 1) >> 1,
                                     sum(sizes)))
        out.append(tuple(frame))
    return audio._to_mp3([unpack(f) for f in out]), out


def unpack(frame):
    return tuple(audio._unpack(g, 0, len(g)) for g in frame[1:])


def sound(data):
    """Stretches of an audio, without the position of each granule in the file."""
    return [(n, delay, [([[g[:-1] for g in f] for f in frames], pcm) for frames, pcm in streams])
            for n, delay, streams in audio._segments(data)]


def tagged(delay, pad, mono=False, frames=5):
    d = bytearray(mp3(mono=mono, frames=frames + 1))
    p = 21 if mono else 36
    d[p:p + 12] = b"Info" + struct.pack(">II", 15, frames)
    d[p + 141:p + 144] = (delay << 12 | pad).to_bytes(3, "big")
    return bytes(d)


def snr(channels=2, rate=44100, samples=1000, body=b"x" * 20):
    return struct.pack(">IIII", 5 << 24 | (channels - 1) << 18 | rate, samples, 8 + len(body), samples) + body


def blocks(sns):
    """[(mark, samples, content)]"""
    out, p = [], 0
    while p < len(sns):
        word, samples = struct.unpack_from(">II", sns, p)
        size = word & 0xFFFFFF
        out.append((word >> 24, samples, sns[p + 8:p + size]))
        p += size
    return out


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def write(self, name, data):
        p = os.path.join(self.dir, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def code(self, code, fn, *a, **kw):
        with self.assertRaises(S4Error) as c:
            fn(*a, **kw)
        self.assertEqual(c.exception.code, code, c.exception.message)
        return c.exception


class Encode(Base):
    def test_same_bytes_as_ealayer3(self):
        # fingerprints of what patched ealayer3 0.7.0 gave, now with the structure the game accepts
        a, b = self.write("a.mp3", noisy()[0]), self.write("b.mp3", noisy(mono=True, seed=2)[0])
        for single, expected in ((True, "a2a8b4a9132435ec8774389b77642cd6"), (False, "08f0960163f404c1188950266f9460a6")):
            got = hashlib.sha256(audio.to_snr([a, b], single_block=single)).hexdigest()
            self.assertEqual(got[:32], expected)

    def test_single(self):
        for mono in (False, True):
            data, frames = noisy(mono=mono)
            out = audio.to_snr(self.write("ñandú 日本.mp3", data))
            i = audio.info(out)
            self.assertEqual((i["channels"], i["sample_rate"], i["samples"], i["blocks"]),
                             (1 if mono else 2, 44100, 1152 * len(frames), 1))
            quiet = b"".join(audio._silence(frames[0][0], n) for n in (0, 1))
            self.assertEqual(out[16:], b"".join(a + b for _, a, b in frames) + quiet)

    def test_streamed(self):
        for count in (1, 2, 5):
            for extra in (0, 576, 1376):
                with self.subTest(count=count, extra=extra):
                    a = self.write("a.mp3", noisy(count)[0])
                    b = self.write("b.mp3", noisy(count + 1, mono=True)[0])  # the length is trimmed
                    total = count * 1152 - extra
                    out = audio.to_snr([a, b], single_block=False, total=total)
                    if total <= 47:  # does not fit in the last block: not applied
                        total = count * 1152
                    self.assertEqual((audio.info(out)["samples"], len(out) % 64), (total, 0))
                    first, *middle, last = blocks(out)
                    self.assertEqual((first[:2], last[0]), ((0, 47), 0x80))
                    self.assertEqual({m[:2] for m in middle} - {(0, 1152)}, set())
                    p, seen = 0, []
                    while p < len(first[2]):
                        g = audio._unpack(first[2], p, len(first[2]))
                        seen.append(g[6])
                        p = g[-1]
                    self.assertEqual(seen, [None, None, bytes(188), bytes(94)])
                    [(samples, delay, streams)] = audio._segments(out)
                    self.assertEqual((samples, delay, len(streams)), (total, 1105, 2))

    def test_header(self):
        for monos in ((False,), (True,), (True, False), (False,) * 8):
            with self.subTest(monos=monos):
                paths = [self.write(f"{i}.mp3", mp3(mono=m)) for i, m in enumerate(monos)]
                sns = audio.to_snr(paths, single_block=False)
                h = audio.header(sns)
                i = audio.info(h)
                self.assertEqual((len(h), i["channels"], i["sample_rate"], i["samples"], i["flags_raw"]),
                                 (8, sum(2 - m for m in monos), 44100, 40 * 1152, "0x2"))
        two = audio.to_snr(self.write("a.mp3", mp3(frames=2)), single_block=False)
        self.assertEqual(audio.header(two).hex(), "0504ac4440000900")
        h = audio.header(two, loop=True)
        self.assertEqual((h[:4], h[4] >> 5, h[8:]), (audio.header(two)[:4], 3, bytes(8)))
        self.assertEqual(audio.info(h)["loop_start"], 0)
        for bad in (b"", two[:-1], struct.pack(">II", 0x80000008, 0)):
            self.code("BAD_FORMAT", audio.header, bad)

    def test_length(self):
        a, b = self.write("a.mp3", tagged(576, 800)), self.write("b.mp3", tagged(576, 900, True))
        self.assertEqual(audio.length([a]), 5 * 1152 - 1376)
        self.assertEqual(audio.length([a, b]), 5 * 1152 - 1476)
        for bad in (mp3(), tagged(1105, 0)):
            self.assertIsNone(audio.length([a, self.write("c.mp3", bad)]))
        # a tag that does not match the audio does not alter it
        self.assertEqual(audio.to_snr(a, False, 9999999), audio.to_snr(a, False))

    def test_silence(self):
        # the 35 bytes the audios that work in the game end with
        self.assertEqual((audio._silence(0xC6, 0) + audio._silence(0xC6, 1)).hex(),
                         "00c600000348000000400000690000000800c6ff800003480000004000006900000008")

    def test_tag_and_id3_skipped(self):
        for mono, at, magic in ((False, 36, b"Info"), (True, 21, b"Xing"), (True, 36, b"VBRI")):
            for prefix in (b"", b"ID3\x03\0\0\0\0\x01\0" + bytes(128)):
                with self.subTest(magic=magic, prefix=len(prefix)):
                    tag = bytearray(mp3(mono=mono, frames=1))
                    tag[at:at + 4] = magic
                    p = self.write("t.mp3", prefix + bytes(tag) + mp3(mono=mono))
                    self.assertEqual(audio.info(audio.to_snr(p))["samples"], 40 * 1152)

    def test_damaged_mp3(self):
        data, frames = noisy()
        tag = audio._frame(data, 0)[2]
        second = tag + audio._frame(data, tag)[2]
        # without their beginning, the first frames lose data and go silent; the rest stay the same
        got = audio._granules(data, second, 44100, 2)
        self.assertEqual(len(got), len(frames) - 1)
        self.assertEqual(got[-5:], frames[-5:])
        self.assertIn((0xC4, audio._silence(0xC4, 0), audio._silence(0xC4, 1)), got)
        # foreign bytes between frames and a half final frame
        self.assertEqual(audio._granules(data[:second] + b"\xffbasura" + data[second:], tag, 44100, 2), frames)
        self.assertEqual(audio._granules(data[:-10], tag, 44100, 2), frames[:-1])

    def test_bad_inputs(self):
        ok = self.write("a.mp3", mp3())
        self.code("BAD_VALUE", audio.to_snr, [])
        self.code("FILE_NOT_FOUND", audio.to_snr, [ok, os.path.join(self.dir, "no.mp3")])
        for junk in (b"", b"junk", b"RIFF" + bytes(2000), b"\xff\xfb\x90\x00" + b"q" * 2000):
            self.code("BAD_FORMAT", audio.to_snr, [self.write("j.mp3", junk)])
        self.code("BAD_VALUE", audio.to_snr, [ok, self.write("b.mp3", mp3(1))])
        low = self.write("l.mp3", (b"\xff\xf3\x90\x00" + bytes(257)) * 4)
        self.code("BAD_VALUE", audio.to_snr, [low])


class Decode(Base):
    def test_round_trip(self):
        for mono in (False, True):
            for rate in (0, 1, 2):
                data, frames = noisy(mono=mono, rate_index=rate)
                p = self.write("a.mp3", data)
                for single in (True, False):
                    with self.subTest(mono=mono, rate=rate, single=single):
                        d = audio.to_snr(p, single_block=single)
                        back = self.write("b.mp3", audio.from_snr(d))
                        total = audio.length([back])
                        again = audio.to_snr(back, single_block=single, total=total)
                        if single:
                            self.assertEqual((again, total), (d, None))
                            continue
                        # when streaming, the tag says where the sound starts and ends; the empty
                        # frame at the end only changes the split into blocks
                        self.assertEqual(total, 1152 * len(frames))
                        self.assertEqual(sound(again), sound(d))

    def test_streams(self):
        d = audio.to_snr([self.write("a.mp3", noisy()[0]), self.write("b.mp3", noisy(mono=True)[0])])
        self.assertEqual(self.code("BAD_VALUE", audio.from_snr, d).details["streams"], 2)
        self.code("BAD_VALUE", audio.from_snr, d, stream=3)
        for i, ch in ((1, 2), (2, 1)):
            p = self.write("s.mp3", audio.from_snr(d, stream=i))
            self.assertEqual(audio._mp3(p)[2], ch)

    def test_loops(self):
        sns = audio.to_snr(self.write("a.mp3", noisy(5)[0]), single_block=False)
        body = b"".join(struct.pack(">II", len(b) + 8, n) + b for _, n, b in blocks(sns))
        first, rest = blocks(sns)[0], b"".join(b for _, _, b in blocks(sns)[1:])
        block = struct.pack(">II", 8 + len(first[2] + rest), 5760) + first[2] + rest
        for name, data, count in (
                # in memory: sample where it repeats, and the intro in its own block
                ("tipo 1", struct.pack(">III", 5 << 24 | 1 << 18 | 44100, 1 << 29 | 5760, 0) + block, 1),
                ("tipo 1 con introducción",
                 struct.pack(">III", 5 << 24 | 1 << 18 | 44100, 1 << 29 | 11520, 5760) + block * 2, 2),
                ("streaming con introducción", sns * 2, 2), ("sin bloque final", body, 1)):
            with self.subTest(name):
                self.assertEqual([s[0] for s in audio._segments(data)], [5760] * count)
                got = audio.info(audio.to_snr(self.write("l.mp3", audio.from_snr(data))))["samples"]
                self.assertEqual(got, 1152 * 6 * count if count > 1 else 1152 * 6)

    def test_errors(self):
        ok = audio.to_snr(self.write("a.mp3", noisy()[0]))
        self.code("BAD_VALUE", audio.from_snr, ok, "ogg")
        self.code("BAD_VALUE", audio.from_snr, ok, stream=0)
        self.code("TOOL_MISSING", audio.from_snr, ok, "wav")
        self.code("BAD_VALUE", audio.from_snr, struct.pack(">II", 5 << 24 | 44100, 2 << 29 | 7))  # header only
        self.code("UNSUPPORTED", audio.from_snr, bytes([6]) + ok[1:])
        for bad in (ok[:-1], snr(), snr(body=b""), ok[:17] + b"\0" + ok[18:]):
            self.code("BAD_FORMAT", audio.from_snr, bad)

    def test_damaged_never_crashes(self):
        r = random.Random(3)
        ok = audio.to_snr(self.write("a.mp3", noisy(4)[0]), single_block=False)
        for _ in range(500):
            d = bytearray(ok)
            for _ in range(3):
                d[r.randrange(len(d))] = r.randrange(256)
            try:
                audio.from_snr(bytes(d))
            except S4Error as e:
                self.assertIn(e.code, ("BAD_FORMAT", "BAD_VALUE", "UNSUPPORTED"))

    def test_wav_start_is_exact(self):
        # the initial PCM goes in big endian, one channel after another, and replaces what was decoded
        d = audio.to_snr(self.write("a.mp3", noisy(5)[0]), single_block=False)
        pcm = struct.pack(">94h", *range(1, 48), *range(-1, -48, -1))
        d = d.replace(struct.pack(">II", 47, 0) + bytes(188), struct.pack(">II", 47, 0) + pcm)
        raw = array.array("h", [99] * 2 * 1152 * 6)
        with mock.patch.object(audio, "_decode", return_value=raw.tobytes()):
            with wave.open(io.BytesIO(audio.from_snr(d, "wav", ffmpeg="x"))) as w:
                self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (2, 44100, 5760))
                got = struct.unpack("<98h", w.readframes(49))
        self.assertEqual((got[:94:2], got[1:94:2], got[94:]), (tuple(range(1, 48)), tuple(range(-1, -48, -1)), (99,) * 4))

    def test_tool_failures(self):
        d = audio.to_snr(self.write("a.mp3", mp3()))
        done = subprocess.CompletedProcess
        for code, kw in (("TOOL_FAILED", {"return_value": done([], 1, b"", b"boom\n")}),
                         ("TOOL_FAILED", {"return_value": done([], 0, b"", b"")}),
                         ("TOOL_FAILED", {"return_value": done([], 0, b"1234", b"")}),
                         ("TOOL_FAILED", {"side_effect": subprocess.TimeoutExpired("x", 1)}),
                         ("TOOL_MISSING", {"side_effect": OSError("no")})):
            with self.subTest(kw=kw), mock.patch.object(audio.subprocess, "run", **kw):
                self.code(code, audio.from_snr, d, "wav", ffmpeg="x")


class Info(Base):
    def test_snr(self):
        d = audio.info(snr(8, 48000, 96000))
        self.assertEqual((d["form"], d["codec"], d["channels"], d["sample_rate"], d["samples"],
                          d["duration"], d["blocks"]), ("snr", 5, 8, 48000, 96000, 2.0, 1))

    def test_flags_raw(self):
        d = audio.info(struct.pack(">III", 5 << 24 | 44100, 1 << 29 | 7, 3))
        self.assertEqual((d["flags_raw"], d["samples"], d["extra_hex"], d["loop_start"]), ("0x1", 7, "00000003", 3))

    def test_sns(self):
        d = audio.info(struct.pack(">II", 9, 1152) + b"a" + struct.pack(">II", 0x80000008, 0))
        self.assertEqual((d["form"], d["blocks"], d["samples"]), ("sns", 2, 1152))

    def test_bad(self):
        for junk in (b"", b"short", b"PNG\r\n\x1a\n\0\0\0", bytes(12), snr()[:-3]):
            self.code("BAD_FORMAT", audio.info, junk)


@unittest.skipUnless(FFMPEG, "hace falta ffmpeg en el PATH")
class RealSound(Base):
    def ffmpeg(self, *args):
        return subprocess.run([FFMPEG, "-v", "error", *args], check=True, stdout=subprocess.PIPE).stdout

    def sound(self, name, channels=2, rate=44100, expr="0.3*sin(2764*t)"):
        p = os.path.join(self.dir, name)
        self.ffmpeg("-y", "-f", "lavfi", "-i", f"aevalsrc='{'|'.join([expr] * channels)}':s={rate}:d=1",
                    "-c:a", "libmp3lame", p)
        return p

    def samples(self, path):
        a = array.array("h", self.ffmpeg("-i", path, "-f", "s16le", "-"))
        if sys.byteorder == "big":
            a.byteswap()
        return a

    def test_sound_survives(self):
        for channels, rate in ((2, 44100), (1, 32000), (2, 48000)):
            # with a second silent stretch: the silence must not be lost
            p = self.sound("ñ a.mp3", channels, rate, "if(between(t,0.3,0.6),0,0.3*sin(2764*t))")
            original = self.samples(p)
            d = audio.to_snr(p, single_block=False, total=audio.length([p]))
            self.assertEqual(audio.info(d)["samples"], rate)
            again = self.samples(self.write("b.mp3", audio.from_snr(d)))
            with wave.open(io.BytesIO(audio.from_snr(d, "wav", ffmpeg=FFMPEG))) as w:
                self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (channels, rate, rate))
                wav = array.array("h", w.readframes(rate))
                if sys.byteorder == "big":
                    wav.byteswap()
            for got in (again, wav):
                self.assertEqual(len(got), len(original))
                # the first 47 samples come from the uncompressed block, which is all zero
                skip = 47 * channels
                self.assertLessEqual(max(abs(x - y) for x, y in zip(got[skip:], original[skip:])), 2)

    def test_streams(self):
        d = audio.to_snr([self.sound("m.mp3", 1, 48000), self.sound("s.mp3", 2, 48000)])
        for stream, channels in ((None, 3), (1, 1), (2, 2)):
            with wave.open(io.BytesIO(audio.from_snr(d, "wav", stream, FFMPEG))) as w:
                self.assertEqual((w.getnchannels(), w.getframerate()), (channels, 48000))


if __name__ == "__main__":
    unittest.main()
