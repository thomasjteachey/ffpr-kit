"""FF VI's event objects over a scene: where each one stands, how fast it walks, whether it slides and which picture it
shows, at every command. The SNES keeps all four from one object queue to the next (C0-C5 set the speed, C6/C7 the walking
animation, a pose or a step the picture), so a queue alone doesn't say how its steps look; the event translator asks here.

    at = stages(prog, entry, mode, start, local)      # {(address, mode): {object: Stage}}
    at[off, mode].get(obj, HERE)                      # as the command at `off` finds it

A command two ways lead to keeps what they agree on. A called routine is read once for what it does to each object (a
tile is then "so far from where it was"), and its own commands with what all its callers in the scene agree on.
"""
import collections

import snes_events as E

# tile: (x, y), ("+", dx, dy) from the unknown spot it had at the start, or None; speed: C0-C5's 0-5, "in" (the one it
# came with) or None; slide: True (C7: steps don't change the picture), False, "in" or None; pose: the picture (a pose
# byte), "in" or None
Stage = collections.namedtuple("Stage", "tile speed slide pose")
HERE = Stage(("+", 0, 0), "in", "in", "in")     # as it was before the first command
SLOTS, CHARS = range(0x31, 0x35), range(0x10)
CAMERA = 0x30
STAND = {"down": 0x01, "up": 0x04, "left": 0x07, "right": 0x47}     # the picture of a standing object, by its facing
# the way a diagonal's steps face (US C0/7F58, from A0 on)
DIAG_FACE = {0xA0: "right", 0xA1: "right", 0xA2: "left", 0xA3: "left", 0xA4: "up", 0xA5: "right", 0xA6: "right",
             0xA7: "down", 0xA8: "down", 0xA9: "left", 0xAA: "left", 0xAB: "up"}
STEP = {"up": (0, -1), "right": (1, 0), "down": (0, 1), "left": (-1, 0)}
TILE_TIME = [16 / 60 * 2 ** (2 - s) for s in range(6)]              # seconds a tile takes at each speed (2: normal)
JUMPS = {"jump_low": (15 / 60, 10), "jump_high": (31 / 60, 40)}     # seconds, pixels up at the top (US C0/59AD)
# commands after which the party's objects stand somewhere else (its members or its place change)
PARTY_MOVES = {"party_active", "party_leader", "party_char", "party_formation", "party_menu", "party_restore", "party_reset"}


def moved(tile, dx, dy):
    if tile is None:
        return None
    return ("+", tile[1] + dx, tile[2] + dy) if tile[0] == "+" else (tile[0] + dx, tile[1] + dy)


def known(tile):
    """A tile's coordinates, or None (not known, or only from a routine's start)."""
    return tile if tile and tile[0] != "+" else None


def picture(st, way):
    """The picture an object shows after steps that way (the walking animation is on until a queue turns it off)."""
    return st.pose if st.slide is True else None if st.slide is None else STAND[way]


def act(st, name, args, local, leader=None):
    """The stage one action of a queue leaves; `local`: an SNES tile -> the caller's coordinates."""
    if name == "move":
        d, n = args
        dx, dy = STEP[d]
        return st._replace(tile=moved(st.tile, dx * n, dy * n), pose=picture(st, d))
    if name == "diag":
        dx, dy = E.DIAG_STEPS.get(args[0], (0, 0))
        d = DIAG_FACE.get(args[0])
        return st._replace(tile=moved(st.tile, dx, dy), pose=picture(st, d) if d else None)
    if name == "pose":
        return st._replace(pose=args[0])
    if name.startswith("face_"):
        return st._replace(pose=STAND[name[5:]])
    if name.startswith("speed"):
        return st._replace(speed=int(name[5:]))
    if name in ("walk_anim_on", "walk_anim_off"):
        return st._replace(slide=name == "walk_anim_off")
    if name == "pos":
        return st._replace(tile=local(*args))
    if name == "to_leader":
        return st._replace(tile=leader)
    return st


def loop_start(actions, k):
    """The action (its index) that action k of a queue, a step back (FC) of so many bytes, goes to, or None."""
    left, n = actions[k][1][0], k
    while left > 0 and n:
        n -= 1
        left -= 1 + (0 if actions[n][0] in ("pose", "move", "diag") else len(actions[n][1]))
    return n if left == 0 else None


