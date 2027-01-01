"""Message boxes a mod's scenes have and the remaster's don't, and the other way round (FF VI).

dialog_place.Placement.boxes() finds them: a turn of the mod's dialogue no line of the PR says ("That would be our hope."),
and a PR line whose dialogue the mod says whole in the lines around it ("Return to the castle and pass the word along.").

    add, hide = place.boxes(captions, lines, reused, keep)
    hide = dialog_boxes.port(out_dir, add, hide)              # the scripts; hide without what must stay
    texts = dialog_boxes.texts(captions, add, place.named)    # {key: [speaker, page]} for the plugin

port() puts a Msg for each added box beside its line's, in every script that shows the line (field scripts only). What shows
is the plugin's to say (PrKit/Ff6/StoryBoxes.cs): the added boxes of the script and language the player has on, and none of
the lines to hide; with the game's own text on, the scenes are the PR's again. A box is never put between a question and
its choices, and a question with choices is never hidden.
"""
import copy
import json
import os
import re

import dialog_place as DP
import port_chests as C
import pr_script as S
import prdata as P

ANSWERS = "dialog_answers.json"     # the same for the questions name_answers() changed
KEYS = "dialog_boxes.json"     # the asset list of the scripts changed here, a file per map folder
FILE = "story_boxes.json"      # in the port's folder: the added boxes that show and the lines that don't (StoryBoxes.Load)


def key(dialogue, turn):
    """The message key of an added box (StoryBoxes.cs knows them by the prefix)."""
    return f"BOX_{dialogue:04X}_{turn:02d}"


def texts(captions, add, named=None):
    """{key: [speaker, page]} of the added boxes, in the words of one of the mod's scripts. named: Placement.named, who
    says the ones whose caption doesn't tell."""
    out = {}
    for _, _, d, j in add:
        bt = DP.turns(captions.get(d, ""))
        page = DP.convert(bt[j]) if j < len(bt) else None
        if page:
            out[key(d, j)] = [DP.speaker_name(bt[j]) or (named or {}).get((d, j), ""), page]
    return out


BY_THE_ENGINE = {*range(12), *range(2949, 2961)}      # the opening's and the chests' lines, whose scenes no map leads to


def heard(data):
    """The dialogues a ROM's scenes show: those of the event code its maps lead to (snes_events.Program), what the engine
    starts itself, and every line of the battle events. A ROM whose events aren't read whole (commands nobody knows): what its
    event code (banks CA to CC, commands 48 and 4B) may name, a few too many and none too few."""
    battle = set(range(DP.M.BATTLE, DP.M.SPEECH + len(DP.M.corrections()["speech"])))
    if len(data) >= 0x300000:
        import event_diff
        import event_layout
        import snes_events as E
        rom = event_diff.rom_for("rom", data=bytes(data))
        event_layout.grow_code_ranges(rom)
        prog = E.Program(rom).walk_all()
        if sum(prog.unknown.values()) < 10:
            return {i.args["dlg"] & 0x1FFF for i in prog.code.values() if "dlg" in i.args} | BY_THE_ENGINE | battle
    at, end = 0x0A0000, 0x0CE600
    return {(data[i + 1] | data[i + 2] << 8) & 0x3FFF for i in range(at, end) if data[i] in (0x48, 0x4B)} | battle


def _code(data):
    import event_diff
    import event_layout
    import snes_events as E
    rom = event_diff.rom_for("rom", data=bytes(data))
    event_layout.grow_code_ranges(rom)
    return E.Program(rom).walk_all().code


