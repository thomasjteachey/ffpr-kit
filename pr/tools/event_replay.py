"""Replay one FF6 field scene through the SNES and Pixel Remaster test harnesses."""

import argparse
from contextlib import redirect_stdout
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sys
from types import SimpleNamespace
from uuid import uuid4

PR = Path(__file__).resolve().parents[1]
SIDES = ("snes", "pr")
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
LOG_TIME = re.compile(r"^\[\d\d:\d\d:\d\d\] (?=> )")


def number(value):
    if type(value) is int:
        return value
    if isinstance(value, str):
        return int(value, 0)
    raise ValueError(f"expected an integer or hex string, got {value!r}")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def phases(case, path):
    return [{**case["start"], "id": "start"}, *case["paths"][path]]


def validate(case):
    if case.get("version") != 1:
        raise ValueError("expected scene case version 1")
    if not isinstance(case["scene"], str) or not case["scene"].strip():
        raise ValueError("declare a scene name")
    if not case["paths"] or not case["start"]["check"]:
        raise ValueError("declare at least one path and a starting checkpoint")
    if not any("expect" in rule for rule in case["start"]["check"].values()):
        raise ValueError("the starting checkpoint needs at least one expected value")
    for name, spec in case["observations"].items():
        if set(spec) != set(SIDES):
            raise ValueError(f"{name}: declare both SNES and PR observations")
        pr = spec["pr"]
        fmt = pr.get("format", "text")
        if fmt not in ("matches", "text", "int", "ints"):
            raise ValueError(f"{name}: unknown PR observation format {fmt!r}")
        if re.compile(pr["match"]).groups != (0 if fmt == "matches" else 1):
            raise ValueError(f"{name}: PR regex needs one capture group (zero with 'matches')")
        validate_pr_line(pr["command"])
    for path in case["paths"]:
        if not SLUG.fullmatch(path) or not case["paths"][path]:
            raise ValueError(f"invalid or empty path: {path}")
        seen = set()
        for phase in phases(case, path):
            name = phase["id"]
            if not SLUG.fullmatch(name) or name in seen:
                raise ValueError(f"{path}: invalid or duplicate checkpoint {name}")
            seen.add(name)
            for command in phase.get("pr", []):
                validate_pr_line(command)
            for metric, rule in phase["check"].items():
                if metric not in case["observations"]:
                    raise ValueError(f"{path}/{name}: unknown observation {metric}")
                if rule.get("delta") and (name == "start" or metric not in case["start"]["check"]):
                    raise ValueError(f"{path}/{name}: {metric} has no earlier starting observation")
        if not case["paths"][path][-1]["check"]:
            raise ValueError(f"{path}: the final checkpoint has no observations")


def validate_pr_line(command):
    if (not isinstance(command, str) or not command or command.strip() != command
            or "\r" in command or "\n" in command or command.startswith("ping event-replay/")):
        raise ValueError(f"invalid PR command: {command!r}")


