"""FF VI's two world maps: a mod's changed tiles put on the remaster's.

The remaster's world maps are the SNES's cell for cell (256 x 256, 99.5% and more of the cells follow one table), so a mod's
new island or mountain is drawn with the tiles the remaster uses for the same SNES tile elsewhere: its picture (tilemap.json),
its terrain (attribute.json) and which way of travel may enter it (transportation.json). A tile number vanilla's map doesn't
use, which a mod gave a picture of vanilla's (its four 8x8 parts), goes by the tile that has the picture; of several, the
one whose SNES properties (who may walk, land, hide there) are nearest. A cell with a picture of the mod's own has nothing
in the remaster: it is reported and kept.

  python tools/snes_world.py MOD.sfc [OUT_FOLDER]     list the changed cells (and write the maps)
"""
import collections
import json
import os
import sys

import prdata as P
import snes_maps as SM

# (the PR map, the pointers to its tiles and to its tileset in bank EE: three-byte addresses, its tiles' properties: 2 bytes each)
WORLDS = (("Map_10010", 0x2EB20F, 0x2EB212, 0x2E9B14), ("Map_10020", 0x2EB221, 0x2EB21E, 0x2E9D14))
SIZE = 256
FILES = ("tilemap", "attribute", "transportation")


def _unpacked(rom, pointer):
    address = int.from_bytes(rom[pointer:pointer + 3], "little")
    at = address & 0x3FFFFF if address >= 0xC00000 else 0x400000 | address & 0x3FFFFF     # past 4 MB: an expanded ROM's banks 40-7D
    return SM.lzss(rom[at:at + 0x10000])


def tiles(rom, world):
    """(the world's 65536 tile numbers, each number's (picture as its four 8x8 parts, properties))"""
    _, at, tileset, properties = WORLDS[world]
    shapes = _unpacked(rom, tileset)
    return _unpacked(rom, at), [(bytes(shapes[4 * n:4 * n + 4]),
                                 int.from_bytes(rom[properties + 2 * n:properties + 2 * n + 2], "little")) for n in range(256)]


def twins(theirs, van_looks, mod_looks, used):
    """{tile number of the mod's map: the vanilla number `used` on vanilla's map with the same picture}; itself first.
    `used`: {number: cells that have it}. A number without one is left out."""
    by_shape = collections.defaultdict(list)
    for n in used:
        by_shape[van_looks[n][0]].append(n)
    out = {}
    for n in set(theirs):
        shape, properties = mod_looks[n]
        same = by_shape.get(shape, [])
        if same:
            out[n] = n if n in same else min(same, key=lambda k: (bin(van_looks[k][1] ^ properties).count("1"), -used[k], k))
    return out


def layers(doc):
    for layer in doc.get("layers") or []:
        if len(layer.get("data") or ()) == SIZE * SIZE:
            yield layer
        yield from layers(layer)


def redraw(docs, van_tiles, mod_tiles, twin):
    """Changes the PR documents' layers in place where the mod's map differs. -> ([cells changed], [cells without a tile])"""
    cells = [i for i in range(SIZE * SIZE) if van_tiles[i] != mod_tiles[i]]
    known = [i for i in cells if mod_tiles[i] in twin]
    for doc in docs:
        for layer in layers(doc):
            data, learned = layer["data"], collections.defaultdict(collections.Counter)
            for i, n in enumerate(van_tiles):
                learned[n][data[i]] += 1
            new = {i: learned[twin[mod_tiles[i]]].most_common(1)[0][0] for i in known}
            for i, value in new.items():
                data[i] = value
    return known, [i for i in cells if mod_tiles[i] not in twin]


def fights(van_tiles, van_looks, mod_tiles, mod_looks, areas):
    """{cell the mod changed: its fights}: which fights a cell has depends on its zone (an eighth of the map each way) and
    what its fights are set in (its tile's battle background), so a new wood has the fights of the zone's other woods.
    `areas`: the remaster's per cell (encount_grid.json's cells). Cells nobody walks on, and grounds the zone has none of,
    are left out."""
    def key(i, tiles, looks):
        return i % SIZE // 32, i // SIZE // 32, looks[tiles[i]][1] >> 8 & 7

    def walked(i, tiles, looks):
        return not looks[tiles[i]][1] & 0x10
    learned = collections.defaultdict(collections.Counter)
    for i in range(SIZE * SIZE):
        if walked(i, van_tiles, van_looks):
            learned[key(i, van_tiles, van_looks)][areas[i]] += 1
    out = {}
    for i in range(SIZE * SIZE):
        if van_tiles[i] != mod_tiles[i] and walked(i, mod_tiles, mod_looks):
            seen = learned.get(key(i, mod_tiles, mod_looks))
            if seen:
                out[i] = seen.most_common(1)[0][0]
    return out


def port(mod, van, out=None, keys_name="mod_maps", log=print):
    """Writes the world maps the mod changed into the Magicite folder `out`. -> {PR map: [(x, y) changed]}"""
    done = {}
    for world, (pr, *_) in enumerate(WORLDS):
        van_tiles, van_looks = tiles(van, world)
        mod_tiles, mod_looks = tiles(mod, world)
        if len(mod_tiles) != SIZE * SIZE or mod_tiles == van_tiles:
            continue
        src = SM.pr_map_dirs()[pr]
        docs = {}
        for name in FILES:
            with open(os.path.join(src, name + ".json"), encoding="utf-8") as f:
                docs[name] = json.load(f)
        changed, unknown = redraw(docs.values(), van_tiles, mod_tiles,
                                  twins(mod_tiles, van_looks, mod_looks, collections.Counter(van_tiles)))
        done[pr] = [(i % SIZE, i // SIZE) for i in changed]
        log(f"world map {pr}: {len(changed)} cells redrawn" +
            (f", {len(unknown)} with a picture the PR has no tile for: {[(i % SIZE, i // SIZE) for i in unknown][:20]}"
             if unknown else ""))
        if out is None or not changed:
            continue
        import snes_rooms
        group = snes_rooms.group_of(pr)
        rel = os.path.relpath(src, os.path.join(P.VANILLA, group)).replace("\\", "/")
        os.makedirs(os.path.join(out, group, rel), exist_ok=True)
        for name, doc in docs.items():
            with open(os.path.join(out, group, rel, name + ".json"), "w", encoding="utf-8") as f:
                f.write(json.dumps(doc, ensure_ascii=False))
        folder = rel.rsplit("/", 1)[0]
        snes_rooms.add_keys(out, group, keys_name, [(f"{pr}/{name}", f"{folder}/{pr}/{name}") for name in FILES])
    return done


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    import ff6snes
    port(ff6snes.Rom(sys.argv[1]).data, ff6snes.Rom(P.VANILLA_ROM).data, *sys.argv[2:])
