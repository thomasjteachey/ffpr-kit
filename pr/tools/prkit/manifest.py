"""A release manifest inside a player zip: what the zip holds, and what it was built from.

    .venv/Scripts/python tools/kit.py manifest <zip>                         print the zip's manifest (or say it has none)
    .venv/Scripts/python tools/kit.py manifest <zip> --stamp --mod <key> [--kit SHA] [--source SHA] [--complete]
                                                                             write one into a zip made another way

`kit.py package` writes one into every zip it makes. A release put together by hand (an earlier zip with a new DLL)
gets one with --stamp. The file is <plugin folder>/release_manifest.json (BepInEx/plugins/<Mod>/), or
<Mod>-manifest.json at the zip's top for a mod with no plugin:

    {"manifest": 1, "mod": "BraveNewWorld", "id": "bnw", "game": "ff6", "version": "0.26.137",
     "kit": "<ffpr-kit commit>", "source": "<the mod repository's commit>",
     "misses": {"kept": 50, "twins": 214, "unknown": 15, "lookups": 14},        (the port's, tools/port_misses.py)
     "complete": ["FINAL FANTASY VI_Data/StreamingAssets/Magicite/BraveNewWorld"],
     "files": {"<path in the game folder>": "<sha256>", ...}}

Why: an installer that only overwrites leaves the files an older release had and the new one dropped (BNW's ~330
renamed AI and chest files, 2026-12-19), and a shipped zip drifts from anything a port makes with nobody noticing
(0.26.132: 387 files no port made). With the manifest an installer removes what the last one listed and this one
doesn't, and everything in a `complete` folder the zip doesn't hold; and a bug report can say exactly which build
the player has.

`complete` lists the folders the zip holds whole. Only the Magicite folder qualifies, and only for a mod that asks
(modkit.json "package_complete": true) and makes nothing there on the player's machine: a seed mod writes its
seeds into its Magicite folder, and a plugin folder holds the player's own files.

The manifest is not one of the files the release gate hashes (tools/release_gate.py takes only the plugin names in
modkit.json), so stamping a tested zip leaves its build identity alone.
"""
import hashlib
import json
import os
import subprocess
import zipfile

NAME = "release_manifest.json"
VERSION = 1


def manifest_path(m):
    """where the manifest sits in the zip for mod m"""
    return f"BepInEx/plugins/{m.name}/{NAME}" if m.has_plugin else f"{m.name}-manifest.json"


def magicite_folder(m):
    return f"{m.game.title}_Data/StreamingAssets/Magicite/{m.name}"


def git_head(path):
    """the commit checked out at path ("<sha>-dirty" with local changes to tracked files), or None outside git"""
    try:
        r = subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20)
        if r.returncode:
            return None
        sha = r.stdout.strip()
        d = subprocess.run(["git", "-C", path, "status", "--porcelain", "--untracked-files=no"], capture_output=True,
                           text=True, timeout=60)
        return sha + ("-dirty" if d.returncode == 0 and d.stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return None


def provenance(m, kit=None, source=None):
    """(kit commit, mod repository commit): as given, else $PRKIT_KIT_SHA / $PRKIT_SOURCE_SHA, else git's answer for
    the mod's folder (a kit/ submodule beside its pr/ is the kit; with none the folder is the kit's own)"""
    root = os.path.dirname(os.path.normpath(m.root))
    sub = os.path.join(root, "kit")
    here = None
    if kit is None:
        kit = os.environ.get("PRKIT_KIT_SHA")
    if source is None:
        source = os.environ.get("PRKIT_SOURCE_SHA")
    if kit is None or source is None:
        here = git_head(root)
    if kit is None:
        kit = git_head(sub) if os.path.exists(os.path.join(sub, ".git")) else here
    if source is None:
        source = here
    return kit, source


def misses_counts(m):
    """the port's miss counts (tools/port_misses.py's port_misses.json in the mod's Magicite folder), or None"""
    if not m.magicite:
        return None
    try:
        with open(os.path.join(m.path(m.magicite), "port_misses.json"), encoding="utf-8") as f:
            return json.load(f).get("counts")
    except (OSError, ValueError):
        return None


def complete_folders(m):
    """the folders the zip holds whole (see the module's text)"""
    if not (m.doc.get("package_complete") and m.magicite and m.package_magicite):
        return []
    if m.player_setup or any(True for p in m.package_leave_out if p):
        return []
    return [magicite_folder(m)]


def build(m, files, kit=None, source=None, complete=None, misses=None):
    """files: {zip path: sha256 hex} -> the manifest dict"""
    kit, source = provenance(m, kit, source)
    doc = {"manifest": VERSION, "mod": m.name, "id": m.id, "game": m.game_id, "version": m.version() or None,
           "kit": kit, "source": source}
    misses = misses if misses is not None else misses_counts(m)
    if misses:
        doc["misses"] = misses
    doc["complete"] = complete_folders(m) if complete is None else list(complete)
    doc["files"] = {k: files[k] for k in sorted(files)}
    return doc


def dumps(doc):
    return json.dumps(doc, indent=1) + "\n"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find(names):
    """the manifest's name among a zip's names, or None"""
    for n in names:
        n2 = n.replace("\\", "/")
        if n2.endswith("/" + NAME) and n2.startswith("BepInEx/plugins/") and n2.count("/") == 3:
            return n
    for n in names:
        if "/" not in n.replace("\\", "/") and n.endswith("-manifest.json"):
            return n
    return None


def read(zip_path):
    """the manifest in a zip, or None"""
    with zipfile.ZipFile(zip_path) as z:
        name = find(z.namelist())
        if not name:
            return None
        try:
            doc = json.loads(z.read(name).decode("utf-8"))
        except ValueError:
            return None
    return doc if isinstance(doc, dict) and doc.get("manifest") else None


def stamp(zip_path, m, kit=None, source=None, complete=None):
    """write (or replace) the manifest in an existing zip, every other entry kept byte for byte -> the manifest"""
    tmp = zip_path + ".stamp"
    files = {}
    with zipfile.ZipFile(zip_path) as z, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        old = find(z.namelist())
        infos = [i for i in z.infolist() if i.filename != old]
        for info in infos:
            data = z.read(info.filename)
            if not info.filename.endswith("/") and not ("/" not in info.filename and info.filename.lower().endswith(".txt")):
                files[info.filename.replace("\\", "/")] = hashlib.sha256(data).hexdigest()
            out.writestr(info, data, zipfile.ZIP_DEFLATED)
        doc = build(m, files, kit, source, complete)
        out.writestr(manifest_path(m), dumps(doc))
    os.replace(tmp, zip_path)
    return doc


def stale(prev_files, doc, installed_in_complete=()):
    """What an installer removes after laying this zip down: the paths the last install listed that this one doesn't,
    and (installed_in_complete: the paths found on disk under the manifest's `complete` folders) everything there
    the zip doesn't hold. Pure: the installer does the walking and deleting. -> sorted paths"""
    now = set(doc.get("files") or ())
    gone = {p for p in (prev_files or ()) if p not in now and not protected(p)}
    whole = tuple(c.rstrip("/") + "/" for c in doc.get("complete") or ())
    gone |= {p for p in installed_in_complete if p.startswith(whole) and p not in now} if whole else set()
    return sorted(gone)


def protected(path):
    """never removed by an installer: the player's settings and saves"""
    p = path.replace("\\", "/").lower()
    return p.startswith("bepinex/config/") or "/save" in p or p.endswith(".cfg")
