"""One of FINAL FANTASY VI's own scenes, played by other people and with other lines: its script changed in place.

    import scene_recast as R
    R.people(script, {4: 5, 6: 15})            # Edgar for Shadow, Banon for Sabin (status ids), wherever it names them
    R.lines(script, ["E0163_00_363_a_05"], ["MY_KEY_1", "MY_KEY_2"])     # what is said in place of these lines
    R.drop(script, 12, 14)                     # an instruction does nothing any more
    R.missing_poses(script, 15)                # what the scene asks of a sprite that doesn't have it

The staging stays the remaster's: its rooms, its camera, its timing. Every instruction keeps its place, so whatever goes
by the script's instruction numbers (a cut, a hook, another change of the scene) finds them where they were; a line more
than the scene had goes in a block of its own at the end (pr_script.hook).

Whom an instruction names: a puppet by his status id made negative (-1001 and on are the party's places, positive ones
the room's people), the rest by the id itself, a SysCall by his name.
"""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pr_script as S  # noqa: E402

# the names the game's SysCalls know the characters by (status ids 1-14; the guest Banon)
NAMES = {1: "ティナ", 2: "ロック", 3: "カイエン", 4: "シャドウ", 5: "エドガー", 6: "マッシュ", 7: "セリス", 8: "ストラゴス",
         9: "リルム", 10: "セッツァー", 11: "モグ", 12: "ガウ", 13: "ゴゴ", 14: "ウーマロ", 15: "バナン"}
# the operands that hold a status id, by instruction
WHO = {"BranchByCharacter": (0,), "BranchByLeader": (0,), "OrganizePartySlot": (1, 2, 3, 4), "RecoveryHP": (4,),
       "RecoveryMP": (4,), "RemoveCondition": (1,), "AddCondition": (1,)}
PUPPETS = {"SetPuppet": (1,), "HideMob": (0,), "RideVehicleNPC": (1,), "Orient": (0,)}
# instructions a puppet runs that play one of his sprite's animations
PLAYS = ("CueAnim", "PlayAnim", "Lerp", "Move", "MoveTo", "Route")


def nop(m):
    return S.op("Nop", label=m.get("label", ""), kind=m.get("type", 1))


def drop(script, *places):
    """The instructions at these places do nothing any more."""
    for k in places:
        script["Mnemonics"][k] = nop(script["Mnemonics"][k])


def people(script, who, only=None):
    """Everyone in `who` ({status id: the one who plays him}) changes places with nobody: his puppets, the questions whether
    he is there, his joining, leaving, healing are the other's. `only`: a range of instructions. -> how many changed."""
    names, n = {NAMES[a]: NAMES[b] for a, b in who.items() if a in NAMES and b in NAMES}, 0
    for k, m in enumerate(script["Mnemonics"]):
        if only is not None and k not in only:
            continue
        iv, sv, mn = m["operands"]["iValues"], m["operands"]["sValues"], m["mnemonic"]
        for at in WHO.get(mn, ()):
            if iv[at] in who:
                iv[at] = who[iv[at]]
                n += 1
        for at in PUPPETS.get(mn, ()):
            if -iv[at] in who:
                iv[at] = -who[-iv[at]]
                n += 1
        if mn == "SysCall" and "：" in sv[0]:
            call, _, name = sv[0].partition("：")
            if name in names:
                sv[0] = f"{call}：{names[name]}"
                n += 1
    return n


def sets(script):
    """[[the SetPuppet instructions that one ExecPuppet starts]]: their places."""
    out, now = [], []
    for k, m in enumerate(script["Mnemonics"]):
        if m["mnemonic"] == "SetPuppet":
            now.append(k)
        elif m["mnemonic"] == "ExecPuppet":
            out.append(now)
            now = []
    return out