def _orders(data):
    """{dialogue: the dialogues a script of the ROM shows right before it}, into and out of the scripts it calls: also those
    it calls for one character of the party (a switch goes on after its case)."""
    code, out = _code(data), {}
    for (off, _), first in code.items():
        if "dlg" not in first.args:
            continue
        ways = [(off + first.size, first.next_mode, ())]
        for _ in range(400):
            if not ways:
                break
            at, mode, back = ways.pop()
            i = code.get((at, mode)) or code.get((at, "field"))
            if i is None or i.flow == "choice":
                continue
            if "dlg" in i.args:
                out.setdefault(i.args["dlg"] & 0x1FFF, set()).add(first.args["dlg"] & 0x1FFF)
                continue
            if i.flow == "end":
                if back:
                    ways.append((*back[-1], back[:-1]))
                continue
            at, mode = at + i.size, i.next_mode
            if i.name == "switch" and len(back) < 4:
                ways += [(to, "field", (*back, (at, mode))) for _, to in i.args["cases"]]
            if i.name == "call" and len(back) < 4:
                back = (*back, (at, mode))
                at, mode = i.args["event"], "field"
            ways.append((at, mode, back))
    return out


IN_PARTY = 0x1A0        # the case word's bits, a character each (after case_party: who is in the party)


def party_only(data):
    """{dialogue: the character (the SNES's number)} of the messages a ROM's events show in one place alone, a script of their
    own that runs when the character is in the party (a switch's case), or a few lines passed over when they aren't."""
    code = _code(data)
    shown, jumps, before = {}, {}, {off + i.size: i for (off, _), i in code.items()}

    def by_party(off, unknown=True):
        """Whether the switch there asks who is in the party: the last load of the case word before it in its script, or
        its caller's, which is taken for that (a comparison of a counter, the leader or the roster is another question)."""
        i = before.get(off)
        while i is not None and i.flow != "end":
            if i.name == "word_cmp" or i.name.startswith("case_"):
                return i.name in ("case_party", "case_active_party")
            i = before.get(i.off)
        return unknown
    for (off, _), i in code.items():
        if "dlg" in i.args:
            shown.setdefault(i.args["dlg"] & 0x1FFF, set()).add(off)
        for to in {t for _, t in i.targets} | ({i.args["event"]} if i.name == "call" else set()):
            jumps.setdefault(to, set()).add(off)
    out = {}
    for (off, _), i in code.items():
        for who, at in i.args["cases"] if i.name == "switch" else ():
            if who >= 14 or jumps.get(at) != {off} or not by_party(off):
                continue
            mode = "field"
            for _ in range(200):
                step = code.get((at, mode)) or code.get((at, "field"))
                if step is None or step.flow == "end" or step.flow == "choice":
                    break
                if "dlg" in step.args and shown[step.args["dlg"] & 0x1FFF] == {at}:
                    out[step.args["dlg"] & 0x1FFF] = who
                at, mode = at + step.size, step.next_mode
    for (off, _), i in code.items():
        test = i.args.get("bits", ())
        if i.name != "if" or len(test) != 1 or not off < i.args["event"] <= off + 0x100:
            continue
        (bit, on), end = test[0], i.args["event"]
        if on or not IN_PARTY <= bit < IN_PARTY + 14 or not by_party(off, unknown=False) or \
                any(off + i.size < to < end and not off < at < end for to, at_all in jumps.items() for at in at_all):
            continue
        for d, places in shown.items():
            if all(off < at < end for at in places):
                out[d] = bit - IN_PARTY
    return out


def either_or(van, mod):
    """{(one dialogue, another)} a script of the unmodified game shows right after one another, and the mod's only one of: its
    script asks something first, and each answer begins with one of them ("Black market? I have no idea..." is what the man
    says after he has sold his goods, no longer before he offers them)."""
    was, now, code = _orders(van), _orders(mod), _code(mod)

    def first(at, mode="field"):
        for _ in range(12):
            i = code.get((at, mode)) or code.get((at, "field"))
            if i is None or i.flow in ("end", "choice") or i.targets or i.name in ("call", "switch"):
                return None
            if "dlg" in i.args:
                return i.args["dlg"] & 0x1FFF
            at, mode = at + i.size, i.next_mode
        return None
    out = set()
    for (off, _), i in code.items():
        if i.name == "if":
            a, b = first(off + i.size, i.next_mode), first(i.args["event"])
            out |= {(x, y) for x, y in ((a, b), (b, a)) if None not in (x, y) and x != y and x in was.get(y, ()) and x not in now.get(y, ())}
    return out


