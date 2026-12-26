"""What the game's events do at its doors, for the door index (room_doors.py build reads this from the ROM; what it finds
goes into the index, so nothing here runs on a player's PC).

An event on a door's tile runs before the door does, and may take the party somewhere else by the story: a house of a
town that is one map for both worlds leads to the World of Ruin's town once the world is ruined. A mod that sends the
door elsewhere leaves that event alone, so its door leads elsewhere only while the event lets it.

  cases(rom, map, spot)     what the event there does, as [(conditions, where it leads)], the first that holds wins
  versions(maps, ...)       SNES maps that are one PR room (a place before and after something happened)
"""
import json
import os

import snes_maps as SM

HERE = os.path.dirname(os.path.abspath(__file__))
FLAGS_FILE = os.path.join(HERE, "..", "data", "snes_event_maps.json")
BRANCH, LOADS, RETURN = 0xC0, (0x6A, 0x6B), 0xFE
FILE = SM.EVENT_CODE & 0x3FFFFF      # where the event code is in the ROM file
BESIDE = 2                  # cells between a door, or the spot one lands on, and the event waiting there
RUIN = 0x0A4                # the event bit of the World of Ruin
DOOR, SCENE = "door", "scene"


def pr_flags(ties):
    """{SNES event bit: (PR category, index)}: the event tables' ties and the overrides file's "door_flags"."""
    with open(FLAGS_FILE, encoding="utf-8") as f:
        out = {int(b, 16): tuple(v[:2]) for b, v in json.load(f)["flags"].items()}
    out.update({int(b, 16): tuple(v) for b, v in ties.items() if not b.startswith("_")})
    return out


def read(rom, at, held=(), depth=0):
    """An event's first decision: [([(bit, value)], where)] in order, where = (map, x, y), DOOR (the event ends and the
    door does its work) or SCENE (something else, which this doesn't follow)."""
    out = []
    while depth < 8:
        if rom[at] == BRANCH:
            word, to = rom[at + 1] | rom[at + 2] << 8, FILE + int.from_bytes(rom[at + 3:at + 6], "little")
            out += read(rom, to, held + ((word & 0x7FFF, word >> 15),), depth + 1)
            at += 6
            continue
        if rom[at] in LOADS:
            return out + [(list(held), ((rom[at + 1] | rom[at + 2] << 8) & 0x1FF, rom[at + 3], rom[at + 4]))]
        return out + [(list(held), DOOR if rom[at] == RETURN else SCENE)]
    return out


def event_at(rom, m, spot):
    """The place in the ROM file of the event on a map's tile, or None."""
    return next((t["event"] & 0x3FFFFF for t in SM.event_tiles(rom, m) if (t["x"], t["y"]) == tuple(spot)), None)


def cases(rom, m, spot):
    """The event's decisions down to the last that leads to a map, [] for none."""
    at = event_at(rom, m, spot)
    found = read(rom, at) if at is not None else []
    last = max((k for k, (_, to) in enumerate(found) if isinstance(to, tuple)), default=-1)
    return found[:last + 1]


def scene_of(rom, m, e, worlds):
    """Whose the scene of a PR door that has one is, by where the game's event waits: "door" (by the entrance), "arrival"
    (where one lands, whichever door leads there), or None: the PR's own."""
    def near(where, x, y, scenes=False):
        return min([abs(t["x"] - x) + abs(t["y"] - y) for t in SM.event_tiles(rom, where)
                    if not scenes or any(to == SCENE for _, to in read(rom, t["event"] & 0x3FFFFF))] + [99])
    here = near(m, *e["tiles"][0])
    if here and e["dest"] not in worlds and near(e["dest"], e["dest_x"], e["dest_y"], True) <= BESIDE:
        return "arrival"
    return "door" if here <= BESIDE else None


def with_flags(found, flags):
    """cases() on the PR's flags, for the index: [[[[category, index, value]], [map, x, y] or None: the door]]; and the
    bits no PR flag is known for (their cases are left out)."""
    out, unknown = [], set()
    for held, to in found:
        missing = {b for b, _ in held if b not in flags}
        unknown |= missing
        if not missing:
            out.append([[[*flags[b], v] for b, v in held], list(to) if isinstance(to, tuple) else None])
    return out, unknown


def versions(shared, worlds, rules, flags):
    """The groups of SNES maps that are the same PR rooms: [{"maps": [...], "now": [[conditions, map]]}]. now: which of
    them the party is in when it came by none of their doors (a scene, the world map): the first of the room's maps
    whose conditions hold. shared: sets of maps that share a PR door. worlds: {map: world labels}. rules: the overrides
    file's "story_versions"."""
    groups = []
    for s in shared:
        joined = [g for g in groups if g & s]
        groups = [g for g in groups if not g & s] + [set(s).union(*joined)]
    out = []
    for g in sorted(groups, key=min):
        ruin = [m for m in sorted(g) if set(worlds.get(m) or ()) == {"WoR"}]
        if set(ruin) == g:
            ruin = []                                 # all of one world: the story decides
        now = [[[[*flags[RUIN], 1]], m] for m in ruin]
        told = [r for r in rules if set(r["maps"]) <= g]
        now += [[[[*flags[int(b, 16)], 1]], m] for r in told for b, m in r.get("by", ())]
        now += [[[], r["else"]] for r in told]
        now += [[[], m] for m in sorted(g) if not any(m == k for _, k in now)]
        out.append({"maps": sorted(g), "now": now})
    return out
