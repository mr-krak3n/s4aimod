"""SQLite index of the resources of package folders (game and mods).

The keys come from the entry table; only what provides names or texts is
decompressed. Tuning inside combined tuning is indexed instance by
instance, with the position of its node to extract it without walking the whole thing.
"""

import functools
import json
import os
import sqlite3
import time
import xml.etree.ElementTree as ET

from ..core import dbpf, types
from ..core.binary import Reader
from ..core.compat import indent
from ..core.errors import S4Error
from ..core.hashing import fnv32
from ..res import combined, namemap, objects, stbl, tuning

COMBINED_TUNING = 0x62E94D38
SCHEMA_VERSION = 2
ASSUMPTION = ("el grupo de la clave es el del recurso combined tuning de origen; "
              "no se ha podido comprobar contra el juego")

# Instances (u64) are stored as SQLite integers (signed 64 bits).
# `comb` is the instance of the combined tuning that contains the row (NULL if it is a real resource).
_SCHEMA = """
CREATE TABLE packages(id INTEGER PRIMARY KEY, source TEXT, path TEXT, size INTEGER, mtime INTEGER,
                      warnings TEXT, UNIQUE(source, path));
CREATE TABLE resources(id INTEGER PRIMARY KEY, pkg INTEGER, type INTEGER, grp INTEGER, inst INTEGER,
                       size INTEGER, name TEXT, lname TEXT, iname TEXT, cls TEXT, module TEXT,
                       comb INTEGER, node INTEGER);
CREATE TABLE strings(pkg INTEGER, res INTEGER, key INTEGER, text TEXT, low TEXT);
CREATE INDEX resources_key ON resources(type, inst, grp, pkg, comb);
CREATE INDEX resources_inst ON resources(inst);
CREATE INDEX resources_pkg ON resources(pkg);
CREATE INDEX strings_pkg ON strings(pkg);
CREATE INDEX strings_res ON strings(res);
"""
# Separate: indexes created before it existed receive it when opened.
_NAMES = ("CREATE INDEX IF NOT EXISTS resources_name ON resources(lname, type, inst) "
          "WHERE lname IS NOT NULL")


def _signed(v):
    return v - (1 << 64) if v >> 63 else v


def _unsigned(v):
    return v & 0xFFFFFFFFFFFFFFFF


def _int(v, what, bits=64):
    if isinstance(v, str) and v.strip().isdecimal():
        v = int(v)
    if not isinstance(v, int) or not 0 <= v < 1 << bits:
        raise S4Error("BAD_VALUE", f"{what} no válido: {v!r}")
    return v


def _page(limit, offset):
    return _int(limit, "limit", 62), _int(offset, "offset", 62)