def inserted(van, mod):
    """{dialogue: the one before it} of the messages a mod put into a scene: its script shows one right after another, and no
    script of the unmodified game shows that one after any the mod's still does."""
    was, now = _orders(van), _orders(mod)
    return {d: min(before) for d, before in now.items() if not before & was.get(d, set())}


def replaced(van, mod):
    """{(the dialogue before, the unmodified game's): the mod's} where a mod's script says a message it put there (inserted)
    in the place of another: both stand between the same two."""
    was, now = _orders(van), _orders(mod)
    return _stand_ins(was, now)


def _stand_ins(was, now):
    after, out = {}, {}
    for d, before in was.items():
        for b in before:
            after.setdefault(b, set()).add(d)
    for new, before in now.items():
        if before & was.get(new, set()):
            continue
        ends = {q for q, b in now.items() if new in b}
        for p in before:
            old = [o for o in after.get(p, ()) if o != new and after.get(o, set()) & ends and p not in now.get(o, set()) - {o}]
            if len(old) == 1:
                out[p, old[0]] = new
    return out


def _said(m):
    """The line a Msg shows, else None."""
    values = (m.get("operands") or {}).get("sValues") or [None]
    return values[0] if m["mnemonic"] == "Msg" else None


def _next(ms, n):
    """The instruction the game goes on with after ms[n], past labels and jumps (a Jump [t] goes on at t + 1)."""
    for _ in range(16):
        n += 1
        if n >= len(ms):
            return None
        if ms[n]["mnemonic"] == "Jump":
            n = ms[n]["operands"]["iValues"][0]
        elif ms[n]["mnemonic"] != "Nop":
            return ms[n]
    return None


def questions():
    """{a line of the remaster's that its scene asks a choice with: the line right before it}."""
    out = {}
    for rel in S._script_files():
        with open(os.path.join(P.VANILLA, rel), encoding="utf-8") as f:
            raw = f.read()
        if '"Select"' not in raw:
            continue
        ms = json.loads(raw)["Mnemonics"]
        for n, m in enumerate(ms):
            k, b = _said(m), _next(ms, n)
            if k and b is not None and _said(b) and _said(b) != k:
                a = next(i for i in range(len(ms)) if ms[i] is b)
                c = _next(ms, a)
                if c is not None and c["mnemonic"] == "Select":
                    out.setdefault(_said(b), k)
    return out


def _unasked(ms, n, places, told=None):
    """The boxes of a menu the scene brings up without a line before it (the unmodified game's question there is its two
    answers alone): the mod's question. told: {key: text} of the lines and boxes; a line before it that says something else
    (the page of a diary, then "Keep reading?") is no question of the mod's either."""
    if ms[n]["mnemonic"] != "Select":
        return []
    boxes = [b for k in (ms[n].get("operands") or {}).get("sValues") or [] for b in places.get(k, {}).get("before", [])]
    for m in reversed(ms[max(0, n - 8):n] if boxes else []):
        if m["mnemonic"] == "Msg":
            line = _flat((told or {}).get(_said(m)))
            return [b for b in boxes if line and _flat(told.get(b)) not in line]
        if m["mnemonic"] in ("Exit", "Jump", "Branch", "Select", "Return"):
            break
    return boxes


def _flat(text):
    return " ".join(re.findall(r"\w+", re.sub(r"<[^>]*>|\\n", " ", " ".join(text) if isinstance(text, (list, tuple)) else text or "").lower()))


