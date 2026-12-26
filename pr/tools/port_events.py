"""a mod's own event fights (the story's scripted battles).

The PR's event scripts start their battles by party (Encount / EncountBoss [party]), parties the
PR made for vanilla's formations (idmap.party_formation). The SNES events call two-formation
packs instead (event command $4D <pack> <background>, the packs at PACK2), and a mod changed which
formations some packs hold: its South Figaro Grunts are Soldiers and a Phalanx, its Balloons
Grenades, Owzer's Still Life three Nightshades. So for each PR event party: vanilla's formation ->
the pack entries holding it -> a mod's formation in the same entry. An entry counts when both ROMs'
event code still calls that pack at the same address ("4D <pack>" anchored), so a pack a mod gave to
something else (and whose event moved to another pack) doesn't drag the PR's event along.

A clean case gets a party of a mod's line-up on the event party's own look and settings
(background, music, battle script, escape: EncounterPorter.party_row; id 7000 + the event's
party), and the event scripts call it. Clean: one a mod formation, every monster in it present at
the start (hidden ones are brought in by the AI or a battle event: per-boss work), the line-up
differs from vanilla's, the fight runs one of the PR's generic battle scripts (GENERIC: no
monster-specific battle event), and it looks like the same fight (a monster in common, one of
vanilla's monsters gone from a mod, or renamed at its slot). a mod also moved monsters: its Doberman
left slot 26 for 113 and a Banshee took 26, so the PR's Doberman fight had faced Banshees. Monster-in-a-box scripts are
port_chests'. Everything else stays the PR's (vanilla line-up, a mod's stats where a mod kept the
monster) and is logged with its reason.
"""
import copy
import json
import os
from collections import Counter, defaultdict

import ff6snes as S
import idmap as M
import port_chests as C
import port_encounters as E
import prdata as P

EVENT_PARTY_BASE = 7000
EVENT_CODE = (0x0A0000, 0x0CE600)
# the PR's battle scripts that handle any monsters (party.script_name: script.csv ids)
GENERIC = {"0", "8010", "8021", "9006", "9026"}   # none, sc_b_0239, sc_b_timer, sc_b_2006, sc_b_2026
BATTLES = ("Encount", "EncountBoss")


def slots(rom, f):
    """Formation f's six slots: (enemy id, present at the start) for slots holding a monster."""
    r = rom.data[E.FORMATIONS + 15 * f:E.FORMATIONS + 15 * f + 15]
    out = []
    for s in range(6):
        e = r[2 + s] | ((r[14] >> s & 1) << 8)
        if e != 0x1FF:
            out.append((e, bool(r[1] >> s & 1)))
    return out


def pack2(rom, p):
    a = rom.data[C.PACK2 + 4 * p: C.PACK2 + 4 * p + 4]
    return (int.from_bytes(a[0:2], "little") & 0x7FFF, int.from_bytes(a[2:4], "little") & 0x7FFF)


def bound_formation(van, mod, pack, vanilla_formation):
    """Resolve a reviewed pack binding by the vanilla formation's position in the pack."""
    matches = {f for old, f in zip(pack2(van, pack), pack2(mod, pack)) if old == vanilla_formation}
    if len(matches) != 1:
        raise ValueError(f"event pack {pack} has no unique replacement for formation {vanilla_formation}")
    return matches.pop()


PACK_READ = bytes([0xBF, 0x00, 0x50, 0xCF])   # LDA $CF5000,X: a read of the event pack table (PACK2)


