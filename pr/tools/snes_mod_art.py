"""A FF6 SNES mod's own character sprites, townsfolk and portraits as the Pixel Remaster's art, for any mod (kit
tool; pr/MODDING.md "SNES sprites -> PR art", pr/docs/porter.md "Songs and art").

    python tools/snes_mod_art.py MOD.sfc --out DIR       # the art folder alone (no port)

    import snes_mod_art
    summary = snes_mod_art.port(out_dir, mod, vanilla, log)   # port.py's step (mod: its US-layout image)

Which PR art is drawn from which SNES sheet, palette and pose is the kit's map of vanilla's art
(plugin/BattleOptionsPlugin/snes_art.json, tools/snes_art.py: the cast's battle groups and field atlases, ~110
townsfolk and object atlases, the 19 portraits). Its sheets are vanilla's file offsets; each is turned back into
its SNES sprite number (the field sprite pointer table, C0/D0F2 + C0/D23C), and the mod's own pointer for that
number says where the mod keeps it. Palettes: the cast's from the mod's per-slot palette index (C2/CE2B), the
rest at the map's palette; portraits at ED/1D00 and ED/5860. Tables a mod moved are followed by port.py's image
(tools/snes_tables.py lists these). A group whose sheet and palette bytes are vanilla's is left to the PR's own
art; every other one is drawn from the mod's pixels with the map's poses (tools/snes_charsprites.py) and written
with pr_art.ArtWriter (PNGs + art.json), which the kit's ArtSwap serves (PrKit/Snes/SnesModMedia.cs). Monsters are
tools/port_sprites.py's (sprite_images "snes"), into the same folder.

Made from the mod's ROM where the port runs; nothing of the PR's art is read or written.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401
except ImportError:   # the kit repository alone has none (its tools are already on the path)
    pass

PAL_INDEX = 0x02CE2B        # C2/CE2B: each character slot's palette (0-7)


def _say(log, m):
    if log:
        log(m)


def art_map():
    import snes_art as A
    with open(A.OUT, encoding="utf-8") as f:
        return json.load(f)


def sprite_numbers(vanilla):
    """{vanilla sheet file offset: its field sprite number} (the first number pointing there)."""
    import snes_art as A
    out = {}
    for n in range(A.SHEETS):
        out.setdefault(A._sheet_start(vanilla, n), n)
    return out


def port(out_dir, mod, vanilla, log=print, data=None):
    """Write the mod's changed character art into out_dir (ArtWriter folder). Returns a summary dict."""
    import pr_art
    import snes_art as A
    import snes_charsprites as C
    mod, vanilla = bytes(mod), bytes(vanilla)
    data = data or art_map()
    poses, specs = data["poses"], data["specs"]
    slots = C.data()["slots"]
    own_slot = {g["battle"].upper(): int(s) for s, g in slots.items()}     # a slot's own battle group
    numbers = sprite_numbers(vanilla)
    writer = pr_art.ArtWriter(out_dir, standalone_battle=True)
    done = {"battle": [], "field": [], "faces": []}
    skipped = []

    def where(entry, rom):
        """(sheet (at, size), palette offset) of a map entry in `rom` (the mod: its own pointer for the sprite)."""
        at, sz = entry["sheet"]
        n = numbers.get(at)
        if n is None:
            return None
        start = A._sheet_start(rom, n)
        if start + sz > len(rom):
            return None
        return (start, sz), entry["pal"]

    def palette_of(group, entry, rom):
        s = own_slot.get(group)
        if s is not None:
            i = rom[PAL_INDEX + s]
            if i < 8:
                return A.field_pal(i)
        return entry["pal"]

    def changed(group, entry):
        got = where(entry, mod)
        if got is None:
            skipped.append(group)
            return None
        (at, sz), _ = got
        pal = palette_of(group, entry, mod)
        vat, vsz = entry["sheet"]
        vpal = palette_of(group, entry, vanilla)
        if mod[at:at + sz] == vanilla[vat:vat + vsz] and mod[pal:pal + 32] == vanilla[vpal:vpal + 32]:
            return None
        return (at, sz), pal

    for group, e in sorted(data["battle"].items()):
        got = changed(group, e)
        if not got:
            continue
        frames = A._frames(mod, e["frames"], got[0], got[1], poses, specs, e.get("objects"))
        frames = {n: px for n, (w, h, px) in frames.items() if (w, h) == (C.FRAME, C.FRAME)}
        if frames:
            writer.character(group.lower(), frames)
            done["battle"].append(group)
    for group, e in sorted(data["field"].items()):
        got = changed(group, e)
        if not got:
            continue
        frames = A._frames(mod, e["frames"], got[0], got[1], poses, specs, e.get("objects"))
        if not frames:
            continue
        atlas = {}
        for k, (png, rects) in enumerate(pr_art.pack_shelves(frames, width=256)):
            fn = f"{group.lower()}_{k}.png"
            writer.png(fn, png)
            for n, r in rects.items():
                atlas[n] = {"png": fn, "rect": r, "pivot": e.get("pivots", {}).get(n, [0.5, 0])}
        writer.art["atlases"][group] = atlas
        done["field"].append(group)
    for group, e in sorted(data["faces"].items()):
        g, p = e["gfx"], e["pal"]
        if mod[g:g + C.PORTRAIT_SIZE] == vanilla[g:g + C.PORTRAIT_SIZE] and mod[p:p + 32] == vanilla[p:p + 32]:
            continue
        writer.face(group.lower(), C.portrait(mod[g:g + C.PORTRAIT_SIZE], mod[p:p + 32]))
        done["faces"].append(group)
    writer.save()
    cast = [g for g in done["battle"] if g in own_slot]
    names = {g["battle"].upper(): g["name"] for g in slots.values()}
    summary = {"battle": len(done["battle"]), "field": len(done["field"]), "faces": len(done["faces"]),
               "cast": [names.get(g, g) for g in cast], "skipped": len(skipped)}
    _say(log, f"art: the mod's own pixels for {len(done['battle'])} battle groups ({', '.join(summary['cast']) or 'none'}), "
              f"{len(done['field'])} field atlases, {len(done['faces'])} portraits"
              + (f"; {len(skipped)} groups whose SNES sprite has no pointer of its own: kept" if skipped else ""))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("rom")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    import ff6snes as S
    import prdata as P
    import snes_tables as T
    rom, van = S.rom_bytes(a.rom), S.rom_bytes(P.VANILLA_ROM)
    image, _, _ = T.follow(rom, van, T.detect(rom, van))
    print(port(a.out, image, van))
    return 0


if __name__ == "__main__":
    sys.exit(main())
