"""Sims 4 audio (EALayer3 v1): conversion with MP3 in pure Python and to WAV with ffmpeg.

EALayer3 stores the granules of an MP3 in another wrapper, so converting between them
does not re-encode the sound: only the headers and the bit reservoir change.

- `to_snr(..., single_block=True)` gives an SNR to load into memory (type 01A527DB).
- `to_snr(..., single_block=False)` gives the streaming form: only the blocks, without
  header (type SNS 01EEF63A). The SNR header that goes with it is given by `header`.
- With several MP3s, each one is a stream; all are trimmed to the shortest.
- The game only uses codec 5 with MPEG-1 (32000, 44100 or 48000 Hz); it is all that is accepted.
- The block structure is in `.claude/skills/s4modder/formats.md`.
"""

import array
import io
import os
import struct
import subprocess
import sys
import wave

from ..core.errors import S4Error

TIMEOUT = 600
FRAME, PCM = 1152, 47  # samples of an MPEG-1 frame and of the initial PCM
DELAY = 576  # LAME delay; with that of the decoder (529) and PCM it adds up to one frame
CODECS = {5: "EALayer3 v1"}
SIDE = 59  # information bits of one granule and channel: the first 12, its length
SILENT = 0x690000 << 15 | 4  # that information in an empty granule
RESERVOIR = 511  # bytes a frame can take from the previous ones
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_KBPS = {True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
         False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}


# --- EALayer3 granules ---