def code_packs(rom):
    """{address: pack} for the packs the ROM's own code loads by number rather than through event command
    $4D: the mine cart ride's Mag Roaders and Number 128 (EE/3287, EE/32D5, EE/3316: LDA #$0029 : ASL : ASL :
    TAX, then LDA $CF5000,X) and EE/6F49's LDX #$0174 (pack 93). Vanilla and a mod share all four."""
    d, out = rom.data, {}
    i = d.find(PACK_READ)
    while i >= 0:
        for j in range(max(0, i - 24), i):   # EE/3287's LDA is 19 bytes before its read
            if d[j] == 0xA9 and d[j + 2] == 0 and d[j + 3:j + 6] == b"\x0A\x0A\xAA":   # LDA #pack : ASL : ASL : TAX
                out[j] = d[j + 1]
            elif d[j] == 0xA2 and j + 3 == i and not d[j + 1] & 3:                    # LDX #4 * pack
                out[j] = (d[j + 1] | d[j + 2] << 8) >> 2
        i = d.find(PACK_READ, i + 1)
    return out


def anchored_packs(van, mod):
    """Packs both ROMs call at the same address: event code's $4D <pack> (battle) or $4C <pack> (battle with
    no game over: the Lete River, the Imperial Base, Owzer's...; snes_events.py), or code loading a pack by
    number (code_packs: the mine cart ride, whose Mag Roader packs 41 and 144 the port had missed: their
    parties took the masks of a mod's empty formations 111/117/406, side attacks with the party on the tracks)."""
    a, b = van.data, mod.data
    out = set()
    for i in range(*EVENT_CODE):
        if a[i] in (0x4C, 0x4D) and b[i] == a[i] and a[i + 1] == b[i + 1]:
            out.add(a[i + 1])
    cb = code_packs(mod)
    out.update(p for i, p in code_packs(van).items() if cb.get(i) == p)
    return out


def battle_slots(m):
    """The operand indices of a PR battle command that hold parties: Encount picks one of iValues 0-3 at
    random (0 = none; the mine cart's [112, 112, 112, 118], Zozo's [66, 67]); EncountBoss starts iValues[0]
    (1-2 are its background and music)."""
    return range(4) if m.get("mnemonic") == "Encount" else range(1)


def battle_parties(m):
    iv = m["operands"]["iValues"]
    return [iv[k] for k in battle_slots(m) if k < len(iv) and iv[k]]


def preserve_art_layout(new, original, assets):
    """Keep an event's hand-placed cells when a mod changed IDs but kept the same monster pictures."""
    old_ids = [int(original[f"monster{k}"]) for k in range(1, 10) if int(original[f"monster{k}"])]
    new_ids = [int(new[f"monster{k}"]) for k in range(1, 10) if int(new[f"monster{k}"])]
    if not old_ids or any(m not in assets for m in old_ids + new_ids) or \
            Counter(assets[m] for m in old_ids) != Counter(assets[m] for m in new_ids):
        return False
    by_art = defaultdict(list)
    for m in sorted(new_ids):
        by_art[assets[m]].append(m)
    for k in range(1, 10):
        old = int(original[f"monster{k}"])
        new[f"monster{k}"] = str(by_art[assets[old]].pop(0)) if old else "0"
        for suffix in ("_x_position", "_y_position", "_group"):
            new[f"monster{k}{suffix}"] = original[f"monster{k}{suffix}"]
    return True


def event_battles():
    """{party: [script name]} for the battles the PR's map scripts start (every party an Encount may pick:
    before 2026-11-29 only its first, so the second line-up of 16 story fights never took the mod's)."""
    import glob
    out = defaultdict(set)
    for f in glob.glob(os.path.join(P.VANILLA, "map_*", "**", "sc_*.json"), recursive=True):
        for m in json.load(open(f, encoding="utf-8")).get("Mnemonics", []):
            if m.get("mnemonic") in BATTLES:
                for party in battle_parties(m):
                    out[party].add(os.path.basename(f)[:-5])
    return {k: sorted(v) for k, v in out.items()}


