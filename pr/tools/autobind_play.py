"""Play a sample of a blind port's bound scenes in the game, headless (docs/event-bindings.md "Automatic binding").

    python tools/autobind_play.py mods/MyMod --host <a plugin DLL with the kit harness> --out build/autobind_play/MyMod

event_autobind.py writes the scenes it bound into the port's folder and lists them in event_bindings.json. This runs
the FF6 sandbox copy (build/game_sandbox_ff6, its own saves: the Steam install and the player's saves are never
touched) with the port's folder as the only Magicite mod, loads a save (the fastest way to a free field) and, for
each sampled scene:

  - an entrance: warps into its room; passes when the room's load script (with the scene grafted in) ends and the
    party has the field (or the scene took it to another map);
  - an NPC: warps into its room and asks the room for the NPC carrying the scene's script id (`fieldnpc`: found,
    shown or hidden); a shown one is talked to (the party one cell below it, facing up, action);
  - a tile: warps in, puts the party one cell below the trigger and walks up onto it;
  - else, or when the trigger can't be reached: runs the scene by name (`script`).

A scene that does nothing (the mod's trigger is silent) passes as it is. Scenes that open the party formation menu
are left out (a headless run can't choose the party). A scene passes
when it starts (the interpreter runs its script), ends within --seconds (messages pressed through,
menus answered with their first choice) and the log shows no exception. The other Magicite mods and plugins are set
aside for the run and put back after it. The host DLL only answers the harness (a mod's plugin whose own rules stay
off without its data: TEdition.PR.dll); the port itself ships without one.
"""
import argparse
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = ROOT / "build" / "game_sandbox_ff6"
SAVES = ROOT / "build" / "save_sandbox" / "deck_20261120"
HOST = "KitHarnessHost"
ERRORS = re.compile(r"Exception|\[Error")


PLAYER_ONLY = ("パーティ編成",)   # SysCalls a headless run can't answer: the party formation menu waits for a player


def needs_player(port_dir, name):
    """True when the scene opens a menu only a player can answer (PLAYER_ONLY): the run can't get past it."""
    for path in Path(port_dir).rglob(f"{name}.json"):
        text = path.read_text(encoding="utf-8-sig")
        if any(word in text for word in PLAYER_ONLY):
            return True
    return False


def message_keys(port_dir, name):
    """The message keys a scene shows (its Msg operands): the harness logs them as it skips them (scriptmessages)."""
    keys = set()
    for path in Path(port_dir).rglob(f"{name}.json"):
        for o in json.loads(path.read_text(encoding="utf-8-sig")).get("Mnemonics", []):
            if o.get("mnemonic") == "Msg" and o["operands"]["sValues"] and o["operands"]["sValues"][0]:
                keys.add(o["operands"]["sValues"][0])
    return keys


def is_empty(port_dir, name):
    """True when the scene does nothing (Nop, Return and Exit only): the mod's trigger there is silent."""
    for path in Path(port_dir).rglob(f"{name}.json"):
        ops = json.loads(path.read_text(encoding="utf-8-sig")).get("Mnemonics", [])
        return all(o.get("mnemonic") in ("Nop", "Return", "Exit") for o in ops)
    return False


def sample(report, n, seed, port_dir=None, skipped=None):
    """Up to n bound entries of each kind (entrance, npc on a PR NPC, npc added, tile on a PR trigger, tile added).
    Scenes that need a player (needs_player) are left out and listed in `skipped`."""
    rng = random.Random(seed)
    added = {(a["room"], a["entity"]) for a in report.get("added_npcs", []) + report.get("added_tiles", [])}
    groups = {}
    for e in report["entries"]:
        if port_dir is not None and needs_player(port_dir, e["decision"]["script_name"]):
            if skipped is not None:
                skipped.append(e["decision"]["script_name"])
            continue
        t = e["decision"]["target"]
        kind = e["source"]["kind"]
        if kind != "entrance":
            kind += " added" if (t["room"], t.get("object_id")) in added else " PR"
        groups.setdefault(kind, []).append(e)
    out = []
    for kind in sorted(groups):
        out += [(kind, e) for e in rng.sample(groups[kind], min(n, len(groups[kind])))]
    return out


