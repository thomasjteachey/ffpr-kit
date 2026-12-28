"""Every story fight of FINAL FANTASY VI PR as a test batch, for any FF6 mod (kit; 2026-11-25).

    .venv/Scripts/python tools/story_bosses.py <mod> [--chunks N] [--out FILE] [--only 464,506] [--scenes] [--setup STEP ...]

The story's fights are the parties the game's own event scripts start with EncountBoss (48 in vanilla, found
in vanilla/map_*/.../sc_e_*.json; a mod's Magicite copy of a script overrides vanilla's where it has one). The
batch fights each one in story order (by script number) on the mod's data: the party on auto at 9999 HP, the
enemies brought to 1 HP after a while, the battle must start, its enemies act, and it must end with the field
back. What it catches: a mod's monster, AI, art or rule that stalls or throws in a story fight. What it doesn't:
the scenes around the fights, the fight's own win/loss scripting.

With --scenes each fight is reached the story's way: the party stands in the fight's own room, its event script runs
(the talk before, the battle, what a won battle leads to) and the room or the next one must be free again at the end (or its next fight begun).
The script starts without its story behind it, so a scene that asks for someone who isn't there can fail in the plain
game too: play a failed one without the mod's data before it counts.

--setup replaces the steps before the first fight, one step each.

Per mod: SETUP (steps before the first fight: a seed for the randomizer mod, the party for the mod) and KEEP (the mod's "keep battles
moving" command); every fight ends the runner's way (FINISH). A chunk is one game launch: use 4+ chunks for 48 fights
(two machines: the PC runner and tools/remote_batch.py, --only story-bosses-N).
"""
import argparse
import glob
import json
import os
import re

import prdata as P

PR = P.ROOT                       # the project's pr/ folder: the game's own scripts and the mod's

SETUP = {
    "bc": ["until bc mode 240 check bc", "totitle", "bcgen 9859608359 normal New Player",
           "until made in|bcgen: error: 300 check bc", "tofield"],
    "bnw": ["tofield"],
    "wc": ["tofield"],
}
KEEP = {"bc": "bckeep on", "bnw": "aikeep on", "wc": "aikeep on"}
# the runner's own end of a battle (test_batch.END_BATTLE): killall = the mod's endfight or the kit's enemyhp 1,
# then presses until the field is back (a story fight's scripted turns and messages)
FINISH = ["killall", "sleep 6", "endfight", "until scene field 120 repeat press action", "tofield"]
# (the second endfight: reinforcements a death brings in, e.g. party 463's two monster 360s, 2026-11-25)
MAGICITE = {"bc": "BeyondChaos", "bnw": "BraveNewWorld", "wc": "WorldsCollide"}


def walk(o):
    if isinstance(o, dict):
        if o.get("mnemonic") == "EncountBoss":
            yield o["operands"]["iValues"][0]
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def _scripts(mod=None):
    """{script file: its path}: a mod's copy where it has one, else the game's."""
    scripts = {}
    for f in glob.glob(os.path.join(P.VANILLA, "map_*", "Assets", "GameAssets", "Serial", "Res", "Map", "**", "sc_e_*.json"),
                       recursive=True):
        scripts[os.path.basename(f)] = f
    if mod in MAGICITE:
        for f in glob.glob(os.path.join(PR, "mods", MAGICITE[mod], "**", "sc_e_*.json"), recursive=True):
            scripts[os.path.basename(f)] = f
    return scripts


def story_scenes(mod=None):
    """[(party, map id, script)] in story order: every script that starts a boss fight, in the room it is a scene of."""
    rows = P.Table("map").rows
    rooms = {r["map_name"]: r["id"] for r in (rows.values() if isinstance(rows, dict) else rows)}
    found = []
    for name, f in _scripts(mod).items():
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        room = rooms.get(os.path.basename(os.path.dirname(f)))
        if "EncountBoss" not in text or room is None:
            continue
        for party in dict.fromkeys(walk(json.loads(text))):
            found.append((int(re.search(r"sc_e_(\d+)", name).group(1)), name[:-5], party, int(room)))
    return [(party, room, script) for _, script, party, room in sorted(found)]