def insert(sc, places, told=None, only=None):
    """The boxes of one script: places {PR key: {"before": [key...], "after": [key...]}} -> the keys put in, and the
    ones that would come between a question and its choices. only: {box key: character}, a box that comes up with them in the
    party alone (party_only)."""
    ms, done, left, last = sc["Mnemonics"], [], [], None
    for n in range(len(ms)):
        asks = _unasked(ms, n, places, told)
        if asks:
            at = S.append(sc, f"boxes_{n}", [S.op("Msg", s=[k]) for k in asks] + [{**copy.deepcopy(ms[n]), "label": ""}, S.op("Jump", i=[n])])
            ms[n] = S.op("Jump", i=[at], label=ms[n]["label"], kind=ms[n].get("type", 1))
            done += asks
            continue
        again, last = last, _said(ms[n])        # (a scene may show one line twice running: its boxes come once)
        want = places.get(last) if last != again else None
        if not want:
            continue
        after = want.get("after", [])
        follow = _next(ms, n)
        if after and follow is not None and follow["mnemonic"] == "Select":
            left += after
            after = []
        before = want.get("before", [])
        if before and again and "_c_" in last:      # (the question's words before answers shown as lines: the line before may say them)
            before = [b for b in before if not (told and _flat(told.get(b)) in _flat(told.get(again)))]
        if not before and not after:
            continue
        line = copy.deepcopy(ms[n])
        line["label"] = ""

        def box(k):
            m = copy.deepcopy(line)          # shown as its neighbour is (the pace of a scene that goes on by itself)
            m["operands"]["sValues"][0] = k
            who = (only or {}).get(k)
            return [m] if who is None else [S.op("BranchByCharacter", i=[who + 1, 1, 0, f"@without_{k}"]), m, S.label(f"without_{k}")]
        block = [m for k in before for m in box(k)] + [line] + [m for k in after for m in box(k)] + [S.op("Jump", i=[n])]
        at = S.append(sc, f"boxes_{n}", block)
        ms[n] = S.op("Jump", i=[at], label=ms[n]["label"], kind=ms[n].get("type", 1))
        done += before + after
    return done, left


def part(sc, pairs):
    """The lines of one script the mod says one or the other of: pairs {(a line, the one after it)} (Placement.parted). Where one
    question alone stands between the two, it is asked before the first as well, which is said only where the second won't
    be. Returns the first lines changed."""
    ms, done = sc["Mnemonics"], []
    for n in range(len(ms)):
        k, asks, after = _said(ms[n]), [], None
        for m in ms[n + 1:n + 6] if k and any(k == a for a, _ in pairs) else ():
            if m["mnemonic"] == "Msg":
                after = _said(m)
                break
            if m["mnemonic"] == "Branch" and m["operands"]["sValues"][0] != "MessageSelection":
                asks.append(m)
            elif m["mnemonic"] != "Nop" or m.get("label"):       # (something happens between them, or a way from elsewhere)
                asks = []
                break
        if (k, after) not in pairs or len(asks) != 1:
            continue
        ask, line = copy.deepcopy(asks[0]), copy.deepcopy(ms[n])
        ask["label"] = line["label"] = ""
        ask["operands"]["iValues"][2] = "@said"
        at = S.append(sc, f"parted_{n}", [ask, S.op("Jump", i=[n]), S.label("said"), line, S.op("Jump", i=[n])])
        ms[n] = S.op("Jump", i=[at], label=ms[n]["label"], kind=ms[n].get("type", 1))
        done.append(k)
    return done


def named_answers(sc, lines, said):
    """The questions of one script the remaster asks with its own Yes / No window, though the mod's answers are others
    ("Geshtal" / "Gestahl", "Stay" / "Jump"): the menu lists the mod's then, in the SNES's order. lines: {PR key: [page]}, the
    mod's; said: the remaster's own messages. Returns the questions changed."""
    ms, done, q = sc["Mnemonics"], [], None
    for n, m in enumerate(ms):
        q = _said(m) or q
        if m["mnemonic"] != "Select" or any(m["operands"]["sValues"]) or not q:
            continue
        stem = "_".join(q.split("_")[:3])
        ks = [f"{stem}_c_01", f"{stem}_c_02"]
        words = ["".join(lines[k]).strip("()\". ").lower() if lines.get(k) else None for k in ks]
        if None in words or set(words) <= {"yes", "no"} or f"{stem}_c_03" in said:
            continue
        m["operands"]["sValues"][:2] = ks
        m["operands"]["iValues"][:3] = [0, 0, 0]
        if re.match(r"\W*no\b", said[ks[0]].lower()):       # (the window's first answer is Yes: here the SNES lists No first)
            for b in ms[n + 1:]:
                if b["mnemonic"] == "Select":
                    break
                if b["mnemonic"] == "Branch" and b["operands"]["sValues"][0] == "MessageSelection" and b["operands"]["iValues"][1] in (0, 1):
                    b["operands"]["iValues"][1] ^= 1
        done.append(q)
    return done


