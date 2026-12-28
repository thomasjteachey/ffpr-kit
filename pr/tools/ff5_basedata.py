"""FF V's part of a ROM-free port's base data (snes_basedata, which any game's porter uses): which bytes of the two images
are text records, how the port compares one, and the whole of each table a port reads a record of.

    records = text_records(van, mod)
    van, mod, kept = snes_basedata.zero_shared(van, mod, records, shown)       # the data file carries no vanilla text
    mod = snes_basedata.rezero(mod, text_records(van, mod), kept, shown)       # a seed's image, where no ROM is

The tables and texts are the asset list's (snes_rip.RipList: the disassembly's, or the table a mod ships in its place,
snes_rip.set_assets); it is read once: reset() after another list was set.
"""
import ff5snes as F5
import snes_rip as R

_LIST = []
# tables the port reads that the asset list has no name for: the monsters' scripts (pointers, then the scripts, up to the
# monster pictures' outlines)
UNNAMED = ((F5.MONSTER_AI_PTRS, 0x10D004),)


def assets():
    """the asset list in use, English texts"""
    if not _LIST:
        _LIST.append(R.RipList(R.default_disasm_root(F5.GAME), langs=("en",)))
    return _LIST[0]


def reset():
    """another asset list was set (snes_rip.set_assets): read it again"""
    _LIST.clear()


def whole_assets(offsets, van):
    """the offsets, plus the whole of every asset one of them falls in: another seed reads other records of the same tables
    (chests, monsters, items), never other tables"""
    rl = F5.Game(van).rl
    spans = list(UNNAMED)
    for group in (rl.data, rl.text):
        for name in group:
            try:
                spans.append(rl.span(name))
            except (KeyError, ValueError):
                pass
    out = set(offsets)
    for s, e in spans:
        if e - s < 0x40000 and any(x in out for x in range(s, e)):
            out.update(range(s, e))
    return out


def shown(key, raw):
    """what the port compares of a text record: dialogue as the PR shows it (ff5_line_map.pr_text), names decoded"""
    import ff5_line_map as LM
    stem = key.rsplit(":", 1)[0]
    t = assets().codec(stem).decode(raw)
    return LM.pr_text(t) if stem.startswith("dlg") else t.rstrip()


def text_records(van, mod):
    """{"<asset>:<i>": ((van start, end), (mod start, end))} of every text asset's strings"""
    rl = assets()
    out = {}
    for stem in rl.text:
        try:
            vs, ms = rl.spans(van, stem), rl.spans(mod, stem)
        except (KeyError, ValueError, IndexError):
            continue
        for i, (a, b) in enumerate(zip(vs, ms)):
            out[f"{stem}:{i}"] = (a, b)
    return out
