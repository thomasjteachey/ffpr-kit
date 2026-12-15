"""Facts a port reads from a game data folder that are the same for every seed (every chest entity, the game's own
SysCall names...), kept so the next run doesn't read thousands of files again. A seed port on a player's machine
reads one game data folder over and over; opening each file is what costs (seconds per thousand on Windows).

    from prkit import gdcache
    calls = gdcache.memo(gd.root, "job_calls", build, version=1)   # build() -> anything JSON can hold

  - in this process: one build per (folder, name, version);
  - on disk: <folder's parent>/.prkit_cache/<folder's name>/<name>.json, beside the folder and never in it (a bundle
    copies the folder). It holds the folder's stamp: the setup marker (.complete, the manifest id a player's setup
    wrote last) when the folder has one, else its top-level entries' names and times. A cache is rebuilt if the
    folder moves (some facts contain absolute paths) or its stamp or version changes.
  - a cache that can't be written (a read-only folder) is no error: the build's result is used.
  - PRKIT_NO_CACHE=1 in the environment: always built, nothing kept (a bundle that traces which game files a port
    opens must see every read).
JSON turns tuples into lists: a caller that needs tuples converts them back.
"""
import hashlib
import json
import os

MARK = ".complete"
_mem = {}


def stamp(root):
    mark = os.path.join(root, MARK)
    if os.path.exists(mark):
        with open(mark, encoding="utf-8") as f:
            return "mark:" + f.read().strip()
    try:
        entries = sorted((e.name, e.stat().st_mtime_ns) for e in os.scandir(root))
    except OSError:
        return None
    return "dir:" + hashlib.sha1(repr(entries).encode("utf-8")).hexdigest()[:16] + f":{len(entries)}"


def path(root, name):
    root = os.path.abspath(root)
    return os.path.join(os.path.dirname(root), ".prkit_cache", os.path.basename(root), name + ".json")


def memo(root, name, build, version=1):
    if os.environ.get("PRKIT_NO_CACHE"):
        return build()
    root = os.path.abspath(root)
    key = (root, name, version)
    if key in _mem:
        return _mem[key]
    st = stamp(root)
    p = path(root, name)
    if st is not None and os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            if doc.get("root") == root and doc.get("stamp") == st and doc.get("version") == version:
                _mem[key] = doc["value"]
                return _mem[key]
        except (OSError, ValueError, KeyError):
            pass
    value = build()
    _mem[key] = value
    if st is not None:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"root": root, "stamp": st, "version": version, "value": value}, f, ensure_ascii=False)
            os.replace(tmp, p)
        except OSError:
            pass
    return value
