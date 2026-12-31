"""audio: import (MP3 -> SNR/SNS), export (SNR/SNS -> MP3/WAV), info."""

import os

from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..core.hashing import fnv64
from ..res import audio
from .common import (add_write, atomic_write, command, edit_package, finish, group, parse_int, put_change,
                     read_file, real_changes, resolve, target)

SNR, SNS = 0x01A527DB, 0x01EEF63A
CUT = "con varias entradas, las de distinta duración se recortan en silencio a la más corta"
PAIR = "effects genera dos recursos con la misma instancia, los datos SNS y su cabecera SNR"
GAP = ("no se conoce la duración exacta del MP3 (falta la etiqueta LAME o no coincide): puede oírse un corte de "
       "unos 30 ms al repetirse; codifícalo desde el original (WAV o FLAC) con LAME o ffmpeg")


def _source(args):
    """Audio bytes from a loose file or from a resource of a package."""
    if args.selector is None:
        data = read_file(args.source)
        if data[:4] != b"DBPF":
            return data, None
        raise S4Error("USAGE", "es un paquete: indica además el selector del recurso")
    with Package.open(args.source) as p:
        e = resolve(p, args.selector, ("audio",))
        return p.data(e), e.key


def _header_path(path):
    """Header file of an .sns; honors the TYPE_GROUP_INSTANCE names of resources/."""
    folder, name = os.path.split(path[:-4] + ".snr")
    if name.upper().startswith(f"{SNS:08X}_"):
        name = f"{SNR:08X}" + name[8:]
    return os.path.join(folder, name)


def info(args, ctx):
    data, key = _source(args)
    out = audio.info(data)
    return {"key": str(key), **out} if key else out


def export(args, ctx):
    if not args.out:
        raise S4Error("USAGE", "indica --out FICHERO.mp3|.wav")
    fmt = args.out.lower().rsplit(".", 1)[-1]
    if fmt not in ("mp3", "wav"):
        raise S4Error("BAD_VALUE", "--out debe terminar en .mp3 o .wav")
    path = target(args, ctx, args.source)
    data, key = _source(args)
    changes = [{"action": "export", "format": fmt, "key": str(key) if key else None}]
    out = audio.from_snr(data, fmt, stream=args.stream, ffmpeg=ctx.need("ffmpeg") if fmt == "wav" else None)
    return finish(args, ctx, path, changes, lambda x: atomic_write(x, out))


def import_(args, ctx):
    single = args.type == "vocals"
    if args.loop and single:
        raise S4Error("USAGE", "--loop solo se admite con --type effects")
    if len(args.inputs) > 1:
        ctx.warn(CUT)
    for f in args.inputs:
        if not os.path.isfile(f):
            raise S4Error("FILE_NOT_FOUND", f"no existe el fichero: {f}", path=f)
    raw = args.out and args.out.lower().endswith((".snr", ".sns"))
    if raw:
        if args.package or args.name or args.instance:
            raise S4Error("USAGE", "con --out .snr/.sns no se usan --package, --name ni --instance")
        want = ".snr" if single else ".sns"
        if not args.out.lower().endswith(want):
            raise S4Error("BAD_VALUE", f"con --type {args.type} el fichero debe terminar en {want}")
        path = target(args, ctx)
        if not single:
            head = _header_path(path)
            if os.path.exists(head) and (os.path.isdir(head) or not args.force):
                raise S4Error("EXISTS", f"ya existe: {head}", path=head)
            ctx.guard_write(head)
    else:
        if args.instance is not None:
            inst = parse_int(args.instance, 64, "instancia")
        elif args.name:
            inst = fnv64(args.name)
        else:
            raise S4Error("USAGE", "indica --name o --instance")
        key = Key(SNR if single else SNS, parse_int(args.group, 32, "grupo"), inst)
        head = Key(SNR, key.group, inst)
    total = audio.length(args.inputs) if args.loop else None
    data = audio.to_snr(args.inputs, single_block=single, total=total)
    if args.loop and audio.info(data)["samples"] != total:
        ctx.warn(GAP)
    parts = [data] if single else [data, audio.header(data, args.loop)]
    if raw:
        paths = [path] if single else [path, head]

        def write(_):
            for x, part in zip(paths, parts):
                atomic_write(x, part)
        return finish(args, ctx, path, [{"action": "encode", "path": os.path.abspath(x), "size": len(part)}
                                        for x, part in zip(paths, parts)], write)
    extra = {"key": str(key)} if single else {"key": str(key), "header_key": str(head)}
    return edit_package(args, ctx, args.package,
                        lambda p: (real_changes([put_change(p, k, part) for k, part in zip((key, head), parts)]), extra))


def register(sub):
    g = group(sub, "audio", f"sonidos SNR/SNS (exportar a WAV necesita ffmpeg; {CUT}; {PAIR})")
    p = command(g, "info", info, "cabecera del audio")
    p.add_argument("source", help="fichero .snr/.sns o paquete")
    p.add_argument("selector", nargs="?", help="recurso, si la fuente es un paquete")
    p = command(g, "export", export, "a MP3 o WAV: el formato lo decide la extensión de --out (.mp3, sin recodificar, o .wav, con ffmpeg)")
    p.add_argument("source", help="fichero .snr/.sns o paquete")
    p.add_argument("selector", nargs="?", help="recurso, si la fuente es un paquete")
    p.add_argument("--stream", type=int, help="stream a extraer, desde 1")
    add_write(p, in_place=False)
    p = command(g, "import", import_, f"MP3 -> SNR (vocals) o SNS + SNR (effects). Aviso: {CUT}; {PAIR}")
    p.add_argument("inputs", nargs="+", help="MP3, un stream por fichero y en orden")
    p.add_argument("--type", choices=["vocals", "effects"], required=True,
                   help="vocals: SNR en un bloque; effects: streaming, datos SNS y cabecera SNR")
    p.add_argument("--loop", action="store_true",
                   help="el sonido se repite entero desde el principio (solo effects)")
    p.add_argument("--name", help="instancia = fnv64(nombre)")
    p.add_argument("--instance", help="hex o d:decimal")
    p.add_argument("--group", default="0", help="los audios del juego usan 001407EC")
    p.add_argument("--package", help="paquete de entrada (sin él se crea)")
    add_write(p)