def without(script, entity, only=None):
    """One puppet (its entity) takes no part any more; the others of each set move up to the first slots. -> how often."""
    ms, n = script["Mnemonics"], 0
    for places in sets(script):
        if only is not None and not any(k in only for k in places):
            continue
        stay = [k for k in places if ms[k]["operands"]["iValues"][1] != entity]
        if len(stay) == len(places):
            continue
        n += len(places) - len(stay)
        for slot, k in enumerate(stay):
            ms[k]["operands"]["iValues"][0] = slot
        drop(script, *(k for k in places if k not in stay))
        if not stay:
            drop(script, next(k for k in range(places[-1], len(ms)) if ms[k]["mnemonic"] == "ExecPuppet"))
    return n


def puppet(script, entity, other, only=None):
    """What one puppet does another does (entities). -> how often."""
    n = 0
    for k, m in enumerate(script["Mnemonics"]):
        if m["mnemonic"] == "SetPuppet" and m["operands"]["iValues"][1] == entity and (only is None or k in only):
            m["operands"]["iValues"][1] = other
            n += 1
    return n


def said(script, key):
    """The places where the script says a line."""
    return [k for k, m in enumerate(script["Mnemonics"]) if m["mnemonic"] == "Msg" and m["operands"]["sValues"][0] == key]


def lines(script, old, new, at=None):
    """The lines `old` (keys) become the lines `new`, one for one in their order; what is left over of `new` follows the
    last one, what is left over of `old` isn't said. `at`: the places, where the keys alone don't tell. ValueError: a line
    the script doesn't say."""
    if at is None:
        at = []
        for key in old:
            found = said(script, key)
            if not found:
                raise ValueError(f"{script.get('Name')} doesn't say {key}")
            at += found
    ms = script["Mnemonics"]
    for k, place in enumerate(at):
        if k < len(new):
            ms[place]["operands"]["sValues"][0] = new[k]
        else:
            drop(script, place)
    if len(new) > len(at):
        after(script, at[-1], [S.op("Msg", s=[key]) for key in new[len(at):]], new[len(at)])


def after(script, place, ops, name):
    """These instructions run right after the one at `place`, which is not a jump."""
    first = script["Mnemonics"][place]
    S.hook(script, place, name, [dict(first, label=""), *ops, S.op("Jump", i=[place])])


def ask(script, old, new):
    """The options `old` (keys) of the script's menus become `new`, one for one."""
    names, n = dict(zip(old, new)), 0
    for m in script["Mnemonics"]:
        if m["mnemonic"] == "Select":
            for k, key in enumerate(m["operands"]["sValues"]):
                if key in names:
                    m["operands"]["sValues"][k] = names[key]
                    n += 1
    return n


class Scene:
    """A piece of a scene of our own in the shape of the game's: `do` what happens one after the other, `act` who moves how
    at the same time, each in a block of its own behind the piece. Directions: 0 up, 1 right, 2 down, 3 left.

        s = R.Scene("meeting")
        s.act({-2: [R.at(10, 16, "WalkB"), R.go(0, 2)], -7: [R.wait(0.3), R.look(3)]})
        s.do(S.op("Msg", s=[key]))
        S.append(script, "meeting", s.ops())        # (or as a hook's: what follows the piece is its last instruction)
    """

    def __init__(self, name):
        self.name, self.main, self.blocks, self.n = name, [], [], 0

    def do(self, *ops):
        self.main += ops
        return self

    def act(self, parts, wait=True):
        """`parts` {entity: his instructions, or the place of the ones the script has}. Without `wait` the scene goes on
        meanwhile (FinishPuppet waits for them)."""
        block = f"{self.name}_{self.n:02d}"
        self.n += 1
        self.main.append(S.op("Call", i=["@" + block] + ([] if wait else [1])))
        self.blocks += [S.label(block, kind=2), *_block(block, parts, wait)]
        return self

    def ops(self, last="Exit"):
        """The whole piece; `last`: how it ends ("Exit", or the instruction it ends with)."""
        return [*self.main, S.op("Exit") if last == "Exit" else last, *self.blocks]