def port(van, mod, tables, porter, out_dir, log, bindings=None):
    """Port event fights, with reviewed {PR party: (SNES pack, PR scripts)} bindings for specific calls."""
    mp = tables["monster_party"]
    pf = M.party_formation()
    names_v = [S.decode_name(x).strip() for x in van.table(*S.ENEMY_NAMES)]
    names_b = [S.decode_name(x).strip() for x in mod.table(*S.layout(mod, "enemy_names", S.ENEMY_NAMES))]
    anchors = anchored_packs(van, mod)
    entries = defaultdict(list)                      # vanilla formation -> [(pack, position)]
    for p in range(256):
        for i, f in enumerate(pack2(van, p)):
            entries[f].append((p, i))
    boxes = set(C.miab_scripts())
    battles = event_battles()
    bindings = bindings or {}
    for party, (_, scripts) in bindings.items():
        eligible = set(battles.get(party, ())) - boxes
        if party not in pf or party not in mp.rows or not scripts or not eligible.issuperset(scripts):
            raise ValueError(f"invalid event pack binding for party {party}: {scripts}")
    remap, skipped = {}, {}
    packs_of, looks = {}, {}   # party -> its anchored packs; parties kept only by the look test
    assets = {int(r["id"]): int(r["monster_asset_id"]) for r in P.Table("monster")}

    def take(party, fb, row, scripts, label, note=""):
        bs = slots(mod, fb)
        pid = EVENT_PARTY_BASE + party
        new = porter.party_row(fb, row, pid)
        kept_layout = preserve_art_layout(new, row, assets)
        # escaping as port.port_escape decides it: a monster that can't be run from (SNES byte 19
        # bit 3) makes the party not_escape 2; the PR's special 3 stays
        if new["not_escape"] != "3":
            new["not_escape"] = "2" if any(mod.data[0x0F0000 + 32 * e + 19] & 0x08 for e, _ in bs) else "0"
        mp.rows[pid] = new
        remap[party] = (pid, fb, scripts)
        log(f"  event fight {label} -> the mod's formation {fb}: {', '.join(names_b[e] for e, _ in bs)} "
            f"(party {pid}){' [event layout]' if kept_layout else ''}{note}")

    for party, scripts in sorted(battles.items()):
        scripts = [s for s in scripts if s not in boxes]
        fv, row = pf.get(party), mp.rows.get(party)
        if not scripts or fv is None or row is None:
            continue
        vs = slots(van, fv)
        binding = bindings.get(party)
        if binding:
            pack, scripts = binding
            cands = [bound_formation(van, mod, pack, fv)]
        else:
            packs_of[party] = {p for p, i in entries.get(fv, []) if p in anchors}
            cands = sorted({pack2(mod, p)[i] for p, i in entries.get(fv, []) if p in anchors})
            cands = [f for f in cands if sorted(e for e, _ in slots(mod, f)) != sorted(e for e, _ in vs)]
        if len(cands) > 1:
            cands = [f for f in cands if slots(mod, f)] or cands   # an empty filler entry (formation 0)
        if not cands:
            continue                                  # a mod fights the same line-up here (or no pack)
        why = None
        fb = cands[0] if len(cands) == 1 else None
        bs = slots(mod, fb) if fb is not None else []
        if fb is None:
            why = f"the mod's formations {cands}: more than one"
        elif not bs:
            why = f"the mod's formation {fb} is empty"
        elif not all(present for _, present in bs):
            why = f"the mod's formation {fb} brings monsters in later"
        elif row.get("script_name", "0") not in GENERIC:
            why = f"its own battle script ({row.get('script_name')})"
        elif not binding:
            # A reviewed binding already identifies the fight. Only inferred matches need a name check.
            vnames = {names_v[e] for e, _ in vs}
            bnames = {names_b[e] for e, _ in bs}
            renamed = {names_b[e] for e, _ in vs}
            gone = any(S.blank_enemy(mod, e) for e, _ in vs)   # a mod can't stage vanilla's fight
            if not (vnames & bnames or gone or renamed & bnames):
                why = f"the mod's formation {fb} ({', '.join(sorted(bnames))}) doesn't look like the same fight"
                looks[party] = (fb, row, scripts)
        label = f"party {party} ({', '.join(names_v[e] for e, _ in vs)}; {', '.join(scripts)})"
        if why:
            if binding:
                raise ValueError(f"event pack {pack} for {label}: {why}")
            skipped[label] = why
            continue
        take(party, fb, row, scripts, label, f" bound to pack {pack}" if binding else "")
    # a pack is one fight: an entry kept only by the look test goes with its pack's other entry when that one
    # switched (Narshe's sc_e_0091, pack 38: a mod's Pug in both entries; vanilla's Dark Side + Spectre + Rinns
    # passed, its two Dark Sides (a mod's Europa slot) didn't, so the script picked vanilla's or a mod's fight)
    switched = {p for party in remap for p in packs_of.get(party, ())}
    for party, (fb, row, scripts) in sorted(looks.items()):
        if packs_of.get(party, set()) & switched:
            label = f"party {party} ({', '.join(names_v[e] for e, _ in slots(van, pf[party]))}; {', '.join(scripts)})"
            del skipped[label]
            take(party, fb, row, scripts, label, "; its pack's other fight is the mod's")
    # the event scripts call the new parties
    written = redirect(out_dir, {party: (pid, scripts) for party, (pid, fb, scripts) in remap.items()}, "bnw_events.json")
    log(f"event fights: {len(remap)} fight the mod's formations ({sum(len(v) for v in written.values())} scripts); "
        f"{len(skipped)} keep the PR's line-up:")
    for label, why in sorted(skipped.items()):
        log(f"  kept {label}: {why}")
    return {"monster_party": {pid for pid, _, _ in remap.values()}}