def story_fights(mod=None):
    """[(party, map, script)] in story order (script number), each party once"""
    found = {}
    for name, f in _scripts(mod).items():
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        if "EncountBoss" not in text:
            continue
        m = re.search(r"Map_(\d+)", f.replace("\\", "/"))
        for party in walk(json.loads(text)):
            key = (int(re.search(r"sc_e_(\d+)", name).group(1)), name)
            if party not in found or key < found[party][0]:
                found[party] = (key, m.group(1) if m else "?", name[:-5])
    return [(p, mp, sc) for p, (key, mp, sc) in sorted(found.items(), key=lambda kv: kv[1][0])]


FREE = r"(?!.*(title window|; script ))"
WAYS = 6                          # menus a scene may ask: the first choice each time
# what a scene asks of the story before its fight comes
BEFORE = {438: ["story flags ScenarioFlag1:120=1 ScenarioFlag1:121=0 ScenarioFlag1:122=1"]}     # the Ghost Train's three switches


def scene(party, room, script):
    """The steps of a fight reached through its own scene. The room may lack people the scene moves (the story's state
    isn't set up), and a walk of a missing one never ends: `skipmoves all`. `finishfight` keeps the party up and ends what
    the party can't: a monster that absorbs all it has, the Guardian, whom nothing hurts and the story runs from."""
    return ["story undo", *BEFORE.get(party, []), "story join 2 5", "skipmoves all", f"warp {room} 1", rf"until scene field; map {room};{FREE}.*field state Player 40", "freefield",
            "partyheal", "answer" + " 0" * WAYS, f"script {script}", "until scene battle 60 every 0.8 repeat press action",
            "until battle phase Play 60", "units", r"until (end judgment Win|scene field; map) 90 every 2 repeat finishfight",
            rf"until (scene field; map [1-9]\d*;{FREE}.*field state Player|battle phase Play;.*end judgment None) 60 every 0.8 repeat press action",      # (or its next fight, which has a test of its own)
            "state", "answer"]


def batch(mod, fights, chunks, scenes=False, setup=None):
    runs = []
    size = (len(fights) + chunks - 1) // chunks
    for i in range(chunks):
        part = fights[i * size:(i + 1) * size]
        if not part:
            continue
        # one request per fight (2026-11-25: one request per chunk stopped the chunk at its first fight the test kill
        # can't end, e.g. a mod's first Ultros, who ends his fight by fleeing; the next request's tofield recovers)
        reqs = []
        for k, (party, mp, sc) in enumerate(part):
            # a new game before each scene: the last one may go on into its next fight, and a scene left halfway keeps
            # every later one from starting
            again = ["endscript", "tofield", "totitle", "tofield"] if scenes else ["tofield"]
            steps = (list(setup or SETUP.get(mod, ["tofield"])) if k == 0 else again) + [KEEP.get(mod, "aikeep on")]
            if scenes:
                steps += scene(party, mp, sc)
                name, want = f"{mod}-scene-{party}-{sc[3:]}", [f"script {sc} started", r"enemies \[monster ", "answer: menus answered"]
            else:
                steps += [f"battle {party}", "until scene battle 60", "sleep 12"] + FINISH
                name, want = f"{mod}-story-{party}", [f"battle {party} started"]
            reqs.append({"id": name, "from": "kit story_bosses.py", "keep_going": not scenes, "steps": steps, "pass": want,
                         "fail": "Exception|\\[Error", "note": f"{sc} on map {mp}"})
        runs.append({"name": f"story-bosses-{i + 1}", "kind": "kit" if mod == "bc" else "harness", "graphics": False,
                     "minutes": 4 + 3 * len(part), "requests": reqs})
    return {"name": f"{mod}-story-{'scenes' if scenes else 'bosses'}", "mod": mod, "runs": runs}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mod")
    ap.add_argument("--chunks", type=int, default=2)
    ap.add_argument("--only", default="")
    ap.add_argument("--out")
    ap.add_argument("--scenes", action="store_true")
    ap.add_argument("--setup", nargs="+")
    a = ap.parse_args()
    fights = story_scenes(a.mod) if a.scenes else story_fights(a.mod)
    if a.only:
        keep = {int(x) for x in a.only.split(",")}
        fights = [f for f in fights if f[0] in keep]
    out = a.out or os.path.join(PR, "build", "batches", f"{a.mod}-story-{'scenes' if a.scenes else 'bosses'}.json")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(batch(a.mod, fights, a.chunks, a.scenes, a.setup), f, indent=1)
    print(f"{len(fights)} story fights -> {out}: " + ", ".join(f"{p} ({sc})" for p, mp, sc in fights))


if __name__ == "__main__":
    main()
