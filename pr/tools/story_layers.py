"""Story-state fixtures for headless tests: which story flags make a room's load script show an NPC.

A PR room's load script (sc_map_*.json) picks the room's NPC layers with `SetEntities <layer>` behind
`Branch` tests on story flags (ScenarioFlag1-4, TreasureFlag1-4, map/area variables) and
`BranchByCharacter` party tests, and hides NPCs with puppet `Hide`s behind more tests (one mod's
build: "shown_5015" guards). An NPC on a story layer (ev_e_0063: "before the wine") or hidden until a
flag is set is only there to talk to when the flags say so, so a test from a New Game state can't reach
it. This walks the script symbolically from its Main entry (room_layouts.walk), keeps
the ways that end with the layer added and the entity not hidden, and returns the smallest set of flag
values and party members such a way needs (a flag both values of which work is left out). Layers stack
(Map_20071_23 adds ev_e_0044 on top of ev_e_0038).

The harness side is the kit's `story` command (plugin/PrKit/Ff6/HarnessStory.cs): `story flags
ScenarioFlag1:55=1 ...` sets them (remembering the values before), `story undo` puts those back, `story
join 5` adds a party member, `story leave 1` sends one away. A test sets the flags, warps into the room (its load script runs again)
and triggers the NPC.

The walk itself, and what Branch means: tools/room_layouts.py.

  .venv/Scripts/python tools/story_layers.py ROOM LAYER [ENTITY] [--mod DIR]   e.g. Map_20071_23 ev_e_0063
  .venv/Scripts/python tools/story_layers.py ROOM --all [--mod DIR]            every layer of the room's script
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prdata as P  # noqa: E402
from room_layouts import DEFAULT_LAYER, MENU, RESET_AT_LOAD, operands, walk  # noqa: E402


def _room_dirs(room, mod_root=None):
    """The room's folders, the mod's first (its build may have changed the load script)."""
    group = "map_" + room.split("_")[1]
    for root in ([mod_root] if mod_root else []) + [P.VANILLA]:
        for d in glob.glob(os.path.join(root, group, "**", room), recursive=True):
            if os.path.isdir(d):
                yield d


def map_script(room, mod_root=None):
    """The room's load script as the game gets it: the mod's copy when it has one, else vanilla's."""
    want = ("sc_map_" + room[4:]).lower() + ".json"
    for d in _room_dirs(room, mod_root):
        for f in os.listdir(d):
            if f.lower() == want:
                return json.load(open(os.path.join(d, f), encoding="utf-8")), os.path.join(d, f)
    return None, None


def solve(script, layer=None, entity=None):
    """The smallest assumptions (flags, party) under which the load script adds `layer` and leaves
    `entity` shown, or None if no way does. A flag is dropped when every value of it and of the flags
    dropped before still works, with the rest fixed and no other assumption needed."""
    ways = walk(script, layer, entity)
    if not ways:
        return None
    best = None
    for w in sorted(ways, key=lambda w: len(w["flags"]) + len(w["party"]))[:8]:
        flags, dropped = dict(w["flags"]), set()
        for k in sorted(flags):
            rest = {kk: vv for kk, vv in flags.items() if kk != k}
            free = dropped | {k}
            every = walk(script, layer, entity, fixed=rest, limit=256, fails=True)
            if every and all(x["ok"] and set(x["flags"]) <= free and set(x["party"].items()) <= set(w["party"].items())
                             for x in every):
                flags, dropped = rest, free
        cand = {"flags": flags, "party": dict(w["party"])}
        if best is None or len(cand["flags"]) + len(cand["party"]) < len(best["flags"]) + len(best["party"]):
            best = cand
    best["ways"] = len(ways)
    return best


def layer_state(room, layer=None, entity=None, mod_root=None):
    """solve() on the room's load script (the mod's copy first); None when the script never adds the
    layer / always hides the entity, or the room has no script."""
    script, f = map_script(room, mod_root)
    if script is None:
        # no load script: the default layer's NPCs are simply there, no other layer ever is
        return {"flags": {}, "party": {}, "ways": 1, "script": None} if layer in (None, DEFAULT_LAYER) else None
    st = solve(script, layer, entity)
    if st is not None:
        st["script"] = f
    return st


def harness_args(state):
    """`story flags ...` / `story join ...` commands for the kit harness (plugin/PrKit/Ff6/HarnessStory.cs)."""
    out = []
    flags = [f"{c}:{i}={v}" for (c, i), v in sorted(state["flags"].items()) if not c.startswith(RESET_AT_LOAD) and c != MENU]
    if flags:
        out.append("story flags " + " ".join(flags))
    joins = [str(c) for c, present in sorted(state["party"].items()) if present]
    if joins:
        out.append("story join " + " ".join(joins))
    leaves = [str(c) for c, present in sorted(state["party"].items()) if not present]
    if leaves:
        out.append("story leave " + " ".join(leaves))
    return out


def unsettable(state):
    """What a test can't arrange: a map-local variable the room's script reads (0 at every load)."""
    return [f"{c}:{i}={v}" for (c, i), v in state["flags"].items() if c.startswith(RESET_AT_LOAD)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("room")
    ap.add_argument("layer", nargs="?")
    ap.add_argument("entity", nargs="?", type=int)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--mod", help="a mod's Magicite folder (its load scripts win)")
    a = ap.parse_args()
    script, f = map_script(a.room, a.mod)
    if script is None:
        sys.exit(f"no load script for {a.room}")
    layers = [a.layer] if a.layer and not a.all else sorted({
        operands(m)[1][0] for m in script.get("Mnemonics") or [] if m.get("mnemonic") == "SetEntities"})
    print(f"{a.room}: {f}")
    for layer in layers:
        st = solve(script, layer, a.entity)
        if st is None:
            print(f"  {layer}: never")
            continue
        print(f"  {layer}{'' if a.entity is None else f' entity {a.entity}'}: {'; '.join(harness_args(st)) or '(always)'}"
              + (f"  [can't set: {', '.join(unsettable(st))}]" if unsettable(st) else "") + f"  ({st['ways']} ways)")


if __name__ == "__main__":
    main()