def redirect(out_dir, remap, keys_name):
    """The PR map scripts that start a party (Encount / EncountBoss) start another: remap {party: (new
    party, [script names])}. A script already in out_dir (an earlier step's) is edited there. Writes the
    group's keys file keys_name and returns {group: {asset key: path}} of the scripts written."""
    import pr_script as Sc
    keys = C.asset_keys()
    written = defaultdict(dict)
    by_script = defaultdict(list)
    for party, (pid, scripts) in remap.items():
        for s in scripts:
            by_script[s].append((party, pid))
    for name, pairs in sorted(by_script.items()):
        rel = Sc.rel(name)
        dest = os.path.join(out_dir, *rel.split("/"))
        sc = json.load(open(dest, encoding="utf-8")) if os.path.exists(dest) else copy.deepcopy(Sc.load(name))
        n = 0
        for m in sc.get("Mnemonics", []):
            if m.get("mnemonic") in BATTLES:
                iv = m["operands"]["iValues"]
                for party, pid in pairs:
                    for k in battle_slots(m):
                        if k < len(iv) and iv[k] == party:
                            iv[k] = pid
                            n += 1
        if n:
            Sc.save(sc, out_dir, name)
            group, path = rel.split("/", 1)
            stem = os.path.splitext(path)[0]
            written[group][keys.get((group, stem), stem.split("/")[-2] + "/" + stem.split("/")[-1])] = stem
    for group, kv in written.items():
        kdir = os.path.join(out_dir, group, "keys")
        os.makedirs(kdir, exist_ok=True)
        with open(os.path.join(kdir, keys_name), "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)
    return written


def story_parties(van, mod, called, party_of):
    """({PR party: [the mod's]}, {PR party: the parties it could be}) for the PR's story battles whose event pack holds
    another fight in the mod, monster-in-a-box scripts aside. A mod can hand a boss a new number and leave the event as it
    was: only the pack tells, for the old number is another monster now. Two of the mod's where the pack's two places
    held the same fight in vanilla. called: the packs vanilla's event code calls (two
    packs can hold one formation; one nothing calls counts only where no other does); party_of(the mod's formation,
    vanilla's in the same place of the pack) -> the PR party that fights it, or None."""
    entries = defaultdict(list)
    for p in range(256):
        for i, f in enumerate(pack2(van, p)):
            entries[M.party(f)].append((p, i, f))
    boxes, anchors = set(C.miab_scripts()), anchored_packs(van, mod)
    out, unclear = {}, {}
    for party, scripts in sorted(event_battles().items()):
        if boxes.issuperset(scripts):
            continue
        for packs in (called, anchors, range(256)):
            held = defaultdict(list)                    # pack -> the mod's parties in it
            for p, i, f in entries.get(party, ()):
                if p in packs:
                    now = party_of(pack2(mod, p)[i], f)
                    held[p] += [now] * (now is not None and now not in held[p])
            if held:
                break
        fights = {tuple(x) for x in held.values() if x}
        if len(fights) > 1:
            unclear[party] = sorted(fights)
        elif fights and fights != {(party,)}:
            out[party] = list(fights.pop())
    return out, unclear


def refight(out_dir, folders, parties, keys_name="story_fights.json"):
    """The PR's own battle commands (the ones without a comment: a builder's carry one) start story_parties' parties: in
    every script `folders` and out_dir ship, and in copies in out_dir of the PR's scripts that none of them does (a later
    run takes those back first). -> [relative paths changed]."""
    import glob
    import pr_script as Sc
    boxes, keys, done = set(C.miab_scripts()), C.asset_keys(), []
    for listed in glob.glob(os.path.join(out_dir, "map_*", "keys", keys_name)):
        with open(listed, encoding="utf-8") as fh:
            old = json.load(fh)["values"]
        for stem in old:
            os.remove(os.path.join(os.path.dirname(os.path.dirname(listed)), *stem.split("/")) + ".json")
        os.remove(listed)

    def swap(sc):
        n = 0
        for m in sc.get("Mnemonics", ()):
            if m.get("mnemonic") in BATTLES and not m.get("comment"):
                iv = m["operands"]["iValues"]
                for k in [k for k in battle_slots(m) if k < len(iv) and iv[k] in parties]:
                    iv[k], *more = parties[iv[k]]
                    for k2, party in zip([k2 for k2 in battle_slots(m) if k2 < len(iv) and not iv[k2]], more):
                        iv[k2] = party                  # (an Encount picks one of its parties)
                    m["comment"] = "the mod's battle"
                    n += 1
        return n

    def save(sc, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(sc, ensure_ascii=False, separators=(",", ":")))
    for folder in (*folders, out_dir):
        for f in glob.glob(os.path.join(folder, "map_*", "**", "sc_*.json"), recursive=True):
            if os.path.basename(f)[:-5] in boxes:
                continue
            with open(f, encoding="utf-8") as fh:
                text = fh.read()
            sc = json.loads(text) if '"Encount' in text else {}
            if swap(sc):
                save(sc, f)
                done.append(os.path.relpath(f, folder).replace(os.sep, "/"))
    battles, written = event_battles(), defaultdict(dict)
    for name in sorted({s for party in parties for s in battles.get(party, ())} - boxes):
        for f in Sc.all_paths(name):
            rel = os.path.relpath(f, P.VANILLA).replace(os.sep, "/")
            sc = Sc.load_path(f)
            if any(os.path.exists(os.path.join(d, *rel.split("/"))) for d in (*folders, out_dir)) or not swap(sc):
                continue
            save(sc, os.path.join(out_dir, *rel.split("/")))
            done.append(rel)
            group, path = rel.split("/", 1)
            stem = os.path.splitext(path)[0]
            written[group][keys.get((group, stem), "/".join(stem.split("/")[-2:]))] = stem
    for group, kv in written.items():
        os.makedirs(os.path.join(out_dir, group, "keys"), exist_ok=True)
        with open(os.path.join(out_dir, group, "keys", keys_name), "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)
    return done
