"""The SNES game's side of a route, recorded once: the emulator gives the same run every time, so a leg is only played again when
the ROM, the driver or the route up to it changed. A leg's folder holds tape.json (its key, a record a stop), end.state (to go on
from) and a picture after each stop."""
import json
import os
import shutil
import time


def folder(work, leg):
    return os.path.join(work, "tape", leg)


def load(work, leg, key):
    """The leg's tape, or None when there is none for that key, or one that stopped (somebody is at work on it)."""
    try:
        with open(os.path.join(folder(work, leg), "tape.json"), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if doc["key"] == key and not doc.get("failed") else None


def boot(game):
    """From power on to the first moment the party is the player's."""
    game.log = []
    game.settle(900)


def record(make, route, rom, driver, work, to=None, log=print):
    """Record the legs up to `to` that have no tape. -> ({leg: tape}, the game at the end of the last one or None when nothing
    had to be played). make(): a game in the emulator."""
    keys, tapes, game, last = route.keys(rom, driver), {}, None, None
    for leg in route.legs:
        tape = load(work, leg.id, keys[leg.id]) if game is None else None
        if tape is None:
            if game is None:
                game = make()
                if last:
                    resume(game, work, last)
                else:
                    boot(game)
            tape = play(game, leg, keys[leg.id], work, log)
        tapes[leg.id] = tape
        last = leg.id
        if tape.get("failed") or leg.id == to:
            break
    return tapes, game


def resume(game, work, leg):
    game.snes.run(5)
    game.snes.load_state(os.path.join(folder(work, leg), "end.state"))
    game.frames(2)


LATER, BACK = (20, 45, 75, 110, 150, 200, 260), 3     # how many frames later a stop that chance spoiled is tried again, and how many stops back
CHANCE = "Game Over", "no way to"


def play(game, leg, key, work, log=print):
    here = folder(work, leg.id)
    shutil.rmtree(here, ignore_errors=True)
    os.makedirs(here)
    began, frames, tape = time.time(), game.snes.frame, {"leg": leg.id, "key": key, "stops": {}}
    tape["start"] = plain(game.picture())
    def one(stop, later=0):
        game.frames(later)
        game.wanted = [stop.parties] if stop.parties else []
        rec = {**game.play(stop.target, stop.options, stop.answers), **({"later": later} if later else {})}
        rec["state"] = plain(game.picture())
        tape["stops"][stop.id] = rec
        game.snes.screenshot(os.path.join(here, f"{stop.id}.png"), scale=1)
        log(f"  {stop.id} {stop.line}: {tell(rec)}")
        return rec

    done = []                                                       # [(a stop, the game before it)]
    for stop in leg.stops:
        if stop.skip == "snes":
            continue
        done.append((stop, game.snes.state()))
        rec = one(stop)
        # (killed under something that comes down on a clock of its own, or shut in by people who walk about: this stop a moment
        # later, then the one before, ...)
        for back, later in ((b, n) for b in range(1, min(BACK, len(done)) + 1) for n in (LATER if b == 1 else LATER[::3])):
            if rec["how"] != "failed" or not any(w in rec["why"] for w in CHANCE):
                break
            game.snes.restore(done[-back][1])
            for k in range(len(done) - back, len(done)):
                done[k] = done[k][0], game.snes.state()
                rec = one(done[k][0], later if k == len(done) - back else 0)
                if rec["how"] == "failed":
                    break
        done = done[-BACK:]
        if rec["how"] == "failed":
            tape["failed"] = f"{stop.id} (line {stop.number}): {rec['why']}"
            break
    tape["end"] = plain(game.picture())
    game.snes.save_state(os.path.join(here, "end.state"))
    tape["seconds"] = [round(time.time() - began, 1), round((game.snes.frame - frames) / 60)]
    with open(os.path.join(here, "tape.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(tape, f, indent=1)
    log(f"{leg.id}: {len(tape['stops'])} stops, {tape['seconds'][1]} s of play in {tape['seconds'][0]} s" +
        (f"; STOPPED at {tape['failed']}" if "failed" in tape else ""))
    return tape


def plain(picture):
    """A picture as JSON has it."""
    if isinstance(picture, dict):
        return {str(k): plain(v) for k, v in picture.items()}
    if isinstance(picture, (set, frozenset)):
        return sorted(picture)
    return [plain(v) for v in picture] if isinstance(picture, (list, tuple)) else picture


def tell(rec):
    """A record in a line."""
    ch = rec["change"]
    out = [f"map {rec['from'][0]} -> {rec['at'][0]}" if rec["from"][0] != rec["at"][0] else f"at {rec['at'][1]},{rec['at'][2]}"]
    out += [f"battle {x[1]}" for x in rec["log"] if x[0] == "battle"]
    texts = sum(1 for x in rec["log"] if x[0] in ("text", "speech"))
    out += [f"{texts} lines"] if texts else []
    for k, v in ch.items():
        if k == "characters":
            out.append("levels " + ",".join(f"{c}:{f['level'][1]}" for c, f in v.items() if "level" in f)) if any(
                "level" in f for f in v.values()) else None
        elif isinstance(v, dict) and set(v) <= {"+", "-"}:
            out.append(k + "".join(f" {s}{','.join(f'{x:X}' if isinstance(x, int) else str(x) for x in xs)}" for s, xs in v.items()))
        else:
            out.append(f"{k} {v}")
    return ("FAILED " + rec["why"] + " | " if rec["how"] == "failed" else "") + "; ".join(out)