def _block(name, parts, wait):
    ops = [S.op("SetPuppet", i=[slot, entity, does if isinstance(does, int) else f"@{name}_{slot}"], kind=2)
           for slot, (entity, does) in enumerate(parts.items())]
    ops += [S.op("ExecPuppet", i=[] if wait else [1], kind=2), S.op("Return", kind=2)]
    for slot, does in enumerate(parts.values()):
        if not isinstance(does, int):
            ops += [S.label(f"{name}_{slot}", kind=2), *does, S.op("Exit", kind=2)]
    return ops


def act(script, place, parts, name, wait=True):
    """The scene's call of its puppets at `place` calls these ones instead (`parts` as Scene.act's)."""
    m = script["Mnemonics"][place]
    if m["mnemonic"] != "Call":
        raise ValueError(f"{script.get('Name')}[{place}] calls nobody")
    m["operands"]["iValues"][:2] = [S.append(script, name, _block(name, parts, wait)), 0 if wait else 1]


# what a puppet does
def at(x, y, pose="Default"):
    return S.op("SetPos", i=[x, y], s=[pose], kind=2)


def beside(entity=-1001, pose="Default"):
    """On another one's place."""
    return S.op("SetPos", i=[0, 0, 0, 1, entity], s=[pose], kind=2)


def go(way, cells, speed=-1, pose=""):
    return S.op("Move", i=[way, cells, speed], s=[pose], kind=2)


def look(way):
    return S.op("LookAt", i=[way], kind=2)


def play(pose, times=1):
    return S.op("PlayAnim", i=[0, times], s=[pose], kind=2)


def wait(seconds):
    return S.op("Wait", r=[seconds], kind=2)


def slide(x, y, seconds, pose):
    return S.op("Lerp", i=[x, y], r=[seconds], s=[pose], kind=2)


def hide():
    return S.op("Hide", kind=2)


def show():
    return S.op("Show", kind=2)


def _plays(script, entity):
    ms = script["Mnemonics"]
    for m in ms:
        if m["mnemonic"] != "SetPuppet" or m["operands"]["iValues"][1] != entity:
            continue
        for p in ms[m["operands"]["iValues"][2] + 1:]:
            if p["mnemonic"] == "Exit":
                break
            if p["mnemonic"] in PLAYS and p["operands"]["sValues"][0]:
                yield p["operands"]["sValues"]


def poses(script, entity, instead=None):
    """{animation: how often} the script plays on one puppet (its entity). `instead` {animation: another}: he plays those
    in their place."""
    out = {}
    for sv in _plays(script, entity):
        sv[0] = (instead or {}).get(sv[0], sv[0])
        out[sv[0]] = out.get(sv[0], 0) + 1
    return out


def own_poses(script, *others):
    """The animations a script brings along (its own names for a sprite's pictures) come from the `others` too: what is
    played from them here finds its pose."""
    have = {a["name"] for a in script.setdefault("Animations", [])}
    for other in others:
        new = [a for a in other.get("Animations") or () if a["name"] not in have]
        script["Animations"] += copy.deepcopy(new)
        have |= {a["name"] for a in new}


def missing_poses(script, status, entity=None):
    """{animation: how often} the scene plays on a character (his puppet, or another `entity` he stands in for) whose
    sprite doesn't have it, neither by that name nor the pictures of the script's own animation: the game waits for its end
    forever."""
    import event_translate as T
    has = T.pr_animations("mo_ff6_p%03d" % status)
    pictures = {p for frames in has.values() for p in frames}
    own = {a["name"]: {f["sprite_name"] for f in a["frames"]} for a in script.get("Animations") or ()}
    return {a: n for a, n in poses(script, -status if entity is None else entity).items()
            if not (own[a] <= pictures if a in own else a in has)}