def busy_reason(target):
    if target.running():
        return f"{target.title} is running"
    try:
        tasks = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout
    except OSError:
        tasks = ""
    if re.search(r"FINAL FANTASY", tasks, re.I):
        return "a FINAL FANTASY game is running (someone may be playing)"
    for lock in ("prkit_run.lock", "probe_run.lock", "battleoptions_test.request", "prkit_test.request"):
        if (Path(target.bepinex) / lock).exists():
            return f"the sandbox is in use ({lock})"
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("port", help="the port's Magicite folder (bound by event_autobind.py)")
    ap.add_argument("--host", required=True, help="a plugin DLL with the kit harness, installed for the run only")
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-kind", type=int, default=3, help="scenes of each kind (default 3)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--seconds", type=int, default=60, help="how long a scene may run (default 60)")
    ap.add_argument("--port-number", type=int, default=47831)
    ap.add_argument("--minutes", type=int, default=25)
    ap.add_argument("--only", nargs="*", help="script names to play instead of a sample")
    a = ap.parse_args(argv)
    port_dir = Path(a.port).resolve()
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = json.loads((port_dir / "event_bindings.json").read_text(encoding="utf-8"))
    skipped = []
    cases = sample(report, a.per_kind, a.seed, port_dir, skipped)
    if a.only:
        cases = [(k, e) for k, e in sample(report, 10 ** 6, a.seed) if e["decision"]["script_name"] in a.only]
    keys = {e["decision"]["script_name"]: message_keys(port_dir, e["decision"]["script_name"]) for _, e in cases}
    if skipped:
        print(f"{len(skipped)} bound scenes open a menu only a player answers (party formation): not sampled")
    os.environ["PRKIT_FF6_DIR"] = str(SANDBOX)
    sys.path.insert(0, str(ROOT / "tools"))
    import event_translate as T
    import game_harness as harness
    from prkit import games, headless
    T.add_map_root(str(port_dir))
    ids = T.map_ids()[0]
    target = games.get("ff6")
    assert Path(target.install).resolve() == SANDBOX.resolve(), target.install
    why = busy_reason(target)
    if why:
        raise SystemExit(f"not starting: {why}")
    bepinex = Path(target.bepinex)
    magicite = Path(target.magicite_dir)
    aside = SANDBOX / "_aside_autobind"
    if aside.exists():
        raise SystemExit(f"{aside} is left from an earlier run: put its folders back first")
    moved = []
    log = []
    results = []
    plugins = bepinex / "plugins"
    saves = out / "saves"
    if not saves.exists():
        shutil.copytree(SAVES, saves)

    def scenario():
        with harness.connect(180) as sock, sock.makefile("r", encoding="utf-8", newline="\n") as replies:
            try:
                play(sock, replies)
            finally:
                try:
                    harness.ask(sock, replies, "quit")
                except OSError:
                    pass

    def play(sock, replies):
        if True:
            def ask(command):
                reply = harness.ask(sock, replies, command).replace("\r", "")
                log.append(f"> {command}\n{reply}")
                return reply

            def until(pattern, seconds=60, command="state", press=None):
                end = time.monotonic() + seconds
                while True:
                    reply = ask(command)
                    if re.search(pattern, reply):
                        return reply
                    if time.monotonic() > end:
                        raise TimeoutError(f"{pattern!r} not seen in {seconds} s: {reply[:300]}")
                    if press:
                        ask(f"press {press}")
                    ask("wait 20")

            def game_log_since(mark):
                try:
                    with open(bepinex / "LogOutput.log", "rb") as f:
                        f.seek(mark)
                        return f.read().decode("utf-8", "replace")
                except OSError:
                    return ""

            def game_log_mark():
                try:
                    return (bepinex / "LogOutput.log").stat().st_size
                except OSError:
                    return 0

            def ran(name, mark):
                """The game's log since `mark` names the scene or shows one of its messages."""
                text = game_log_since(mark)
                return name in text or any(f"[script message] {k}" in text for k in keys.get(name, ()))

            def settle(name, seconds, mark, grace=3.0):
                """Press through the scene until its script is gone and the party has held the field a moment. A scene
                counts as started when `state` shows its script or the game's log names it (a short one can run and end
                between two polls); the game gets `grace` seconds to pick a scene up before an idle field ends the wait."""
                end = time.monotonic() + seconds
                begun = time.monotonic()
                started = seen = False
                calm = 0
                while time.monotonic() < end:
                    st = ask("state")
                    running = re.search(r"; script (\S+)", st)
                    if running and not running[1].startswith("sc_map_"):
                        seen = True
                        started = started or running[1].startswith(name)
                        calm = 0
                        ask("press action")
                        ask("wait 15")
                        continue
                    started = started or ran(name, mark)
                    if "scene battle" in st:              # a scene's battle: won the game's way (endfight)
                        seen = True
                        calm = 0
                        ask("endfight")
                        ask("wait 60")
                        continue
                    if "field state Player" in st and (seen or started or time.monotonic() - begun > grace):
                        calm += 1
                        if calm >= 3:
                            return started, st
                    else:
                        calm = 0
                        if "field state Player" not in st:
                            ask("press action")
                    ask("wait 15")
                return started, None

            def warp_in(mid, point):
                """Warp to a room; a scene still changing maps or running is ended (endscript) and the warp tried again."""
                pattern = rf"map {mid};.*field state (Player|Event)|map (?!{mid};)\d+;.*field state Player"
                reply = ask(f"warp {mid} {point} nofade")
                try:
                    return reply, until(pattern, 45)
                except TimeoutError:
                    reply += " | " + ask("endscript")
                    ask("wait 60")
                    reply += " | " + ask(f"warp {mid} {point} nofade")
                    return reply, until(pattern, 45)

            until("title window", 150)
            ask("wait 120")
            ask("skipmsg on")
            ask("scriptmessages on")
            until(r"loading save|loaded", 60, command="load party")
            until(r"field state Player", 120, press="action")
            ask("fast on")
            for kind, e in cases:
                d, s = e["decision"], e["source"]
                name, room = d["script_name"], d["target"]["room"]
                row = {"script": name, "kind": kind, "room": room, "source": s, "steps": []}
                results.append(row)
                mid = ids.get(room)
                points = T.pr_points(room)
                if is_empty(port_dir, name):
                    row.update(ok=True, how="empty: the mod's trigger does nothing")
                    print(f"PASS {kind:12} {name} ({room}): {row['how']}", flush=True)
                    continue
                ask("answer " + " ".join(["0"] * 8))      # the scene's menus take their first choice
                try:
                    if mid is None or not points:
                        raise RuntimeError(f"no map id or arrival point for {room}")
                    since = len(log)
                    mark = game_log_mark()
                    w, st = warp_in(mid, points[0][0])
                    row["steps"].append(w)
                    if kind == "entrance":
                        started, st = settle(room, a.seconds, mark)
                        row["ok"] = st is not None
                        row["how"] = "warped in: the load script ran" + ("" if row["ok"] else ", the field never came back")
                    else:
                        until(r"field state Player", 30, press="action")
                        how, started = "script", False
                        if s["kind"] == "npc":
                            r = ask(f"fieldnpc {d['script_id']}")
                            row["steps"].append(r)
                            row["npc"] = "shown" if " shown;" in r else "hidden" if " hidden;" in r else "not found"
                            if row["npc"] == "shown" and not ask(f"fieldnpc {d['script_id']} 0 1").startswith("error"):
                                ask("press up")
                                ask("wait 10")
                                ask("press action")
                                ask("wait 20")
                                how = "talked to"
                        elif s["kind"] == "tile":
                            t = d["target"]
                            r = ask(f"fieldcell {t['x']} {t['y'] + 1}")
                            row["steps"].append(r)
                            if not r.startswith("error"):
                                ask("press up 30")
                                ask("wait 30")
                                how = "stepped on"
                        st = ask("state")
                        if not re.search(rf"; script {re.escape(name)}", st) and not ran(name, mark):
                            if how != "script":
                                row["trigger"] = f"{how}: the scene didn't start ({st[:160]})"
                            how = "script"
                            row["steps"].append(ask(f"script {name}"))
                        started, st = settle(name, a.seconds, mark)
                        row["how"] = how
                        row["ok"] = started and st is not None
                    errors = [l for l in log[since:] if ERRORS.search(l)]
                    if errors:
                        row["ok"] = False
                        row["errors"] = errors[:3]
                    row["end"] = st
                except (RuntimeError, TimeoutError, OSError) as failure:
                    row["ok"] = False
                    row["error"] = str(failure)[:400]
                print(f"{'PASS' if row.get('ok') else 'FAIL'} {kind:12} {name} ({room}): {row.get('how', '')} "
                      f"{row.get('npc', '')} {row.get('trigger', '')} {row.get('error', '')}".rstrip(), flush=True)
                if not row.get("ok"):
                    try:
                        ask("endscript")
                        until(r"field state Player", 30, press="action")
                    except TimeoutError:
                        break

    try:
        aside.mkdir()
        for folder in sorted(magicite.iterdir()):
            if folder.is_dir():
                shutil.move(str(folder), str(aside / ("magicite_" + folder.name)))
                moved.append((aside / ("magicite_" + folder.name), folder))
        for folder in sorted(plugins.iterdir()):
            if folder.is_dir() and folder.name not in ("Magicite",):
                shutil.move(str(folder), str(aside / ("plugin_" + folder.name)))
                moved.append((aside / ("plugin_" + folder.name), folder))
        shutil.copytree(port_dir, magicite / port_dir.name)
        (plugins / HOST).mkdir()
        shutil.copyfile(a.host, plugins / HOST / Path(a.host).name)
        runner = threading.Thread(target=headless.run, args=("ff6",), kwargs=dict(
            harness=True, graphics=False, minutes=a.minutes,
            settings={"port": str(a.port_number), "savesandbox": str(saves)}))
        harness.PORT = a.port_number
        runner.start()
        try:
            scenario()
        finally:
            runner.join()
        game_log = (bepinex / "LogOutput.log").read_text(encoding="utf-8", errors="replace")
        (out / "LogOutput.log").write_text(game_log, encoding="utf-8")
    finally:
        (out / "harness_log.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
        (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        shutil.rmtree(magicite / port_dir.name, ignore_errors=True)
        shutil.rmtree(plugins / HOST, ignore_errors=True)
        for src, dst in moved:
            shutil.move(str(src), str(dst))
        if aside.exists() and not any(aside.iterdir()):
            aside.rmdir()
    passed = sum(1 for r in results if r.get("ok"))
    print(f"{passed} of {len(results)} scenes PASS ({out / 'results.json'})")
    return 0 if results and passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