def snes_value(snes, spec):
    if "all" in spec:
        values = [snes_value(snes, condition) for condition in spec["all"]]
        if not values or any(type(value) is not bool for value in values):
            raise ValueError(f"SNES 'all' needs boolean observations: {spec}")
        return all(values)
    if "ram" in spec:
        address, size = number(spec["ram"]), spec.get("size", 1)
        if 0x7E0000 <= address <= 0x7FFFFF:
            address -= 0x7E0000
        if size not in (1, 2, 3, 4) or not 0 <= address <= 0x20000 - size:
            raise ValueError(f"invalid WRAM read {spec}")
        value = sum(snes.rd(address + offset) << (8 * offset) for offset in range(size))
        value &= number(spec.get("mask", (1 << (8 * size)) - 1))
        return value == number(spec["eq"]) if "eq" in spec else value
    if "flag" in spec:
        flag = number(spec["flag"])
        if not 0 <= flag <= 0x6FF:
            raise ValueError(f"invalid FF6 event bit {flag:#x}")
        return bool(snes.rd(0x1E80 + flag // 8) & (1 << (flag % 8)))
    if "item" in spec:
        item = number(spec["item"])
        if not 0 <= item < 0xFF:
            raise ValueError(f"invalid FF6 item {item}")
        return sum(snes.rd(0x1969 + i) for i in range(256) if snes.rd(0x1869 + i) == item)
    if spec.get("gil") is True:
        return snes_value(snes, {"ram": 0x1860, "size": 3})
    if "party" in spec:
        party = number(spec["party"])
        members = [(snes.rd(0x1850 + i) >> 3 & 3, i) for i in range(16)
                   if snes.rd(0x1850 + i) & 7 == party]
        if not 1 <= party <= 3:
            raise ValueError(f"invalid FF6 party number {party}")
        return [character for _, character in sorted(members)]
    raise ValueError(f"unknown SNES observation {spec}")


def pr_value(reply, spec):
    if reply.startswith("error"):
        raise ValueError(reply)
    matched = re.search(spec["match"], reply)
    fmt = spec.get("format", "text")
    if fmt == "matches":
        return matched is not None
    if not matched or matched[1] is None:
        raise ValueError(f"{spec['command']!r} did not match {spec['match']!r}: {reply!r}")
    value = matched[1].strip()
    if fmt == "int":
        return int(value)
    if fmt == "ints":
        return [int(token) for token in value.split()]
    if fmt == "text":
        return value
    raise ValueError(f"unknown PR observation format {fmt!r}")


def normalize(value, spec):
    mapping = spec.get("map")
    if mapping is None:
        return value

    def lookup(token):
        key = str(token)
        if key not in mapping:
            raise ValueError(f"no normalized value for {token!r}")
        return mapping[key]

    return [lookup(token) for token in value] if isinstance(value, list) else lookup(value)


def snes_step(snes, state, step):
    from snes_harness import BUTTONS

    if step.get("load") is True:
        if state is None:
            raise ValueError("SNES reload needs --snes-state")
        snes.load_state(state)
        return
    frames, stable = step["frames"], step.get("stable", 1)
    buttons = step.get("press", [])
    period, held = step.get("pulse", frames), step.get("hold", 1 if "pulse" in step else frames)
    if not (1 <= stable <= frames <= 36000 and 1 <= held <= period <= frames):
        raise ValueError(f"invalid SNES frame bounds: {step}")
    if set(buttons) - BUTTONS.keys():
        raise ValueError(f"unknown SNES buttons: {buttons}")
    predicate = step.get("until")
    if predicate is None and held == frames:
        snes.press(*buttons)
        snes.run(frames)
        snes.release()
        return
    matches = 0
    try:
        for frame in range(frames):
            snes.press(*buttons) if frame % period < held else snes.release()
            snes.run()
            if predicate is not None:
                value = snes_value(snes, predicate)
                if type(value) is not bool:
                    raise ValueError(f"SNES wait needs a boolean predicate: {predicate}")
                matches = matches + 1 if value else 0
                if matches == stable:
                    return
        if predicate is not None:
            raise ValueError(f"timed out after {frames} frames waiting for {predicate}")
    finally:
        snes.release()


def run_snes(case, path, args, out):
    from snes_harness import Snes

    result = {"observations": {}, "errors": [], "artifacts": {}}
    with (out / "snes.log").open("w", encoding="utf-8") as log, redirect_stdout(log):
        result["artifacts"]["log"] = str(out / "snes.log")
        snes = None
        location = "fixture"
        try:
            snes = Snes(str(args.snes_rom))
            print(f"{snes.core_name}\nROM {args.snes_rom}\nState {args.snes_state}")
            if args.snes_state is not None:
                snes.load_state(args.snes_state)
            for phase in phases(case, path):
                location = phase["id"]
                for step in phase.get("snes", []):
                    print(f"{snes.frame}: {location}: {step}")
                    snes_step(snes, args.snes_state, step)
                checkpoint = result["observations"][location] = {}
                for metric in phase["check"]:
                    spec = case["observations"][metric]["snes"]
                    value = snes_value(snes, spec)
                    checkpoint[metric] = normalize(value, spec)
                    print(f"{snes.frame}: {location}/{metric}: {value!r} -> {checkpoint[metric]!r}")
                if phase.get("shot"):
                    shot = out / f"{location}-snes.png"
                    if snes.screenshot(shot) is None:
                        raise ValueError("core returned no screenshot")
                    result["artifacts"][f"{location} screenshot"] = str(shot)
        except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            result["errors"].append(f"{location}: {exc}")
            print(result["errors"][-1])
        finally:
            if snes is not None:
                snes.close()
    return result


def pr_commands(case, phase):
    return dict.fromkeys(case["observations"][metric]["pr"]["command"] for metric in phase["check"])


def pr_steps(case, path, out):
    steps = []
    for phase in phases(case, path):
        name = phase["id"]
        steps.extend(phase.get("pr", []))
        steps.append(f"ping event-replay/{name}")
        steps.extend(pr_commands(case, phase))
        if phase.get("shot"):
            steps.append(f"shot {(out / (name + '-pr.png')).as_posix()} 960")
    return steps


def read_pr(case, path, transcript, result):
    """Read only explicit checkpoint commands from the runner's transcript."""
    lines = [LOG_TIME.sub("", line) for line in transcript.splitlines()]
    markers = {line: i + 2 for i, line in enumerate(lines) if line.startswith("> ping event-replay/")}
    for phase in phases(case, path):
        name = phase["id"]
        replies = {}
        cursor = markers.get(f"> ping event-replay/{name}", len(lines))
        for command in pr_commands(case, phase):
            if lines[cursor:cursor + 1] != [f"> {command}"] or cursor + 1 >= len(lines):
                break
            replies[command] = lines[cursor + 1]
            cursor += 2
        checkpoint = result["observations"][name] = {}
        for metric in phase["check"]:
            spec = case["observations"][metric]["pr"]
            reply = replies.get(spec["command"])
            try:
                if reply is None:
                    raise ValueError(f"reply to {spec['command']!r} is missing")
                checkpoint[metric] = normalize(pr_value(reply, spec), spec)
            except ValueError as exc:
                result["errors"].append(f"{name}/{metric}: {exc}")


def configure_runner(runner, args, out):
    root = args.pr_game
    if root.parent.name.lower() == "common" and root.parent.parent.name.lower() == "steamapps":
        raise ValueError("--pr-game must be a dedicated test copy outside the Steam install")
    bep = root / "BepInEx"
    if not (root / "FINAL FANTASY VI.exe").is_file() or not bep.is_dir():
        raise ValueError(f"--pr-game does not have the FF6 executable and BepInEx: {root}")
    saves = out / "pr-saves"
    if args.pr_saves is None:
        saves.mkdir()
    else:
        live = Path(runner._saves_dir()).resolve()
        if args.pr_saves == live or live in args.pr_saves.parents or args.pr_saves in live.parents:
            raise ValueError("--pr-saves must be a prepared test fixture directory")
        if args.pr_saves in saves.parents:
            raise ValueError("the artifact directory must be outside the PR save fixture")
        shutil.copytree(args.pr_saves, saves)
    os.environ["PRKIT_FF6_DIR"] = str(root)
    runner.GAME, runner.BEP, runner.LOG, runner.SAVES = map(str, (root, bep, bep / "LogOutput.log", saves))
    runner.MAGICITE_DIR = str(root / "FINAL FANTASY VI_Data/StreamingAssets/Magicite")
    runner.SHELF = str(bep / "mod-shelf")
    runner.MAGICITE_CFG = str(bep / "config/silvris.magicite.cfg")
    runner.WARM_FILE = str(out / "warm-unused.json")
    runner.PORT = args.pr_port
    if not Path(runner.PY).is_file():
        runner.PY = sys.executable
    Path(runner.LOGS).mkdir(parents=True, exist_ok=True)
    return bep, saves


def run_pr(case, path, args, out):
    import test_batch as runner

    result = {"observations": {}, "errors": [], "artifacts": {}}
    config = case.get("pr", {})
    try:
        bep, saves = configure_runner(runner, args, out)
        minutes = config.get("minutes", 5)
        settings = {**config.get("settings", {}), "port": str(args.pr_port), "savesandbox": str(saves),
                    "minutes": str(minutes), "harness": "1"}
        name = f"event-replay-{uuid4().hex[:10]}"
        request = {"id": path, "from": case["scene"], "steps": pr_steps(case, path, out),
                   "fail": config.get("fail", runner.DEFAULT_FAIL)}
        run = {"name": name, "kind": "kit", "graphics": any(p.get("shot") for p in phases(case, path)),
               "minutes": minutes, "relaunches": 0, "connect": config.get("connect", 90),
               "set": settings, "requests": [request]}
        if run["graphics"] and any(char.isspace() for char in out.as_posix()):
            raise ValueError("PR screenshot paths cannot contain spaces")
        errors = runner.request_errors(request, run)
        if errors:
            raise ValueError("; ".join(errors))
        write_json(out / "pr-batch.json", {"name": name, "mod": "none", "runs": [run]})
        why = runner.take_batch_lock(max_wait=args.lock_wait)
        if why:
            raise ValueError(why)
        alternate = None
        owns_request = False
        try:
            if why := runner.wait_free(game_wait=60, wow_wait=0):
                raise ValueError(why)
            with socket.socket() as connection:
                connection.settimeout(1)
                if connection.connect_ex(("127.0.0.1", args.pr_port)) == 0:
                    raise ValueError(f"PR harness port {args.pr_port} is already in use")
            if req := config.get("request"):
                if not SLUG.fullmatch(req) or req == "prkit_test":
                    raise ValueError(f"invalid alternate PR request name {req!r}")
                alternate = bep / f"{req}.request"
                with alternate.open("x", encoding="ascii") as file:
                    owns_request = True
                    for key, value in settings.items():
                        file.write(f"{key}={value}\n")
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            report = runner.launch(run, stamp, SimpleNamespace(no_warm=True))
        except BaseException:
            runner.stop_ours("event replay interrupted")
            raise
        finally:
            try:
                if owns_request:
                    alternate.unlink(missing_ok=True)
            finally:
                runner.release_batch_lock()
        report_path = Path(runner.LOGS) / f"{stamp}_{name}.result.json"
        write_json(report_path, report)
        result["artifacts"]["batch result"] = str(report_path)
        if "skipped" in report:
            raise ValueError(report["skipped"])
        result["artifacts"]["game log"] = report["log"]
        transcript = Path(runner.LOGS) / f"{stamp}_{name}.harness.txt"
        result["artifacts"]["transcript"] = str(transcript)
        result["artifacts"]["launcher"] = str(transcript.with_name(f"{stamp}_{name}.launcher.txt"))
        result["saves"] = report["saves"]
        if report["saves"] != "unchanged":
            result["errors"].append(f"PR save fixture {report['saves']}")
        verdict = report["results"][0]
        if not verdict["ok"]:
            result["errors"].extend([verdict["step_failure"]] if verdict.get("step_failure") else
                                    (verdict.get("fail", [])[:3] or ["runner failed"]))
        read_pr(case, path, transcript.read_text(encoding="utf-8"), result)
        for phase in phases(case, path):
            if phase.get("shot"):
                name = phase["id"]
                shot = out / f"{name}-pr.png"
                if shot.is_file():
                    result["artifacts"][f"{name} screenshot"] = str(shot)
                elif verdict["ok"]:
                    result["errors"].append(f"{name}: PR screenshot is missing")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        result["errors"].append(str(exc))
    return result


def compare(case, path, snes, pr):
    rows = []
    for phase in phases(case, path):
        name = phase["id"]
        for metric, rule in phase["check"].items():
            row = {"checkpoint": name, "observation": metric}
            for side, result in zip(SIDES, (snes, pr)):
                try:
                    value = result["observations"][name][metric]
                    if rule.get("delta"):
                        before = result["observations"]["start"][metric]
                        if type(value) is not int or type(before) is not int:
                            raise ValueError("delta needs two integer observations")
                        value -= before
                    row[side] = value
                except (KeyError, ValueError) as exc:
                    row[f"{side}_error"] = str(exc) if isinstance(exc, ValueError) else "missing observation"
            if "expect" in rule:
                row["expected"] = rule["expect"]
            if any(side not in row for side in SIDES):
                row["status"] = "ERROR"
            elif len({json.dumps(row[key], sort_keys=True) for key in ("snes", "pr", "expected") if key in row}) > 1:
                row["status"] = "MISMATCH"
            else:
                row["status"] = "PASS"
            rows.append(row)
    if snes["errors"] or pr["errors"] or any(row["status"] == "ERROR" for row in rows):
        status = "ERROR"
    else:
        status = "MISMATCH" if any(row["status"] == "MISMATCH" for row in rows) else "PASS"
    return {"scene": case["scene"], "path": path, "status": status, "checks": rows, "snes": snes, "pr": pr}


def show(report):
    print(f"[{report['status']}] {report['scene']} / {report['path']}")
    for row in report["checks"]:
        if row["status"] != "PASS":
            values = ", ".join(f"{side.upper()} {row[side]!r}" if side in row else
                               f"{side.upper()} {row[f'{side}_error']}" for side in SIDES)
            expected = f", expected {row['expected']!r}" if "expected" in row else ""
            print(f"  [{row['status']}] {row['checkpoint']}/{row['observation']}: {values}{expected}")
    for side in SIDES:
        for error in report[side]["errors"]:
            print(f"  {side.upper()}: {error}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("--path", help="named path to run; defaults to all paths")
    parser.add_argument("--snes-rom", type=Path, required=True)
    parser.add_argument("--snes-state", type=Path)
    parser.add_argument("--pr-game", type=Path, required=True, help="dedicated FF6 PR test installation")
    parser.add_argument("--pr-saves", type=Path, help="prepared fixture directory, copied for each path")
    parser.add_argument("--pr-port", type=int, default=47811)
    parser.add_argument("--lock-wait", type=int, default=90, help="maximum seconds to wait for the PR batch lock")
    parser.add_argument("--out", type=Path, help="new artifact directory under build/test_logs by default")
    args = parser.parse_args(argv)
    try:
        case = json.loads(args.case.read_text(encoding="utf-8-sig"))
        validate(case)
        paths = (args.path,) if args.path else case["paths"]
        if any(path not in case["paths"] for path in paths):
            raise ValueError(f"unknown path {args.path!r}; choose from {', '.join(case['paths'])}")
        if not 1 <= args.pr_port <= 65535 or args.lock_wait < 1:
            raise ValueError("PR port and lock wait must be positive and the port at most 65535")
        if case.get("snes_state_required") and args.snes_state is None:
            raise ValueError("the case needs --snes-state")
        for attr in ("snes_rom", "snes_state", "pr_game", "pr_saves"):
            if (path := getattr(args, attr)) is not None:
                setattr(args, attr, path.resolve(strict=True))
        out = (args.out or PR / "build/test_logs" / f"event-replay-{uuid4().hex[:10]}").resolve()
        out.mkdir(parents=True)
    except (OSError, KeyError, TypeError, ValueError, re.error) as exc:
        parser.error(str(exc))

    reports = []
    for path in paths:
        folder = out / path
        folder.mkdir()
        snes = run_snes(case, path, args, folder)
        pr = run_pr(case, path, args, folder)
        report = compare(case, path, snes, pr)
        write_json(folder / "report.json", report)
        show(report)
        print(f"  {folder / 'report.json'}", flush=True)
        reports.append(report["status"])
    return 2 if "ERROR" in reports else int("MISMATCH" in reports)


if __name__ == "__main__":
    sys.exit(main())
