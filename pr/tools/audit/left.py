"""What an event leaves behind it, on the SNES and in the port: who is in the party, the vehicle it rides and where the
vehicles stand, the timer that runs, who is hidden, and whether the picture is dark or tinted. An event that gets every flag
right and leaves one of these wrong passes a comparison of flags, and the player walks on with it.

A state is a dict of KINDS; None for a kind means "can't be told on this side", and it is then not compared.

  party      the characters in the party (the game's own numbers), a frozenset
  riding     the vehicle the party rides (0: on foot)
  vehicles   {vehicle: (world map, x, y)}: those that stand on a map
  timer      (event it starts, shown on screen, frames left) or ()
  hidden     the party isn't drawn
  people     {NPC slot of the map: drawn}
  dark       the picture is black once its fade is over
  stands     the cell the party stands on (a game whose reader tells it: one whose events walk the party by single steps)
  tint       a colour stays added to it or taken from it

The SNES's state is read from the game's RAM (the game's reader: snes_ff5.state). The port's is played: play() starts
from what the SNES started with and takes the offline VM's acts (vmrun) one by one, each PR command read by the game's
`facts` (snes_ff5.Facts). What the engine does by itself is written down here once, for every game:

  a warp        draws the new map with its people as their switches say, lit (unless the game's facts say a load leaves the
                picture as it was, KEEPS_PICTURE); the party stays on what it rode unless PR ops
                take it off (the package's "ride_off"), and the warp's own put it on what it arrives on
  a switch      an event's write to a person's switch shows or hides them at once (SnesEventPrHost.Mirror); the SNES reads
                the switches when a map loads, so the two differ until the party leaves the room: said, not counted
  an action     that shows or hides a person holds until the room loads again, in both (SnesEventRouter.SentOff, staged)
"""
KINDS = ("party", "riding", "vehicles", "timer", "hidden", "people", "dark", "tint", "stands")
SEVERITY = {"party": "high", "riding": "high", "vehicles": "high", "timer": "high", "hidden": "high", "dark": "high",
            "people": "medium", "tint": "medium", "stands": "medium"}
STEPS = ((0, -1), (1, 0), (0, 1), (-1, 0))
PLAYER = -1001              # the PR scripts' own entity for the party
TICKS = 2                   # a timer's first frames, counted one way or the other


def play(start, acts, facts):
    """The port's state after its acts, from the state the SNES's event started with. "switched": the people whose
    switch, not an action, showed or hid them last. "left_out": the commands the port has nothing for. "over": the
    remaster's own script took the game over (an ending), so nothing is left to compare."""
    st = {k: dict(v) if isinstance(v, dict) else v for k, v in start.items()}
    told = {k for k, v in start.items() if v is not None}           # (the kinds the game's reader can tell)
    st.update(switched=set(), left_out=set(), over=False)
    puppet = None
    for act in acts:
        what, args = act[0], act[2:]
        if what == "warp":
            m, x, y, _vehicle, people = args
            st.update(map=m, stands=(x, y) if x >= 0 else None, people=facts.people(m, people), switched=set())
            if not getattr(facts, "KEEPS_PICTURE", False):
                st.update(dark=False, tint=False)
        elif what == "move":
            if facts.is_party(args[0]) and st.get("stands"):
                (x, y), (dx, dy) = st["stands"], STEPS[args[1]]
                st["stands"] = (x + dx * args[2] & 0xFF, y + dy * args[2] & 0xFF)     # (a byte each, on the SNES)
        elif what in ("show", "hide"):
            if facts.is_party(args[0]):
                st["hidden"] = what == "hide"
            elif args[0] in (st["people"] or ()):
                st["people"][args[0]] = what == "show"
                st["switched"].discard(args[0])
        elif what == "person":
            if args[0] in (st["people"] or ()):
                st["people"][args[0]] = bool(args[1])
                st["switched"].add(args[0])
        elif what == "fade":
            st["dark"] = args[0] == "out"
        elif what == "ride":
            facts.ride(st, facts.row[args[0]])
        elif what == "scene":
            facts.scene(st, *args)
        elif what == "bit" and hasattr(facts, "bit"):
            facts.bit(st, *args)
        elif what == "none":
            st["left_out"].add(args[0])
        elif what == "ends":
            st["over"] = True
            break
        elif what == "op":
            name, i, s, r = args
            if name == "SetPuppet":
                puppet = i[1]
            elif name in ("Show", "Hide") and puppet == PLAYER or name in ("ShowPlayer", "HidePlayer"):
                st["hidden"] = name.startswith("Hide")
            elif name in ("FadeIn", "FadeOut"):
                st["dark"] = name == "FadeOut"
            else:
                facts.op(st, name, i, s, r)
        elif what == "tint":
            st["tint"] = bool(args[0])
    return {k: v if k in told or k not in KINDS else None for k, v in st.items()}


def compare(snes, port, facts, frames=0):
    """[(kind, severity, text)]: what the SNES's event leaves otherwise than the port's. frames: how long the SNES's event
    took (a timer it started may have run out by its end)."""
    out = []
    if port.get("over"):
        return out
    for kind in KINDS:
        a, b = snes.get(kind), port.get(kind)
        if a is None or b is None or a == b:
            continue
        severity = SEVERITY[kind]
        if kind == "people":
            if snes["map"] != port["map"]:
                continue                # (the map rule's finding)
            wrong = [n for n in sorted(set(a) & set(b)) if a[n] != b[n]]
            for late, level in ((False, severity), (True, "info")):
                these = [n for n in wrong if (n in port.get("switched", ())) == late]
                say = lambda on: ", ".join(facts.person(snes["map"], n) for n in these if a[n] == on)      # noqa: B023,E731
                text = "; ".join(t for t in (say(True) and f"still there on the SNES, gone in the port: {say(True)}",
                                             say(False) and f"gone on the SNES, still there in the port: {say(False)}") if t)
                if text:
                    out.append((kind, level, text + (" (until the party leaves: the port goes by a switch at once)" if late else "")))
        elif kind == "timer":
            if a[:2] != b[:2]:
                if a or b[2] > frames:  # (else it ran out while the SNES's scene played)
                    out.append((kind, severity, f"the SNES leaves {facts.timer(a)}, the port {facts.timer(b)}"))
            elif not a[2] - TICKS <= b[2] <= a[2] + frames + TICKS:
                out.append((kind, severity, f"the timer has {a[2]} frames left on the SNES, {frames} frames into the event, "
                                            f"and the port's runs {b[2]}"))
        elif kind == "riding" and not facts.rides(snes["map"]):
            out.append((kind, "low", f"{facts.differ(kind, a, b)} (in this room nothing shows it: the party walks; it would "
                                     "matter where the party leaves for a world map by an exit)"))
        elif kind == "stands":
            if snes["map"] == port["map"]:
                out.append((kind, severity, f"the party stands at {a} on the SNES, at {b} in the port"))
        elif kind == "dark" and a and (then := facts.goes_on(snes["map"], *snes["cell"])) and all(map(facts.lights, then)):
            out.append((kind, "info", f"{facts.differ(kind, a, b)} (the trigger it lands on goes on with the scene and fades "
                                      f"in: event {', '.join(map(str, then[:4]))}{' ...' * (len(then) > 4)})"))
        elif kind == "tint" and (why := facts.left_out_picture()):
            out.append((kind, "info", f"{facts.differ(kind, a, b)} ({why})"))
        else:
            out.append((kind, severity, facts.differ(kind, a, b)))
    return out