def _pack(mode, index, scfsi, side, data, bits):
    """Granule without PCM. `mode` is version, frequency and channels as they are in the MP3."""
    ch = _channels(mode)
    value, size = mode << 1 | index, 9 + SIDE * ch + bits
    if index:
        value, size = value << 4 * ch | scfsi, size + 4 * ch
    value = (value << SIDE * ch | side) << bits | data
    return b"\0" + (value << -size % 8).to_bytes((size + 7) // 8, "big")


def _unpack(d, p, end):
    """Granule at `p`: (mode, index, scfsi, information, data, bits, PCM or None, end)."""
    if p + 3 > end or d[p] not in (0x00, 0xEE) or d[p + 1] >> 6 != 3:
        raise ValueError("gránulo desconocido")
    mode, index = d[p + 1], d[p + 2] >> 7
    ch = _channels(mode)
    head = 9 + 4 * ch * index + SIDE * ch
    side = int.from_bytes(d[p + 1:p + 1 + (head + 7) // 8], "big") >> -head % 8
    scfsi, side = side >> SIDE * ch & (1 << 4 * ch * index) - 1, side & (1 << SIDE * ch) - 1
    bits = _length_bits(side, ch)
    stop = p + 1 + (head + bits + 7) // 8
    if stop > end:
        raise ValueError("gránulo truncado")
    data = int.from_bytes(d[p + 1:stop], "big") >> -(head + bits) % 8 & (1 << bits) - 1
    pcm = None
    if d[p] == 0xEE:
        if stop + 8 > end:
            raise ValueError("PCM truncado")
        size = struct.unpack_from(">I", d, stop)[0] * ch * 2
        pcm, stop = d[stop + 8:stop + 8 + size], stop + 8 + size
        if stop > end:
            raise ValueError("PCM truncado")
    return mode, index, scfsi, side, data, bits, pcm, stop


def _channels(mode):
    return 1 if mode >> 2 & 3 == 3 else 2


def _length_bits(side, ch):
    return sum(side >> SIDE * c + SIDE - 12 & 0xFFF for c in range(ch))


def _silence(mode, index):
    """Empty granule with the mode of another."""
    ch = _channels(mode)
    return _pack(mode, index, (1 << 4 * ch) - 1, SILENT << SIDE | SILENT if ch == 2 else SILENT, 0, 0)


# --- MP3 reading ---

def _frame(d, i):
    """(frequency, channels, length) if an MPEG layer III frame starts at `i`."""
    if i + 4 > len(d) or d[i] != 0xFF or d[i + 1] & 0xE0 != 0xE0:
        return None
    ver, layer = d[i + 1] >> 3 & 3, d[i + 1] >> 1 & 3
    br, sr = d[i + 2] >> 4, d[i + 2] >> 2 & 3
    if ver == 1 or layer != 1 or br in (0, 15) or sr == 3:
        return None
    rate = _RATES[ver][sr]
    size = (144 if ver == 3 else 72) * _KBPS[ver == 3][br] * 1000 // rate + (d[i + 2] >> 1 & 1)
    return rate, 1 if d[i + 3] >> 6 == 3 else 2, size


def _length(d, i, channels):
    """Real samples according to the LAME tag of the frame at `i`, or None if unusable."""
    p = i + (21 if channels == 1 else 36)
    if d[p:p + 4] not in (b"Xing", b"Info") or len(d) < p + 144 or not d[p + 7] & 1:
        return None
    flags, frames = struct.unpack_from(">II", d, p + 4)
    p += 12 + 4 * (flags >> 1 & 1) + 100 * (flags >> 2 & 1) + 4 * (flags >> 3 & 1) + 21
    delay, pad = d[p] << 4 | d[p + 1] >> 4, (d[p + 1] & 15) << 8 | d[p + 2]
    # with another delay the sound would not start at sample 0 of the SNS
    return frames * FRAME - delay - pad if delay == DELAY else None


def _tagged(d, i, channels):
    """Whether the frame at `i` is the encoder data one (Xing, Info or VBRI), which is not sound."""
    p = i + (21 if channels == 1 else 36)
    return d[p:p + 4] in (b"Xing", b"Info") or d[i + 36:i + 40] == b"VBRI"


def _mp3(path):
    """MP3 read: (content, frequency, channels, real samples or None, start of the sound)."""
    if not os.path.isfile(path):
        raise S4Error("FILE_NOT_FOUND", f"no existe el fichero: {path}", path=path)
    try:
        with open(path, "rb") as f:
            d = f.read()
    except OSError as e:
        raise S4Error("IO", f"no se puede leer {path}: {e}", path=path) from None
    start = 0
    if len(d) >= 10 and d[:3] == b"ID3":
        start = 10 + (d[6] << 21 | d[7] << 14 | d[8] << 7 | d[9]) + (10 if d[5] & 0x10 else 0)
    for i in range(start, min(len(d) - 3, start + 65536)):
        h = _frame(d, i)
        # a second frame right after is required so as not to accept stray bytes
        if h and (i + h[2] + 4 > len(d) or _frame(d, i + h[2])):
            return d, h[0], h[1], _length(d, i, h[1]), i + h[2] if _tagged(d, i, h[1]) else i
    raise S4Error("BAD_FORMAT", f"no parece un MP3: {path}", path=path)


def _granules(d, pos, rate, channels):
    """Frames of an MP3 as granule pairs: [(mode, granule 0, granule 1)].

    If a frame lacks the data it takes from the previous ones (a cut MP3), it
    stays silent, as when playing it. Foreign bytes between frames are skipped.
    """
    out, reserve, synced = [], b"", True
    side_size, side_bits = (17, SIDE) if channels == 1 else (32, SIDE * 2)
    while pos + 4 <= len(d):
        h = _frame(d, pos)
        after = pos + h[2] if h else 0
        if not h or h[:2] != (rate, channels) or not (synced or _frame(d, after)):
            pos, synced = d.find(b"\xff", pos + 1), False
            if pos < 0:
                break
            continue
        if after > len(d):
            break
        synced = True
        p = pos + (4 if d[pos + 1] & 1 else 6)  # a CRC may follow the header
        info = int.from_bytes(d[p:p + side_size], "big")
        begin = info >> side_size * 8 - 9
        main = d[p + side_size:after]
        mode = 0xC0 | (d[pos + 2] >> 2 & 3) << 4 | d[pos + 3] >> 4
        first, second = info >> side_bits & (1 << side_bits) - 1, info & (1 << side_bits) - 1
        a, b = _length_bits(first, channels), _length_bits(second, channels)
        data = reserve[len(reserve) - begin:] + main if begin else main
        if begin > len(reserve) or a + b > len(data) * 8:
            out.append((mode, _silence(mode, 0), _silence(mode, 1)))
        else:
            value = int.from_bytes(data[:(a + b + 7) // 8], "big") >> -(a + b) % 8
            scfsi = info >> side_bits * 2 & (1 << 4 * channels) - 1
            out.append((mode, _pack(mode, 0, 0, first, value >> b, a),
                        _pack(mode, 1, scfsi, second, value & (1 << b) - 1, b)))
        reserve, pos = (reserve + main)[-RESERVOIR:], after
    return out


# --- SNR and SNS writing ---

def _block(flag, samples, body):
    size = len(body) + 8
    if size > 0xFFFFFF:
        raise S4Error("BAD_VALUE", "audio demasiado largo para un solo bloque: usa la forma en streaming", size=size)
    return struct.pack(">II", flag << 24 | size, samples) + body


def _body(frame):
    """Granules of a frame: first the 0 of each stream."""
    return b"".join([s[1] for s in frame] + [s[2] for s in frame])


def _quiet(frame):
    return b"".join(_silence(s[0], i) for i in (0, 1) for s in frame)


def _single(frames, rate, channels):
    """SNR in memory, with a frame of silence at the end."""
    samples = FRAME * len(frames)
    if samples > 0x1FFFFFFF:
        raise S4Error("BAD_VALUE", "audio demasiado largo", samples=samples)
    return (struct.pack(">II", 5 << 24 | (channels - 1) << 18 | rate, samples)
            + _block(0, samples, b"".join(map(_body, frames)) + _quiet(frames[-1])))


def _streamed(frames, total=None):
    """SNS with the structure of the game's audio.

    `total` trims the final padding of the MP3, if it fits in the last block.

    The first block only delivers 47 samples (the rest of the frame is MP3 delay),
    in PCM after the second granule of each stream. The last one gathers the two final frames
    and empty frames until there is one to spare, padded to a multiple of 64 bytes.
    """
    first = [s[1] for s in frames[0]]
    for mode, _, granule in frames[0]:
        first.append(b"\xee" + granule[1:] + struct.pack(">II", PCM, 0) + bytes(PCM * 2 * _channels(mode)))
    cut = max(1, len(frames) - 2)
    out = [_block(0, PCM, b"".join(first))]
    out += [_block(0, FRAME, _body(f)) for f in frames[1:cut]]
    tail = frames[cut:]
    samples = FRAME * (len(tail) + 1) - PCM
    extra = FRAME * len(frames) - total if total else 0
    if 0 < extra < samples:
        samples -= extra
    body = b"".join(map(_body, tail)) + _quiet(frames[0]) * (samples // FRAME + 2 - len(tail))
    body += bytes(-(sum(map(len, out)) + 8 + len(body)) % 64)
    return b"".join(out) + _block(0x80, samples, body)


def header(sns, loop=False):
    """SNR header that goes with a streaming SNS from `to_snr`.

    Checked against the 1058 pairs of the game: codec, channels, frequency and the total
    samples of the blocks, with type 2 (streaming) or 3 (looped) in the three high
    bits. When looped, the sample and the SNS byte where it repeats follow: here, the beginning.
    """
    blocks = _blocks(sns, 0)
    if not blocks:
        raise S4Error("BAD_FORMAT", "audio: bloques SNS dañados o truncados", size=len(sns))
    if blocks[1] > 0x1FFFFFFF:
        raise S4Error("BAD_VALUE", "audio demasiado largo", samples=blocks[1])
    end, p, channels = struct.unpack_from(">I", sns)[0] & 0xFFFFFF, 8, 0
    try:
        rate = _RATES[3][sns[p + 1] >> 4 & 3]
        while p < end:
            mode, index, *_, p = _unpack(sns, p, end)
            channels += 0 if index else _channels(mode)
    except (ValueError, IndexError) as e:
        raise S4Error("BAD_FORMAT", f"audio: primer bloque SNS no reconocido: {e}") from None
    return struct.pack(">II", 5 << 24 | (channels - 1) << 18 | rate, (3 if loop else 2) << 29 | blocks[1]) + bytes(8 * loop)


def length(paths):
    """Real samples of the shortest MP3, without padding; None if any does not state it."""
    found = [_mp3(p)[3] for p in paths]
    return None if None in found else min(found)


def to_snr(inputs, single_block=True, total=None):
    """Converts one or several MP3s (interleaved as streams) and returns the bytes.

    `total` (see `length`) trims the final silence of an SNS that is going to repeat.
    """
    if isinstance(inputs, (str, os.PathLike)):
        inputs = [inputs]
    paths = [os.fspath(p) for p in inputs]
    if not paths:
        raise S4Error("BAD_VALUE", "hace falta al menos un MP3")
    files = [_mp3(p) for p in paths]
    rates = sorted({f[1] for f in files})
    if len(rates) > 1:
        raise S4Error("BAD_VALUE", "todos los MP3 deben tener la misma frecuencia de muestreo", rates=rates)
    if rates[0] < 32000:
        raise S4Error("BAD_VALUE", "frecuencia no admitida: usa 32000, 44100 o 48000 Hz", rate=rates[0])
    channels = sum(f[2] for f in files)
    if channels > 64:
        raise S4Error("BAD_VALUE", "demasiados canales (máximo 64)", channels=channels)
    streams = []
    for path, (d, rate, ch, _, start) in zip(paths, files):
        streams.append(_granules(d, start, rate, ch))
        if not streams[-1]:
            raise S4Error("BAD_FORMAT", f"el MP3 no tiene sonido: {path}", path=path)
    frames = list(zip(*streams))
    return _single(frames, rates[0], channels) if single_block else _streamed(frames, total)


# --- SNR and SNS reading ---

def _segments(data):
    """Sections of the audio: [(samples, delay, [(frames, initial PCM) per stream])].

    Each frame is a pair of granules from `_unpack`. A looped audio with an intro has
    two sections. The one that starts with PCM delivers only those samples of its first frame; the
    rest are delay. Frames left over after the declared total are discarded.
    """
    data = bytes(data)
    head = info(data)
    pos = 0
    if head["form"] == "snr":
        kind = int(head.get("flags_raw", "0"), 0)
        if head["codec_name"] is None:
            raise S4Error("UNSUPPORTED", "audio: solo se admite EALayer3 v1", codec=head["codec"])
        if kind & 2:
            raise S4Error("BAD_VALUE", "es solo la cabecera de un audio en streaming: usa el SNS (01EEF63A) "
                                       "de la misma instancia")
        pos = 12 if kind else 8
    if not _blocks(data, pos):
        raise ValueError("bloques dañados o truncados")
    segments = []
    while pos < len(data):
        word, samples = struct.unpack_from(">II", data, pos)
        end, p, granules = pos + (word & 0xFFFFFF), pos + 8, []
        while p < end and any(data[p:min(p + 2, end)]):  # the rest is padding
            granules.append(_unpack(data, p, end))
            p = granules[-1][-1]
        if p < end and any(data[p:end]):
            raise ValueError("relleno con contenido")
        n = next((i for i, g in enumerate(granules) if g[1]), 0)
        if granules and (not n or len(granules) % (2 * n)
                         or any(g[1] != i // n % 2 for i, g in enumerate(granules))):
            raise ValueError("número de gránulos inesperado")
        frames = [granules[i:i + 2 * n] for i in range(0, len(granules), 2 * n or 1)]
        if frames and (not segments or frames[0][n][6] is not None):
            segments.append([0, frames[0][n][6], [[] for _ in range(n)]])
        if segments:
            segments[-1][0] += samples
        for f in frames:
            if n != len(segments[-1][2]):
                raise ValueError("cambia el número de streams")
            for s, a, b in zip(segments[-1][2], f, f[n:]):
                s.append((a, b))
                if a[0] >> 4 != s[0][0][0] >> 4 or {_channels(a[0]), _channels(b[0])} != {_channels(s[0][0][0])}:
                    raise ValueError("cambia el formato del sonido")
        pos = end
    out = []
    for samples, pcm, streams in segments:
        delay = FRAME - len(pcm) // (2 * _channels(streams[0][0][1][0])) if pcm is not None else 0
        need = (delay + samples + FRAME - 1) // FRAME
        if need > len(streams[0]):
            raise ValueError("faltan tramas")
        out.append((samples, delay, [(s[:need], s[0][1][6]) for s in streams]))
    if not any(s[0] for s in out):
        raise ValueError("no tiene sonido")
    return out


def _to_mp3(frames, delay=None, samples=0):
    """Variable-rate MP3 with those frames; `delay` and `samples` go in the tag."""
    mode = frames[0][0][0]
    ch, sr = _channels(mode), mode >> 4 & 3
    rate, side_size = _RATES[3][sr], 17 if ch == 1 else 32
    room = [144 * k * 1000 // rate - 4 - side_size for k in _KBPS[True]]
    sizes = [(a[5] + b[5] + 7) // 8 for a, b in frames]
    # minimum reservoir each frame must start with so the following ones fit
    need = [0] * (len(frames) + 1)
    for i in reversed(range(len(frames))):
        need[i] = max(0, need[i + 1] + sizes[i] - room[-1])
    if max(need) > RESERVOIR or need[0]:
        raise S4Error("UNSUPPORTED", "audio: hay tramas que no caben en un MP3; exporta a WAV")

    def head(br, m):
        return bytes((0xFF, 0xFB, br << 4 | sr << 2, (m & 15) << 4 | 4))

    out, main, reserve, starts = [], bytearray(), 0, [0]
    for i, ((a, b), size) in enumerate(zip(frames, sizes)):
        br = next(k for k in range(1, 15) if reserve + room[k] - size >= need[i + 1])
        info = (reserve << (11 if ch == 2 else 9) | b[2]) << SIDE * ch * 2 | a[3] << SIDE * ch | b[3]
        bits = a[5] + b[5]
        main += ((a[4] << b[5] | b[4]) << -bits % 8).to_bytes(size, "big")
        out.append((head(br, a[0]) + info.to_bytes(side_size, "big"), room[br]))
        starts.append(starts[-1] + room[br] + 4 + side_size)
        reserve += room[br] - size
        if reserve > RESERVOIR:
            main += bytes(reserve - RESERVOIR)
            reserve = RESERVOIR
    main += bytes(reserve)

    tag_size = 4 + side_size + room[9]
    total = tag_size + starts[-1]
    toc = bytes(min(255, 256 * (tag_size + starts[len(frames) * i // 100]) // total) for i in range(100))
    tag = head(9, mode) + bytes(side_size) + struct.pack(">4sIII", b"Xing", 7, len(frames), total) + toc
    if delay is not None:
        pad = FRAME * len(frames) - delay - samples
        tag += b"Lavc".ljust(21, b"\0") + (delay << 12 | pad).to_bytes(3, "big")
    parts, p = [tag.ljust(tag_size, b"\0")], 0
    for info, n in out:
        parts += [info, main[p:p + n]]
        p += n
    return b"".join(parts)


def _decode(ffmpeg, mp3, timeout):
    """Interleaved 16-bit samples of an MP3."""
    try:
        p = subprocess.run([os.fspath(ffmpeg), "-v", "error", "-f", "mp3", "-i", "pipe:0", "-f", "s16le", "pipe:1"],
                           input=mp3, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise S4Error("TOOL_FAILED", "ffmpeg superó el tiempo máximo", timeout=timeout) from None
    except OSError as e:
        raise S4Error("TOOL_MISSING", f"no se puede ejecutar ffmpeg: {e}", path=os.fspath(ffmpeg)) from None
    if p.returncode or not p.stdout:
        raise S4Error("TOOL_FAILED", "ffmpeg no pudo decodificar el audio", exit_code=p.returncode,
                      stderr=p.stderr.decode("utf-8", "replace").strip()[-800:])
    return p.stdout


def _to_wav(ffmpeg, segments, timeout):
    """WAV with all the streams; the duration is exactly what the audio declares."""
    modes = [frames[0][0][0] for frames, _ in segments[0][2]]
    counts = [_channels(m) for m in modes]
    channels, total = sum(counts), sum(s[0] for s in segments)
    out = array.array("h", bytes(total * channels * 2))
    base = 0
    for samples, delay, streams in segments:
        at = 0
        for (frames, pcm), ch in zip(streams, counts):
            raw = array.array("h", _decode(ffmpeg, _to_mp3(frames), timeout))
            if sys.byteorder == "big":
                raw.byteswap()
            if len(raw) < (delay + samples) * ch:
                raise S4Error("TOOL_FAILED", "ffmpeg devolvió menos sonido del esperado",
                              samples=len(raw) // ch, expected=delay + samples)
            raw = raw[delay * ch:(delay + samples) * ch]
            if pcm:  # the first exact samples: big endian and one channel after another
                exact = array.array("h", pcm)
                if sys.byteorder == "little":
                    exact.byteswap()
                size = len(exact) // ch
                n = min(size, samples)
                for c in range(ch):
                    raw[c:n * ch:ch] = exact[c * size:c * size + n]
            for c in range(ch):
                out[base * channels + at + c:(base + samples) * channels:channels] = raw[c::ch]
            at += ch
        base += samples
    if sys.byteorder == "big":
        out.byteswap()
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(_RATES[3][modes[0] >> 4 & 3])
        w.writeframes(out.tobytes())
    return f.getvalue()


def from_snr(data, fmt="mp3", stream=None, ffmpeg=None, timeout=TIMEOUT):
    """Converts an SNR/SNS to "mp3" or "wav" (the latter, with ffmpeg).

    `stream` (from 1) picks one. Without it, "wav" gathers all in a multichannel WAV and
    "mp3" only works if there is a single stream.
    """
    if fmt not in ("mp3", "wav"):
        raise S4Error("BAD_VALUE", f"formato de salida desconocido: {fmt}", valid=["mp3", "wav"])
    if stream is not None and (not isinstance(stream, int) or stream < 1):
        raise S4Error("BAD_VALUE", "el stream es un entero desde 1", stream=stream)
    try:
        segments = _segments(data)
    except ValueError as e:
        raise S4Error("BAD_FORMAT", f"audio: {e}") from None
    count = len(segments[0][2])
    if any(len(s[2]) != count for s in segments):
        raise S4Error("BAD_FORMAT", "audio: cambia el número de streams")
    if stream is not None:
        if stream > count:
            raise S4Error("BAD_VALUE", "ese stream no existe", stream=stream, streams=count)
        segments = [(n, delay, [s[stream - 1]]) for n, delay, s in segments]
    if fmt == "wav":
        if not ffmpeg:
            raise S4Error("TOOL_MISSING", "no se encuentra ffmpeg")
        return _to_wav(ffmpeg, segments, timeout)
    if count > 1 and stream is None:
        raise S4Error("BAD_VALUE", "hay varios streams: elige uno o usa wav", streams=count)
    samples, delay, [(frames, _)] = segments[0]
    if len(segments) == 1 and delay == FRAME - PCM:
        return _to_mp3(frames, DELAY, samples)
    return _to_mp3([f for s in segments for f in s[2][0][0]])


def _blocks(data, pos):
    """(number of blocks, samples) if the chain of blocks occupies exactly the rest."""
    n = samples = 0
    while pos < len(data):
        if pos + 8 > len(data) or data[pos] not in (0x00, 0x80):
            return None
        word, count = struct.unpack_from(">II", data, pos)
        size = word & 0xFFFFFF
        if size < 8 or pos + size > len(data):
            return None
        pos, n, samples = pos + size, n + 1, samples + count
    return (n, samples) if n else None


def info(data):
    """Data of the SNR header or of the SNS block chain."""
    data = bytes(data)
    if len(data) < 8:
        raise S4Error("BAD_FORMAT", "audio: datos truncados", size=len(data))
    if data[0] in (0x00, 0x80):
        b = _blocks(data, 0)
        if not b:
            raise S4Error("BAD_FORMAT", "audio: bloques SNS dañados o truncados", header_hex=data[:8].hex())
        return {"form": "sns", "size": len(data), "blocks": b[0], "samples": b[1], "header_hex": data[:8].hex()}
    w1, w2 = struct.unpack_from(">II", data)
    version, codec = w1 >> 28, w1 >> 24 & 0xF
    if version > 1 or not 2 <= codec <= 14:
        raise S4Error("BAD_FORMAT", "audio: no es una cabecera SNR conocida", header_hex=data[:8].hex())
    rate, samples, flags = w1 & 0x3FFFF, w2 & 0x1FFFFFFF, w2 >> 29
    out = {"form": "snr", "size": len(data), "version": version, "codec": codec,
           "codec_name": CODECS.get(codec) if version == 0 else None,
           "channels": (w1 >> 18 & 0x3F) + 1, "sample_rate": rate, "samples": samples}
    if rate >= 32000:
        out["duration"] = round(samples / rate, 3)
    out["header_hex"] = data[:8].hex()
    if flags:
        # bit 1: streaming (the data goes in the SNS); bit 0: loop. When looped, the sample
        # where it repeats follows and, if streaming, the SNS byte
        out["flags_raw"] = f"0x{flags:X}"
        out["extra_hex"] = data[8:16 if flags & 2 else 12].hex()
        if flags & 1 and len(data) >= 12:
            out["loop_start"] = struct.unpack_from(">I", data, 8)[0]
    else:
        b = _blocks(data, 8)
        if not b:
            raise S4Error("BAD_FORMAT", "audio: bloques SNR dañados o truncados", size=len(data))
        out["blocks"] = b[0]
    return out