def _register(out_dir, registered, name):
    """The asset list of the scripts one step changed, a file per map folder."""
    for group, kv in registered.items():
        folder = os.path.join(out_dir, group, "keys")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)


def name_answers(out_dir, lines, log=print):
    """named_answers() for every script of the port (its own copy where an earlier step wrote one)."""
    said, akeys, registered, done = P.messages("story_mes"), C.asset_keys(), {}, []
    for rel in S._script_files():
        f = os.path.join(P.VANILLA, rel)
        mine = os.path.join(out_dir, rel)
        with open(mine if os.path.exists(mine) else f, encoding="utf-8") as fh:
            raw = fh.read()
        if '"Select"' not in raw:
            continue
        sc = json.loads(raw)
        put = named_answers(sc, lines, said)
        if not put:
            continue
        done += put
        S.save_path(sc, out_dir, f)
        group, value = rel.replace("\\", "/").split("/", 1)
        value = os.path.splitext(value)[0]
        registered.setdefault(group, {})[akeys[group, value]] = value
    _register(out_dir, registered, ANSWERS)
    log(f"dialogue answers: {len(done)} questions of the remaster's Yes / No window take the mod's own" + (f" ({', '.join(sorted(set(done)))})" if done else ""))
    return done


def port(out_dir, add, hide, log=print, told=None, only=None, parted=()):
    """Puts the boxes into the port's scripts (its own copy where an earlier step wrote one); returns the lines the
    plugin may hide. told: {key: text} of the lines and the boxes (_unasked). only: {dialogue: character} of the
    messages said with them in the party alone (party_only). parted: the lines said one or the other of (part). Call it after everything else that changes scripts."""
    places, only = {}, {key(d, j): only[d] for _, _, d, j in add if d in (only or {})}
    for k, side, d, j in add:
        boxes = places.setdefault(k, {}).setdefault(side, [])
        if key(d, j) not in boxes:
            boxes.append(key(d, j))
    want, hide, split = set(places) | set(hide) | {a for a, _ in parted}, set(hide), []
    akeys, registered = C.asset_keys(), {}
    done, left, files, seen = set(), set(), 0, set()
    for rel in S._script_files():
        f = os.path.join(P.VANILLA, rel)
        mine = os.path.join(out_dir, rel)
        with open(mine if os.path.exists(mine) else f, encoding="utf-8") as fh:
            raw = fh.read()
        if not any(k in raw for k in want):
            continue
        sc = json.loads(raw)
        ms = sc["Mnemonics"]
        for n, m in enumerate(ms):
            k = _said(m)
            if k in hide:
                follow = _next(ms, n)
                if follow is not None and follow["mnemonic"] == "Select":
                    hide.discard(k)
            if k in want:
                seen.add(k)
        cut = part(sc, {tuple(p) for p in parted})
        split += cut
        put, kept = insert(sc, places, told, only)
        done |= set(put)
        left |= set(kept)
        if not put and not cut:
            continue
        S.save_path(sc, out_dir, f)
        group, value = rel.replace("\\", "/").split("/", 1)
        value = os.path.splitext(value)[0]
        registered.setdefault(group, {})[akeys[group, value]] = value
        files += 1
    _register(out_dir, registered, KEYS)
    # an NPC that says its line from its map entity, not a script (a choice's options are no line: its question is there)
    unsaid = sorted(k for k in set(places) - seen if k.split("_")[-2] != "c")
    log(f"dialogue boxes: {len(done)} added in {files} scripts, {len(hide & seen)} of the remaster's hidden" +
        (f"; {len(left - done)} not put between a question and its choices" if left - done else "") +
        (f"; no script says {', '.join(unsaid)}" if unsaid else "") +
        (f"; said only where the next line isn't: {', '.join(sorted(set(split)))}" if split else ""))
    return sorted(hide & seen)