def queue(stage, ins, local):
    """What an object queue (00-34) leaves on the stage."""
    obj, actions = ins.args["obj"], ins.args["actions"]
    if obj == CAMERA:
        return stage
    st = before = stage.get(obj, HERE)
    for name, args in actions:
        if name in ("back", "rand_back", "rand_fwd", "fwd"):
            st = st._replace(tile=st.tile if st.tile == before.tile else None)     # round and round until the next queue
        else:
            st = act(st, name, args, local, known(stage.get(SLOTS[0], HERE).tile))
    out = dict(stage)
    out[obj] = st
    if st.tile != before.tile:
        # a party member is one of the characters' objects under another number: either may be the one that moved
        for other in CHARS if obj in SLOTS else SLOTS if obj in CHARS else ():
            out[other] = out.get(other, HERE)._replace(tile=None)
    return out


def meet(a, b):
    """What two stages agree on."""
    out = {}
    for obj in a.keys() | b.keys():
        x, y = a.get(obj, HERE), b.get(obj, HERE)
        out[obj] = Stage(*(p if p == q else None for p, q in zip(x, y)))
    return out


def after_call(stage, done):
    """The stage after a routine that did `done` (its exit's stage, read from HERE)."""
    out = dict(stage)
    for obj, d in done.items():
        st = stage.get(obj, HERE)
        tile = moved(st.tile, *d.tile[1:]) if d.tile and d.tile[0] == "+" else d.tile
        out[obj] = Stage(tile, *(now if then == "in" else then for now, then in zip(st[1:], d[1:])))
    return out


def flow(prog, entry, mode, start, local, done, called=None):
    """({(address, mode): stage}, the stage at the returns or None) over the code from `entry` to its ends. `done(target,
    mode)`: a routine's effect; `called`: takes each call's (target, mode, stage)."""
    at, out, todo = {(entry, mode): start}, None, [(entry, mode)]
    while todo:
        key = todo.pop()
        ins = prog.code.get(key)
        if ins is None:
            continue
        off, md = key
        stage, ways = at[key], []
        if ins.name == "obj":
            stage = queue(stage, ins, local)
        elif ins.name == "party_pos":
            stage = dict(stage)
            stage[SLOTS[0]] = stage.get(SLOTS[0], HERE)._replace(tile=local(ins.args["x"], ins.args["y"]))
        elif ins.name in PARTY_MOVES:
            stage = dict(stage)
            for obj in SLOTS:
                stage[obj] = stage.get(obj, HERE)._replace(tile=None)
        for kind, t in ins.targets:
            if kind == "call":
                if called is not None:
                    called(t, md, stage)
                n = ins.args.get("count", 1) or 1
                for _ in range(min(n, 0x40)):
                    stage = after_call(stage, done(t, md))
            elif kind != "timer":
                ways.append((t, md))
        if ins.name == "return" or (ins.flow == "end" and not ways):
            out = stage if out is None else meet(out, stage)
        if ins.flow not in ("end", "choice") and off not in prog.dead and off not in prog.map_ends:
            ways.append((off + ins.size, ins.next_mode if ins.next_mode in ("field", "vehicle") else md))
        for way in ways:
            now = meet(at[way], stage) if way in at else stage
            if way not in at or now != at[way]:
                at[way] = now
                todo.append(way)
    return at, out


def stages(prog, entry, mode="field", start=None, local=lambda x, y: (x, y)):
    """{(address, mode): {object: Stage}} for the code a scene from `entry` runs, its routines included. `start`: {object:
    tile} of those whose place is known when it begins."""
    effects, inside = {}, {}

    def done(t, md):
        if (t, md) not in effects:
            effects[t, md] = {}                        # a routine that calls itself: nothing known of the inner run
            effects[t, md] = flow(prog, t, md, {}, local, done)[1] or {}
        return effects[t, md]
    calls = {}

    def called(t, md, stage):
        now = meet(calls[t, md], stage) if (t, md) in calls else stage
        if (t, md) not in calls or now != calls[t, md]:
            calls[t, md] = now
            waiting.append((t, md))
    waiting = []
    first = {obj: HERE._replace(tile=tile) for obj, tile in (start or {}).items()}
    out, _ = flow(prog, entry, mode, first, local, done, called)
    while waiting:
        key = waiting.pop()
        inside[key], _ = flow(prog, *key, calls[key], local, done, called)
    for key in sorted(inside):
        for k, stage in inside[key].items():
            out[k] = meet(out[k], stage) if k in out else stage
    return out
