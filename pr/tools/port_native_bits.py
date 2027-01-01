"""Carry a mod's changes to SNES bits the remaster keeps natively (data/snes_native_bits.json) into the remaster's own
scripts.

Some SNES event bits are no story flag in the remaster: a battle bit whose rule the remaster runs from a battle script
(FF6's Fanatics' Tower allows magic only through a SysCall), or a bit that is an important item there. A mod's events
that stop setting such a battle bit, or that set or clear such an item bit where vanilla doesn't, change the game in
ways the event binder can't see (the remaster's scene stays, with its own rule or item). This step:

  * battle bits: vanilla's events set the bit and the mod's never do -> the remaster's SysCall becomes a Nop;
  * item bits, per mod instruction that sets or clears one where vanilla's instruction differs:
      - in an NPC event standing where vanilla had a chest the mod dropped (a scripted chest of the mod's), the
        remaster's chest at that spot (port_chests' match) holds the item, and its script first takes away a copy
        the party may already carry (an important item is one of a kind);
      - else in the remaster's script for the same scene: the one showing the first dialogue after the instruction
        (event_translate's dialogue pairing), which gets GetItem / RemoveItem at its start.
  * story conditions: a check of one bit that vanilla's scene has and the mod blanked out (nops in its place), so what it
    guarded always happens. The remaster's own check of it goes too: the Branch around the first dialogue the check
    guarded, or, where it guarded no dialogue, the scripts the data names for the bit (story_bits).
Anything it can't place is logged (the event binder's to handle). tools/event_diff.py lists such changes whole
(state_added / state_removed).
"""
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

import event_translate as T
import ff6snes as F
import port_chests as C
import prdata as P
import pr_script as Sc
import snes_events as E

DATA = Path(__file__).resolve().parents[1] / "data" / "snes_native_bits.json"
KEYS_FILE = "port_native_bits.json"
BATTLE_SCRIPTS = os.path.join(P.VANILLA, "battle_script", "Assets", "GameAssets", "Serial", "Res", "Battle", "BattleScript")


def rules(game="ff6", path=DATA):
    """The game's rules ({} for a game the file has none for; KitDataMissing without the file)."""
    from kit_data import kit_data
    path = Path(kit_data(str(path), "SNES bits the remaster keeps natively"))
    with open(path, encoding="utf-8") as f:
        return json.load(f).get(game, {})


def program(rom_path):
    """Every event instruction reachable from the ROM's entry points (entries kept for scene lookups)."""
    if not rom_path:
        return E.Program(E.load("us")).walk_all()
    import event_diff
    from event_layout import grow_code_ranges

    rom = event_diff.rom_for(rom_path)          # (with the commands the mod added, and its own code in other banks:
    grow_code_ranges(rom)                       #  a walk that stops at the first of either misses what comes after)
    return E.Program(rom).walk_all()


def battle_bits_set(prog):
    return {ins.args["bit"] for ins in prog.code.values() if ins.name == "battle_bit_set"}


def item_changes(van, mod, bits):
    """[(address, bit, on)]: the mod's sets / clears of the bits where vanilla's instruction at that address differs."""
    out = []
    for (off, mode), ins in sorted(mod.code.items()):
        if ins.name not in ("bit_set", "bit_clear") or ins.args["bit"][0] not in bits:
            continue
        v = van.code.get((off, mode))
        if v is not None and v.name == ins.name and v.args == ins.args:
            continue
        out.append((off, ins.args["bit"][0], ins.args["bit"][1]))
    return out


def conditions_gone(van, mod):
    """[(address, bit, value, end)]: vanilla's checks of one bit that the mod blanked out with nops, the rest of the scene
    standing; what they guarded (up to `end`) now runs as if the bit had that value."""
    out = []
    for (off, mode), ins in sorted(van.code.items()):
        if ins.flow != "cond" or len(ins.args.get("bits", ())) != 1 or not ins.targets:
            continue
        gone = [mod.code.get((off + k, mode)) for k in range(ins.size)]
        after, there = van.code.get((off + ins.size, mode)), mod.code.get((off + ins.size, mode))
        if any(i is None or i.name != "nop" for i in gone) or there is None or after is None or there.name != after.name:
            continue
        bit, taken = ins.args["bits"][0]
        out.append((off, bit, int(not taken), ins.targets[0][1]))
    return out


def assume(script, category, index, value, near=None):
    """The script as if the story flag had the value: its checks of it always, or never, jump. near: only the last check
    before that instruction that leads past it (of any flag: category and index None). -> how many checks it was."""
    ms, found = script["Mnemonics"], []
    for i, m in enumerate(ms):
        if m["mnemonic"] != "Branch":
            continue
        ints, words = m["operands"]["iValues"], m["operands"]["sValues"]
        if words[1:3] != ["＝", "imm"] or not words[0].startswith(category or "ScenarioFlag") or index is not None and ints[0] != index or ints[1] not in (0, 1):
            continue
        if near is None or i < near < ints[2]:
            found.append(i)
    for i in found if near is None else found[-1:]:
        ints = ms[i]["operands"]["iValues"]
        op = Sc.op("Jump", i=[ints[2]]) if ints[1] == value else Sc.op("Nop")
        ms[i] = {**op, "label": ms[i].get("label", ""), "type": ms[i].get("type", op.get("type"))}
    return len(found if near is None else found[-1:])


