"""FF VI for the column audit: a ROM's data records by the PR row each stands for, and the template each ported
spell was built on (read off the porter as it runs)."""
import contextlib


def records(rom_path, vanilla=False):
    """{PR table: {PR row id: the SNES record}} of a ROM: spells, monsters (with their steal and drop bytes), items,
    weapons and armor. vanilla=True: by the vanilla game's own slots (no mod's id overrides)."""
    import ff6snes as S
    import idmap as M
    rom = S.Rom(rom_path)
    out = {"ability": {}, "monster": {}, "weapon": {}, "armor": {}, "item": {}}
    for i, d in enumerate(rom.table(*S.SPELLS)):
        k = M.spell(i)
        if k is not None and i != 255:
            out["ability"].setdefault(int(k), bytes(d))
    for e in S.enemies(rom):
        k = M.monster(e.id)
        if k is not None and not S.blank_enemy(rom, e.id):
            out["monster"].setdefault(int(k), bytes(e.raw) + bytes(e.items))
    for it in S.items(rom):
        m = (M.default_item if vanilla else M.item)(it.id)
        if m and m[0] in out:
            out[m[0]].setdefault(int(m[1]), bytes(it.raw))
    return out


@contextlib.contextmanager
def templates():
    """While a port runs: -> {"ability": {PR ability: the PR ability its row was built on}}, filled when the spell
    porter is done."""
    import idmap as M
    import port_spells
    got, orig = {}, port_spells.SpellPorter.port

    def port(self):
        r = orig(self)
        got["ability"] = {int(k): int(M.spell(t)) for k, t in self.templates.items() if M.spell(t) is not None}
        return r
    port_spells.SpellPorter.port = port
    try:
        yield got
    finally:
        port_spells.SpellPorter.port = orig


# --- a fixed mod's port, for its audit profile ---

def kit_data(pr):
    """The porter reads its data from the mod repository's pr/data (prdata.ROOT, with the kit as its kit/ submodule):
    the kit's pr/data files the repository doesn't have go there first, as the train's re-port does (untracked)."""
    import os
    import shutil
    kd, hd = os.path.join(pr, "..", "kit", "pr", "data"), os.path.join(pr, "data")
    for r, _dirs, names in os.walk(kd):
        for n in names:
            dst = os.path.join(hd, os.path.relpath(os.path.join(r, n), kd))
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(r, n), dst)


def make_port(profile, dest, pr):
    """Port a mod (a porter profile object) into dest/port, and write beside it what the column audit reads
    (records.json: the vanilla and the mod's records by PR row, each ported spell's template)."""
    import json
    import os
    import port
    import prdata as P
    out = os.path.join(dest, "port")
    kit_data(pr)
    cls = profile.__class__
    profile.__class__ = type(cls.__name__, (cls,), {"out": property(lambda self: out)})
    os.chdir(pr)
    try:
        with templates() as tmpl:
            port.main(profile)
    finally:
        profile.__class__ = cls
    hexed = lambda recs: {t: {str(k): v.hex() for k, v in rows.items()} for t, rows in recs.items()}  # noqa: E731
    with open(os.path.join(dest, "records.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"vanilla": hexed(records(P.VANILLA_ROM, vanilla=True)), "mod": hexed(records(profile.rom)),
                   "templates": tmpl}, f)


def reuse_port(folder, dest):
    """A port made elsewhere (a mod whose port only runs in the workshop), for the audits: dest/where.txt names it.
    No records are written, so the column audit has nothing to read: which PR row a mod's record stands for is the
    porter's state while it runs (a mod's own item numbering), and guessing it gives findings about the wrong rows."""
    import os
    if not os.path.exists(os.path.join(folder, "port_report.txt")):
        raise SystemExit(f"no port in {folder} (no port_report.txt)")
    with open(os.path.join(dest, "where.txt"), "w", encoding="utf-8") as f:
        f.write(os.path.abspath(folder))


def open_port(folder, vanilla):
    """The audits' port object of a folder made by make_port or reuse_port."""
    import os
    from .model import Port
    where = os.path.join(folder, "where.txt")
    files = open(where, encoding="utf-8").read().strip() if os.path.exists(where) else None
    return Port(folder, vanilla, files=files)


def rows(port):
    """The column audit's rows of a port made by make_port."""
    import json
    import os
    from .columns import Rows
    path = os.path.join(port.dir, "records.json")
    if not os.path.exists(path):
        return []                   # a port made elsewhere (reuse_port)
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    read = lambda recs: {int(k): bytes.fromhex(v) for k, v in recs.items()}  # noqa: E731
    return [Rows(t, read(doc["vanilla"].get(t, {})), read(doc["mod"].get(t, {})), doc["templates"].get(t))
            for t in sorted(doc["mod"]) if t != "ability" or doc["templates"].get(t)]


REPORT_BAD = (r"Traceback \(most recent call last\)", r"^\s*warning:", r"^\s*error:", r"\bskipped\b", r"\bfailed\b",
              r"not found")      # a porter's report line that says something was left out