def _guard(fn):
    """Converts SQLite errors into S4Error."""
    @functools.wraps(fn)
    def run(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        except sqlite3.OperationalError as e:
            raise S4Error("IO", f"error del índice: {e}", path=self.path) from None
        except sqlite3.DatabaseError as e:
            raise S4Error("BAD_FORMAT", f"índice dañado: {e}", path=self.path,
                          hint="borra el fichero y reconstrúyelo") from None
    return run


def _item(type_, grp, inst):
    k = dbpf.Key(type_, grp, _unsigned(inst))
    return {"key": str(k), **types.fields(k.type), "group": k.group, "instance": f"{k.instance:016X}"}


def _tuning_type(item, iname):
    """Tuning type the registry does not know: the `i` of its XML will do."""
    if item["type"] is None:
        item.update(type=iname, kind="tuning")


def _casp_name(data):
    """Only the name: also works for versions that Casp cannot read whole."""
    r = Reader(data, 12, what="CASP")
    n = shift = 0
    while True:
        b = r.u8()
        n |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80 or shift > 28:
            break
    return r.take(n).decode("utf-16-be", "replace")


def _root_attrs(data):
    """Attributes of the XML root without building the tree."""
    p = ET.XMLPullParser(("start",))
    for i in range(0, len(data), 4096):
        p.feed(data[i:i + 4096])
        for _, e in p.read_events():
            return e.attrib
    raise S4Error("BAD_FORMAT", "XML sin elemento raíz")


def _clean(s):
    """SQLite does not accept the surrogates left by surrogateescape."""
    if s is None:
        return None
    return s.encode("utf-8", "replace").decode("utf-8")


class Index:
    def __init__(self, db_path):
        self.path = str(db_path)
        self.db = None
        self._combined = {}
        self._packages = {}                         # path → (package, {key: entry}), those opened by `read_all`
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        except OSError as e:
            raise S4Error("IO", f"no se puede crear la carpeta del índice: {e}", path=self.path) from None
        try:
            self._open()
        except BaseException:
            self.close()
            raise

    @_guard
    def _open(self):
        self.db = db = sqlite3.connect(self.path, isolation_level=None)
        # Up to 256 MB of pages instead of 2 MB: rows land all over the indexes, and with a small cache
        # each one goes to disk again and again, which on a hard drive takes hours.
        db.execute("PRAGMA cache_size=-262144")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if version == SCHEMA_VERSION:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='resources_name'").fetchone():
                db.execute(_NAMES)
            return
        if version == 1 and {"packages", "resources", "strings"} <= have:
            # Same tables; version 2 reads combined tunings that 1 considered unreadable:
            # those packages are reindexed on the next `build`.
            db.executescript(f"""BEGIN;UPDATE packages SET mtime=-1 WHERE warnings LIKE '%"{COMBINED_TUNING:08X}"%';
                {_NAMES};PRAGMA user_version={SCHEMA_VERSION};COMMIT;""")
            return
        if have and not (version and {"packages", "resources", "strings"} <= have):
            raise S4Error("BAD_FORMAT", "el fichero es una base de datos que no es un índice", path=self.path)
        drop = "".join(f"DROP TABLE {t};" for t in ("packages", "resources", "strings") if t in have)
        db.executescript(f"BEGIN;{drop}{_SCHEMA}{_NAMES};PRAGMA user_version={SCHEMA_VERSION};COMMIT;")

    def close(self):
        while self._packages:
            self._packages.popitem()[1][0].close()
        if self.db is not None:
            self.db.close()
            self.db = None

    def __enter__(self): return self
    def __exit__(self, *a): self.close()

    # ---- building ----------------------------------------------------------
    @_guard
    def build(self, folders, force=False, progress=None):
        """`progress(total=bytes)` gives a tqdm-like bar; it only counts the packages to be reindexed."""
        start = time.perf_counter()
        for label, folder in folders.items():
            if not os.path.isdir(folder):
                raise S4Error("FILE_NOT_FOUND", f"no existe la carpeta '{label}': {folder}", path=str(folder))
        db = self.db
        known = {(s, p): (i, size, mt, w) for i, s, p, size, mt, w in db.execute("SELECT * FROM packages")}
        res = {"scanned": 0, "updated": 0, "unchanged": 0, "removed": 0}
        warnings, seen, blind, found_in = [], set(), [], []
        for label, folder in folders.items():
            def failed(e, label=label):
                blind.append((label, str(e.filename)))
                warnings.append({"source": label, "package": str(e.filename), "message": f"carpeta ilegible: {e}"})
            for base, dirs, files in os.walk(os.path.abspath(folder), onerror=failed):
                dirs.sort(key=str.lower)
                for name in sorted(files, key=str.lower):
                    if not name.lower().endswith(".package"):
                        continue
                    path = os.path.join(base, name)
                    try:
                        st = os.stat(path)
                    except OSError as e:
                        warnings.append({"source": label, "package": path, "message": f"ilegible: {e}"})
                        continue
                    res["scanned"] += 1
                    seen.add((label, path))
                    old = known.get((label, path))
                    changed = not old or force or old[1:3] != (st.st_size, st.st_mtime_ns)
                    res["updated" if changed else "unchanged"] += 1
                    found_in.append((label, path, st, old, changed))
        bar = progress and progress(total=sum(f[2].st_size for f in found_in if f[4]))
        try:
            for label, path, st, old, changed in found_in:
                if not changed:
                    found = json.loads(old[3])
                else:
                    if bar:
                        bar.set_postfix_str(os.path.basename(path))
                    found = self._index(label, path, st, old and old[0])
                    if bar:
                        bar.update(st.st_size)
                warnings += [{"source": label, "package": path, **w} for w in found]
        finally:
            if bar:
                bar.close()
        for (label, path), row in known.items():
            if (label, path) in seen:
                continue
            if label in folders:
                gone = not any(s == label and path.startswith(os.path.join(d, "")) for s, d in blind)
            else:
                gone = not os.path.isfile(path)
            if gone:
                with _Transaction(db):
                    self._drop(row[0])
                res["removed"] += 1
        res["resources"], res["combined_tunings"] = (
            db.execute(f"SELECT COUNT(*) FROM resources WHERE comb IS {x}").fetchone()[0]
            for x in ("NULL", "NOT NULL"))
        res["seconds"] = round(time.perf_counter() - start, 3)
        res["warnings"] = warnings
        return res

    def _drop(self, pkg):
        for sql in ("DELETE FROM strings WHERE pkg=?", "DELETE FROM resources WHERE pkg=?",
                    "DELETE FROM packages WHERE id=?"):
            self.db.execute(sql, (pkg,))

    def _index(self, label, path, st, old):
        """Reindexes a package in a single transaction and returns its warnings."""
        warnings, mtime = [], st.st_mtime_ns
        with _Transaction(self.db):
            if old:
                self._drop(old)
            pkg = self.db.execute("INSERT INTO packages(source, path, size) VALUES(?,?,?)",
                                  (label, path, st.st_size)).lastrowid
            try:
                with dbpf.Package.open(path) as p:
                    self._resources(pkg, p, warnings)
            except (S4Error, OSError) as e:
                warnings.append({"message": f"paquete ilegible: {getattr(e, 'message', e)}"})
                if isinstance(e, OSError):
                    mtime = -1      # transient failure (locked file): retried
            self.db.execute("UPDATE packages SET mtime=?, warnings=? WHERE id=?",
                            (mtime, json.dumps(warnings), pkg))
        return warnings

    def _resources(self, pkg, p, warnings):
        entries = [e for e in p.entries if not e.deleted]
        if not entries:
            warnings.append({"message": "paquete sin recursos"})
            return
        failed = {}

        def read(e, decode):
            try:
                return decode(p.data(e))
            except OSError:
                raise
            except Exception as ex:      # a damaged resource does not prevent indexing the rest
                f = failed.setdefault(e.key.type, [0, f"{e.key}: {getattr(ex, 'message', ex)}"])
                f[0] += 1

        names = {}
        for e in entries:
            if e.key.type == types.NAMEMAP:
                names.update((int(i, 16), n) for i, n in (read(e, namemap.decode) or {}).items())
        nid = self.db.execute("SELECT IFNULL(MAX(id), 0) FROM resources").fetchone()[0]
        rows, texts = [], []

        def add(type_, grp, inst, size, name=None, iname=None, cls=None, module=None, comb=None, node=None):
            nonlocal nid
            nid += 1
            name = _clean(name or names.get(inst))
            rows.append((nid, pkg, type_, grp, _signed(inst), size, name, name and name.casefold(),
                         _clean(iname), _clean(cls), _clean(module),
                         None if comb is None else _signed(comb), node))
            if len(rows) >= 20000:
                flush()

        def flush():
            self.db.executemany("INSERT INTO resources VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            self.db.executemany("INSERT INTO strings VALUES(?,?,?,?,?)", texts)
            rows.clear()
            texts.clear()

        for e in entries:
            t, g, i = e.key
            extra = {}
            if t in types.TUNING:
                a = read(e, _root_attrs)
                extra = {"iname": types.TUNING[t]} if a is None else {
                    "name": a.get("n"), "iname": a.get("i") or types.TUNING[t],
                    "cls": a.get("c"), "module": a.get("m")}
            elif t == types.CASP:
                extra = {"name": read(e, _casp_name)}
            elif t == types.OBJD:
                extra = {"name": read(e, lambda d: objects.Objd(d).as_dict().get("Name"))}
            elif t == types.STBL:
                for key, _, text in read(e, stbl.decode) or []:
                    text = _clean(text)
                    low = text.casefold()
                    texts.append((pkg, nid + 1, key, text, None if low == text else low))
            add(t, g, i, e.memsize, **extra)
            if t == COMBINED_TUNING:
                for inst, type_, a, node in read(e, _scan_combined) or []:
                    add(type_, g, inst, None, a.get("n"), a.get("i") or "tuning",
                        a.get("c"), a.get("m"), comb=i, node=node)
        flush()
        warnings += [{"message": msg, "type": f"{t:08X}", "count": n} for t, (n, msg) in failed.items()]

    # ---- queries -----------------------------------------------------------
    @_guard
    def search(self, name=None, type=None, instance=None, text=None, source=None, limit=100, offset=0,
               unique=False):
        """With `unique`, each resource appears once per source, with `copies` (in how many places it is)."""
        limit, offset = _page(limit, offset)
        tables = "resources r JOIN packages p ON p.id = r.pkg"
        cols = "r.type, r.grp, r.inst, r.name, r.iname, r.cls, r.module, r.comb, r.size, p.source, p.path"
        where, args = [], []
        if text is not None:
            tables += " JOIN strings s ON s.res = r.id"
            cols += ", s.key, s.text"
            where.append("instr(IFNULL(s.low, s.text), ?) > 0")
            args.append(_clean(text).casefold())
        if name is not None:
            where.append("r.id IN (SELECT id FROM resources INDEXED BY resources_name "
                         "WHERE lname IS NOT NULL AND instr(lname, ?) > 0)")
            args.append(_clean(name).casefold())
        if type is not None:
            where.append("r.type = ?")
            args.append(_int(type, "tipo", 32))
        if instance is not None:
            where.append("r.inst = ?")
            args.append(_signed(_int(instance, "instancia")))
        if source is not None:
            where.append("p.source = ?")
            args.append(source)
        sql = tables + (" WHERE " + " AND ".join(where) if where else "")
        if unique:
            # the group of a combined tuning does not tell resources apart: it is that of the source package
            sql += " GROUP BY r.type, r.inst, CASE WHEN r.iname IS NULL THEN r.grp END, p.source"
            sql += ", s.key, s.text" if text is not None else ""
            cols = cols.replace("r.name", "MAX(r.name)").replace("r.comb", "MIN(r.comb)")
            total = self.db.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {sql})", args).fetchone()[0]
        else:
            total = self.db.execute(f"SELECT COUNT(*) FROM {sql}", args).fetchone()[0]
        cols += ", COUNT(*)" if unique else ""
        order = "r.type, r.inst, r.grp, p.source, p.path" + (", s.key" if text is not None else "")
        items = []
        for row in self.db.execute(f"SELECT {cols} FROM {sql} ORDER BY {order} LIMIT ? OFFSET ?",
                                   [*args, limit, offset]):
            type_, grp, inst, nm, iname, cls, module, comb, size, src, path = row[:11]
            o = _item(type_, grp, inst)
            o.update(name=nm, source=src, package=path, size=size, combined=comb is not None)
            if iname is not None:
                _tuning_type(o, iname)
                o.update(s=str(_unsigned(inst)), module=module)
                o["class"] = cls
            if text is not None:
                o.update(string_key=f"0x{row[11]:08X}", text=row[12], locale=stbl.locale(_unsigned(inst)))
            if unique:
                o["copies"] = row[-1]
            items.append(o)
        return {"total": total, "items": items}

    @_guard
    def named(self, name, type=None, partial=False, limit=50):
        """[(type, instance, name)] of the tunings with that exact name (or containing it)."""
        sql = ("SELECT DISTINCT type, inst, name FROM resources INDEXED BY resources_name WHERE iname IS NOT NULL AND "
               + ("lname IS NOT NULL AND instr(lname, ?) > 0" if partial else "lname = ?"))
        args = [_clean(name).casefold()]
        if type is not None:
            sql += " AND type = ?"
            args.append(type)
        return [(t, _unsigned(i), n) for t, i, n in
                self.db.execute(sql + " ORDER BY type, inst LIMIT ?", [*args, limit])]

    @_guard
    def names(self, instances):
        """{instance: name} of the known ones; if several resources match, the tuning wins."""
        out, todo = {}, [_signed(i) for i in set(instances)]
        for k in range(0, len(todo), 500):
            part = todo[k:k + 500]
            for inst, name in self.db.execute(
                    "SELECT inst, name FROM resources WHERE name IS NOT NULL AND inst IN "
                    f"({','.join('?' * len(part))}) ORDER BY iname IS NULL", part):
                out.setdefault(_unsigned(inst), name)
        return out

    @_guard
    def typed_names(self, instances):
        """{(instance, type): name}; the name of the game wins over that of a mod."""
        out, todo = {}, [_signed(i) for i in set(instances)]
        for k in range(0, len(todo), 500):
            part = todo[k:k + 500]
            for inst, type_, name in self.db.execute(
                    "SELECT r.inst, r.type, r.name FROM resources r JOIN packages p ON p.id = r.pkg "
                    f"WHERE r.name IS NOT NULL AND r.inst IN ({','.join('?' * len(part))}) "
                    "ORDER BY p.source <> 'game', p.path, r.id", part):
                out.setdefault((_unsigned(inst), type_), name)
        return out

    @_guard
    def described(self, instances):
        """({instance: (class|None, name)}, {ambiguous instances}).

        Tuning wins over other resources and the game over mods; if different names still
        remain, the instance is ambiguous and none is given.
        """
        rows, todo = {}, [_signed(i) for i in set(instances)]
        for k in range(0, len(todo), 500):
            part = todo[k:k + 500]
            for inst, name, cls, iname, src in self.db.execute(
                    "SELECT r.inst, r.name, r.cls, r.iname, p.source FROM resources r "
                    "JOIN packages p ON p.id = r.pkg WHERE r.name IS NOT NULL AND r.inst IN "
                    f"({','.join('?' * len(part))})", part):
                rows.setdefault(_unsigned(inst), []).append(((iname is None, src != "game"), name, cls))
        out, ambiguous = {}, set()
        for inst, found in rows.items():
            best = min(r[0] for r in found)
            names = {r[1] for r in found if r[0] == best}
            if len(names) > 1:
                ambiguous.add(inst)
                continue
            classes = {r[2] for r in found if r[0] == best}
            out[inst] = (classes.pop() if len(classes) == 1 else None), names.pop()
        return out, ambiguous

    @_guard
    def texts(self, keys, locale=0):
        """{key: text} in one language (code of `stbl.LOCALES`)."""
        out, todo = {}, sorted(set(keys))
        for k in range(0, len(todo), 500):
            part = todo[k:k + 500]
            out.update(self.db.execute(
                "SELECT s.key, s.text FROM resources r JOIN strings s ON s.res = r.id "
                "WHERE r.type = ? AND ((r.inst >> 56) & 255) = ? AND s.key IN "
                f"({','.join('?' * len(part))})", (types.STBL, locale, *part)))
        return out

    @_guard
    def conflicts(self, source=None, limit=100, offset=0):
        limit, offset = _page(limit, offset)
        sql = ("SELECT r.type, r.grp, r.inst, p.source FROM resources r "
               "JOIN packages p ON p.id = r.pkg WHERE r.comb IS NULL")
        args = []
        if source is not None:
            sql += " AND p.source = ?"
            args.append(source)
        sql += " GROUP BY r.type, r.inst, r.grp, p.source HAVING MIN(r.pkg) <> MAX(r.pkg)"
        total = self.db.execute(f"SELECT COUNT(*) FROM ({sql})", args).fetchone()[0]
        page = self.db.execute(f"{sql} ORDER BY r.type, r.inst, r.grp, p.source LIMIT ? OFFSET ?",
                               [*args, limit, offset]).fetchall()
        items, cache = [], {}
        try:
            for type_, grp, inst, src in page:
                paths = [r[0] for r in self.db.execute(
                    "SELECT DISTINCT p.path FROM resources r JOIN packages p ON p.id = r.pkg "
                    "WHERE r.type=? AND r.inst=? AND r.grp=? AND r.comb IS NULL AND p.source=? "
                    "ORDER BY p.path COLLATE NOCASE", (type_, inst, grp, src))]
                name = self.db.execute(
                    "SELECT MAX(r.name) FROM resources r JOIN packages p ON p.id = r.pkg "
                    "WHERE r.type=? AND r.inst=? AND r.grp=? AND r.comb IS NULL AND p.source=?",
                    (type_, inst, grp, src)).fetchone()[0]
                o = _item(type_, grp, inst)
                key = dbpf.Key(type_, grp, _unsigned(inst))
                o.update(name=name, source=src, packages=paths, identical=_identical(cache, paths, key))
                items.append(o)
        finally:
            for p, _ in cache.values():
                p.close()
        return {"total": total, "items": items}

    @_guard
    def where(self, key):
        rows = self.db.execute(
            "SELECT p.source, p.path, r.name, r.size, r.comb FROM resources r JOIN packages p ON p.id = r.pkg "
            "WHERE r.type=? AND r.inst=? AND r.grp=? ORDER BY p.source, p.path COLLATE NOCASE, r.id",
            (key.type, _signed(key.instance), key.group))
        base = _item(key.type, key.group, key.instance)
        return [{**base, "source": s, "package": p, "name": n, "size": size, "combined": c is not None}
                for s, p, n, size, c in rows]

    def _delta_of(self, source, grp, comb):
        """Delta package that brings the same combined tuning, and therefore replaces it."""
        return next((p for p, in self.db.execute(
            "SELECT p.path FROM resources r JOIN packages p ON p.id = r.pkg WHERE r.type=? AND r.inst=? "
            "AND r.grp=? AND r.comb IS NULL AND p.source=? ORDER BY p.path", (COMBINED_TUNING, comb, grp, source))
            if "delta" in p.lower()), None)

    @_guard
    def tuning_xml(self, s, itype=None):
        """XML of a tuning. If it is in several places the original wins: source
        "game", Delta path, loose resource before combined, and last path."""
        s = _int(s, "id de tuning")
        rows = self.db.execute(
            "SELECT r.type, r.grp, r.iname, r.cls, r.module, r.name, r.comb, r.node, p.source, p.path "
            "FROM resources r JOIN packages p ON p.id = r.pkg WHERE r.inst=? AND r.iname IS NOT NULL "
            "ORDER BY p.path COLLATE NOCASE DESC", (_signed(s),)).fetchall()
        if itype is not None:
            wanted = itype if isinstance(itype, int) else types.BY_NAME.get(str(itype).lower())
            if wanted is None:
                wanted = next((r[0] for r in rows if r[2] == itype), None)
                if wanted is None and str(itype).lower().startswith("0x"):
                    wanted = types.parse(str(itype))
            rows = [r for r in rows if r[0] == wanted]
        if not rows:
            raise S4Error("ITEM_NOT_FOUND", f"no hay tuning con s={s} en el índice", s=str(s),
                          itype=itype, hint="reconstruye el índice si faltan paquetes")
        rows.sort(key=lambda r: (r[8] != "game", "delta" not in r[9].lower(), r[6] is not None))
        if len({r[0] for r in rows}) > 1:
            cands = {}
            for r in rows:
                o = {**_item(r[0], r[1], s), "class": r[3], "name": r[5], "source": r[8], "package": r[9]}
                _tuning_type(o, r[2])
                cands.setdefault(r[0], o)
            raise S4Error("AMBIGUOUS", f"varios tipos de tuning tienen s={s}; indica el tipo",
                          candidates=list(cands.values()))
        error = None
        for i, (type_, grp, iname, cls, module, name, comb, node, src, path) in enumerate(rows):
            try:
                with dbpf.Package.open(path) as p:
                    if comb is None:
                        xml = p.get(dbpf.Key(type_, grp, s))
                    else:
                        xml = _extract(self._combined_of(p, path, dbpf.Key(COMBINED_TUNING, grp, _unsigned(comb))),
                                       node, s, iname)
            except OSError as e:
                error = S4Error("IO", f"no se puede leer {path}: {e}", path=path)
                continue
            except S4Error as e:
                error = e
                continue
            info = _item(type_, grp, s)
            _tuning_type(info, iname)
            info.update(source=src, package=path, s=str(s), module=module, name=name,
                        origin="standalone" if comb is None else "combined")
            info["class"] = cls
            if comb is not None:
                info["assumption"] = ASSUMPTION
                newer = None if "delta" in path.lower() else self._delta_of(src, grp, comb)
                if newer:
                    info["superseded_by"] = newer
            info["other_locations"] = [{"source": r[8], "package": r[9],
                                        "origin": "standalone" if r[6] is None else "combined"}
                                       for j, r in enumerate(rows) if j != i]
            return xml, info
        raise error

    def _combined_of(self, package, path, key):
        """The already read combined tuning; keeps the last two, which repeat when asking for several tunings."""
        st = os.stat(path)
        full = path, st.st_size, st.st_mtime_ns, key
        got = self._combined.pop(full, None)
        if got is None:
            try:
                got = combined.read(package.get(key))
            except S4Error:
                raise
            except Exception as ex:
                raise S4Error("BAD_FORMAT", f"combined tuning dañado: {ex}") from None
            while len(self._combined) > 1:
                self._combined.pop(next(iter(self._combined)))
        self._combined[full] = got
        return got

    @_guard
    def read_all(self, type_, source="game", instances=None):
        """{key: bytes} of the loose resources of a type, or only of those instances. Among repeated ones, that of
        `tuning_xml` counts: Delta and last path."""
        sql = ("SELECT r.grp, r.inst, p.path FROM resources r JOIN packages p ON p.id = r.pkg "
               "WHERE r.type=? AND r.comb IS NULL AND p.source=?")
        if instances is None:
            rows = self.db.execute(sql, (type_, source))
        else:
            rows = [row for i in instances for row in self.db.execute(sql + " AND r.inst=?", (type_, source, _signed(i)))]
        best = {}
        for grp, inst, path in rows:
            key = dbpf.Key(type_, grp, _unsigned(inst))
            best[key] = max(best.get(key, (False, "")), ("delta" in path.lower(), path))
        out, paths = {}, {}
        for key, (_, path) in best.items():
            paths.setdefault(path, []).append(key)
        for path, keys in paths.items():
            if path not in self._packages:          # reading the index of a game package is costly: it is done once
                p = _open_package(path)
                self._packages[path] = p, {e.key: e for e in reversed(p.entries) if not e.deleted}
            p, entries = self._packages[path]
            for key in keys:
                out[key] = p.data(entries[key]) if key in entries else p.get(key)
        return out

    @_guard
    def tunings(self, type_, source="game", cls=None, limit=None):
        """[root element] of all tunings of a type that go in combined tuning, without repeating. With `cls`, only
        those of that class; with `limit`, at most that many, spread over all of them."""
        sql = ("SELECT r.inst, r.grp, r.comb, r.node, p.path FROM resources r JOIN packages p ON p.id = r.pkg "
               "WHERE r.type=? AND r.comb IS NOT NULL AND p.source=?")
        values = [type_, source]
        if cls is not None:
            sql, values = sql + " AND r.cls=?", values + [cls]
        best = {}
        for inst, grp, comb, node, path in self.db.execute(sql, values):
            best[inst] = max(best.get(inst, (False, "", 0, 0, 0)), ("delta" in path.lower(), path, grp, comb, node))
        if limit and len(best) > limit:
            keys = sorted(best, key=_unsigned)
            best = {k: best[k] for k in (keys[i * len(keys) // limit] for i in range(limit))}
        out, places = [], {}
        for inst, (_, path, grp, comb, node) in best.items():
            places.setdefault((path, grp, comb), []).append((node, str(_unsigned(inst))))
        for (path, grp, comb), nodes in sorted(places.items()):
            with _open_package(path) as p:
                c = combined.read(p.get(dbpf.Key(COMBINED_TUNING, grp, _unsigned(comb))))
            for node, s in sorted(nodes):
                try:
                    if c.attrs(node).get("s") != s:
                        raise ValueError("la posición ya no es la indexada")
                    out.append(c.element(node))
                except S4Error:
                    raise
                except Exception as e:
                    raise S4Error("BAD_FORMAT", f"no se puede extraer el tuning {s}: {e}", path=path,
                                  hint="reconstruye el índice con `s4aimod-cli index build`") from None
        return out


def _open_package(path):
    try:
        return dbpf.Package.open(path)
    except OSError as e:
        raise S4Error("IO", f"no se puede leer {path}: {e}", path=path) from None


class _Transaction:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, kind, *a):
        self.db.execute("COMMIT" if kind is None else "ROLLBACK")


def _scan_combined(data):
    """List of (s, type, attributes, node) of the instances of a combined tuning."""
    out = []
    for node, a in combined.read(data).instances():
        if not a["s"].isdecimal() or int(a["s"]) >> 64:
            continue
        iname = a.get("i") or "tuning"
        type_ = types.TUNING_IDS.get(iname)
        out.append((int(a["s"]), fnv32(iname) if type_ is None else type_, a, node))
    return out


def _extract(c, node, s, iname):
    try:
        a = c.attrs(node)
        if a.get("s") == str(s) and (a.get("i") or "tuning") == iname:
            e = c.element(node)
            indent(e)
        else:       # the resource changed since it was indexed
            e = c.find(s, iname)
    except S4Error:
        raise
    except Exception as ex:
        raise S4Error("BAD_FORMAT", f"combined tuning dañado: {ex}") from None
    if e is None:
        raise S4Error("ITEM_NOT_FOUND", f"s={s} ya no está en el combined tuning; reconstruye el índice")
    return tuning.dump(e)


def _identical(cache, paths, key):
    """True/False according to the decompressed content; None if something cannot be read."""
    seen = set()
    try:
        for path in paths:
            if path not in cache:
                if len(cache) >= 64:
                    cache.pop(next(iter(cache)))[0].close()
                p = dbpf.Package.open(path)
                entries = {}
                for e in p.entries:
                    if not e.deleted:
                        entries.setdefault(e.key, e)
                cache[path] = p, entries
            p, entries = cache[path]
            seen.add(p.data(entries[key]))
    except Exception:
        return None
    return len(seen) == 1