def _load(out, f):
    """The port's copy of a vanilla file when an earlier step wrote one, else vanilla's."""
    rel = os.path.relpath(f, P.VANILLA)
    mine = os.path.join(out, rel)
    return Sc.load_path(mine if os.path.isfile(mine) else f)


def _script_file(name):
    """A field script's vanilla file, or a battle script's (those aren't in pr_script's index)."""
    try:
        return Sc.path(name)
    except KeyError:
        return os.path.join(BATTLE_SCRIPTS, name + ".json")


def _first_plain(ms):
    """The first instruction a hook may divert (no label: not a jump target)."""
    return next((i for i, m in enumerate(ms) if not m.get("label")), None)


def _give(script, label, ops):
    """Run ops at the script's start (once: a second port finds its label)."""
    if any(seg.get("Label") == label for seg in script.get("Segments", [])):
        return True
    at = _first_plain(script["Mnemonics"])
    if at is None:
        return False
    Sc.hook(script, at, label, ops)
    return True


class Scenes:
    """The mod's entry points' scenes, and the remaster scripts their dialogue pairs with."""

    def __init__(self, prog):
        self.prog = prog
        self.scenes = {}
        self.dk, self.ks = T.dialog_keys(), T.key_scripts()

    def reaching(self, off):
        """[(entry, kind, map, detail, scene)] of the entries whose scene runs the instruction at off."""
        out = []
        for entry, kind, m, det in self.prog.entries:
            if (entry, "field") not in self.prog.code:
                continue
            if entry not in self.scenes:
                self.scenes[entry] = T.scene(self.prog, entry)
            sc = self.scenes[entry]
            if any(i.off == off for i in sc):
                out.append((entry, kind, m, det, sc))
        return out

    def script_after(self, scene, off):
        """The remaster script showing the scene's first dialogue at or after off (within the scene's best group)."""
        votes, per = Counter(), {}
        for i in scene:
            d = E.dialog_key(i) if "dlg" in i.args else None
            if not isinstance(d, int):
                continue
            names = {s for k in self.dk.get(d, []) for s in self.ks.get(k, [])}
            per[i.off] = names
            for g in {T.group(s) for s in names}:
                votes[g] += 1
        if not votes:
            return None
        best = min(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        for at in sorted(per):
            names = sorted(s for s in per[at] if T.group(s) == best)
            if at >= off and names:
                return names[0]
        return None


def rule_until(bit, flag, game="ff6", script=None):
    """The remaster's battle script behind battle bit `bit` (data battle_bits), its rule off once the story flag
    (category, index) is set: for a mod whose events clear the bit for good at a point of the story. `script`: the
    mod's copy (vanilla's when None). -> (the script's name, the script)."""
    r = next(r for r in rules(game)["battle_bits"] if r["bit"] == bit)
    script = script or Sc.load_path(_script_file(r["pr_script"]))
    at = next(i for i, m in enumerate(script["Mnemonics"]) if m["mnemonic"] == "SysCall"
              and m["operands"]["sValues"][0] == r["syscall"])
    Sc.hook(script, at, f"battle_rule_{bit}", [Sc.op("Branch", i=[flag[1], 1, at], s=[flag[0], "＝", "imm"])])
    return r["pr_script"], script


def port(rom_path, out, log=print, game="ff6", van_rom=None, scene_checks=True):
    """Stage the remaster's scripts and chests for the mod's native-bit changes; return the SNES triggers handled
    [(SNES map, entry)] (the event binder leaves those alone)."""
    spec = rules(game)
    if not spec:
        return ()
    try:
        van, mod = program(van_rom), program(rom_path)
    except (IndexError, ValueError) as error:
        # an input without event code (a port made from shipped data tables, no ROM): nothing here to carry over
        log(f"events: native bits not ported: the event code can't be read ({error or type(error).__name__})")
        return ()
    out = str(out)
    keys, handled = defaultdict(dict), []
    akeys = C.asset_keys()

    def written(f):
        rel = os.path.relpath(f, P.VANILLA).replace("\\", "/")
        group, path = rel.split("/", 1)
        stem = os.path.splitext(path)[0]
        keys[group][akeys.get((group, stem), stem.split("/")[-2] + "/" + stem.split("/")[-1])] = stem

    # battle bits vanilla sets and the mod never does: the remaster's rule goes too
    van_set, mod_set = battle_bits_set(van), battle_bits_set(mod)
    for r in spec.get("battle_bits", ()):
        if r["bit"] not in van_set or r["bit"] in mod_set:
            continue
        f = _script_file(r["pr_script"])
        script = _load(out, f)
        n = 0
        for i, m in enumerate(script["Mnemonics"]):
            if m["mnemonic"] == "SysCall" and m["operands"]["sValues"][0] == r["syscall"]:
                script["Mnemonics"][i] = Sc.op("Nop", label=m["label"], kind=m["type"])
                n += 1
        if not n:
            log(f"events: battle bit {r['bit']}: {r['pr_script']} has no {r['syscall']} (left to event binding)")
            continue
        Sc.save_path(script, out, f)
        written(f)
        log(f"events: battle bit {r['bit']} never set: {r['what']} off ({r['pr_script']})")

    # story conditions the mod took out: the remaster's scene doesn't ask either
    gone = conditions_gone(van, mod) if scene_checks else []
    if gone and not os.path.exists(T.DIALOG_MAP):
        log(f"events: {len(gone)} checks the mod took out of its scenes stay: no line map here (tools/dialog_map.py)")
        gone = []
    if gone:
        scenes, known = Scenes(van), {int(r["bit"], 16): r for r in spec.get("story_bits", ())}
        for off, bit, value, end in gone:
            done, r = [], known.get(bit)
            if r:
                for name in r["pr_scripts"]:
                    f = _script_file(name)
                    script = _load(out, f)
                    if assume(script, *r["flag"], value):
                        Sc.save_path(script, out, f)
                        written(f)
                        done.append(name)
            else:
                said = [E.dialog_key(i) for *_, sc in scenes.reaching(off)[:1] for i in sc if "dlg" in i.args and off < i.off < end]
                for key in scenes.dk.get(said[0], []) if said else ():
                    for name in sorted(scenes.ks.get(key, ())):
                        f = _script_file(name)
                        script = _load(out, f)
                        at = next((i for i, m in enumerate(script["Mnemonics"]) if m["mnemonic"] == "Msg"
                                   and key in m["operands"]["sValues"]), None)
                        if at is not None and assume(script, None, None, value, near=at):
                            Sc.save_path(script, out, f)
                            written(f)
                            done.append(name)
            log(f"events: the check of bit {bit:03X} at SNES {E.fmt(off)} is gone: " +
                (", ".join(done) if done else "no check of the remaster's found for it (left to event binding)"))

    # item bits: the mod's sets and clears go to the remaster's chest or scene
    items = {int(r["bit"], 16): r for r in spec.get("item_bits", ())}
    changes = item_changes(van, mod, items)
    if changes:
        vc = C.snes_chests(F.Rom(van_rom or E.US_ROM))
        mc = C.snes_chests(F.Rom(rom_path))
        flags = None
        scenes = Scenes(mod)
        for off, bit, on in changes:
            r = items[bit]
            what, item = r["what"], r["item"]
            reach = scenes.reaching(off)
            chest = [(entry, m, det) for entry, kind, m, det, _ in reach
                     if kind == "npc" and (m, det["x"], det["y"]) in vc and (m, det["x"], det["y"]) not in mc]
            if chest and on:
                flags = flags if flags is not None else C.match_flags(vc)
                done = 0
                for entry, m, det in chest:
                    for e in flags.get((m, det["x"], det["y"]), ()):
                        layer = _load(out, e["file"])
                        obj = next(o for g in layer["layers"] for o in g.get("objects", []) if o["id"] == e["obj"])
                        props = {p["name"]: p for p in obj["properties"]}
                        props["content_id"]["value"] = item
                        Sc.save_path(layer, out, e["file"])
                        written(e["file"])
                        name = C.script_name(e["script"]) if e["script"] else None
                        if name:
                            f = Sc.path(name)
                            script = _load(out, f)
                            if _give(script, f"native_bit_{bit:x}_once", [Sc.op("RemoveItem", i=[item, 1])]):
                                Sc.save_path(script, out, f)
                                written(f)
                        done += 1
                    handled.append((m, E.fmt(entry)))
                log(f"events: {what}: the chest at SNES {E.fmt(off)} holds it ({done} remaster chest(s))")
                continue
            placed = set()
            for entry, kind, m, det, sc in reach:
                name = scenes.script_after(sc, off)
                if name is None or name in placed:
                    continue
                f = Sc.path(name)
                script = _load(out, f)
                ops = [Sc.op("GetItem" if on else "RemoveItem", i=[item, 1])]
                if _give(script, f"native_bit_{bit:x}_{'set' if on else 'clear'}", ops):
                    Sc.save_path(script, out, f)
                    written(f)
                    placed.add(name)
            if placed:
                log(f"events: {what} {'given' if on else 'taken'} at SNES {E.fmt(off)}: {', '.join(sorted(placed))}")
            else:
                log(f"events: {what} {'given' if on else 'taken'} at SNES {E.fmt(off)}: no remaster scene found "
                    f"(left to event binding)")
    for group, kv in keys.items():
        path = os.path.join(out, group, "keys", KEYS_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)
    return tuple(handled)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("rom")
    ap.add_argument("out")
    a = ap.parse_args()
    print(port(a.rom, a.out))
