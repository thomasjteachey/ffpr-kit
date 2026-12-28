"""The PC test runner's batches: one build check, one install and as few game launches as possible
for many sessions' test requests, each answered with pass/fail and its decisive log lines.

    .venv/Scripts/python tools/test_batch.py <batch.json> [--no-build] [--no-install] [--only RUN] [--part A-B]
                                                          [--defer-restore] [--no-warm]
    .venv/Scripts/python tools/test_batch.py --build bnw|wc|bc     (the pre-flight build alone)
    .venv/Scripts/python tools/test_batch.py --check               (may a run start now? Wow.exe / the game / a warm game)
    .venv/Scripts/python tools/test_batch.py --cool                (stop the warm game, if one is up)
    .venv/Scripts/python tools/test_batch.py --restore             (the randomizer mod's test install restored, the mod back active)
    .venv/Scripts/python tools/test_batch.py --next QUEUE.txt      (take the queue's next line and print it: queue4.sh)
    .venv/Scripts/python tools/test_batch.py --estimate BATCH.json [--part A-B]   (seconds it should take)
    .venv/Scripts/python tools/test_batch.py --waits [HOURS]     (how long batches waited in line: test_batch_waits.jsonl)
    <batch.json> --no-early-stop                                 (every request runs, even when most fail)

A batch (JSON):
    {"name": "mod-1", "mod": "bnw",                         bnw | wc | bc | none (installed as is)
     "runs": [
       {"name": "selftests", "kind": "probe", "extra": "slot=new;sweep=0", "minutes": 8,
        "requests": [{"id": "cover", "from": "engine-checks", "pass": ["covered-hit self-test ok"], "fail": "..."}]},
       {"name": "shots", "kind": "harness", "graphics": true, "minutes": 30,
        "requests": [{"id": "monster-images", "from": "sprite-checks",
                      "steps": ["boot", "battle 367", "until scene battle 120", "wait 300", "shot C:/x/a.png 1280"],
                      "pass": ["..."], "fail": "..."}]},
       {"name": "seed", "kind": "wctest", "wctest": "seed=a;preset=moogle cup;check=snes_rules", "minutes": 10, "requests": [...]},
       {"name": "kit", "kind": "kit", "game": "ff6", "minutes": 15, "requests": [{"steps": [...]}]}]}

kinds: probe (probe_headless.ps1 -Extra; "until" optional), harness (probe_headless.ps1 -Extra harness=1, the mod's;
the requests' steps in order), wctest (probe_headless.ps1 -WcTest), live (-Live <dir>), kit (kit.py run
<game> --harness: the randomizer mod and other kit plugins; steps). A kit run on its "game" (ff4, ff5, ...) reads that
game's BepInEx log and locks and checks its save folder; any Pixel Remaster running blocks a launch.
"graphics": a graphics device (still no window).
"lean": less memory (kit.py run --lean / probe_headless.ps1 -Lean; docs/testing.md "Memory").
Steps are game_harness.py commands, plus "until <regex> [timeout s] [check <cmd>|logfile] [repeat <cmd>]": send
"state" (or <cmd>; or read the BepInEx log) until a reply matches (pressing <repeat> between checks), and the
macros boot, tofield, totitle, freefield, warpfree, killall, loadfield, sleep <s>. A step whose reply starts with
"error" or an "until" that times out fails its request; its remaining steps are skipped (the next request's steps
still run). Request options: keep_going, skip_to, fast_sleep (a "sleep N" ends once the log has a line for one of
the request's pass regexes it hadn't matched yet, plus 1.5 s), turbo (true or k 1-10: the harness's frame clock for
the request's own steps; also a run option), turbo_boot (default true: the way to a free field under turbo k 1;
false opts out; never with "timing"). docs/testing.md "Turbo, the frame clock".
A request passes when every "pass" regex matches the run's log or its harness replies and its "fail" regex
(default Exception|\\[Error, minus known noise) matches nothing.

Every launch: refused while Wow.exe or the game runs; the save folder is checksummed before and after (a test run
never saves: a change is reported loudly). Logs: pr/build/test_logs/<stamp>_<run>.log; results:
pr/build/test_logs/<stamp>_<batch>.json; summary prepended to pr/build/test_runs.md (newest first).

Speed (2026-11-20, "it shouldn't be lasting this long"):
- warm games: a harness/kit launch stays up after its run (the harness's "idle 10": the game quits by itself
  after 10 minutes with no client, or as soon as Wow.exe starts) and the next harness/kit run with the same
  kind, settings and installed files reuses it: "title" (back to the title), then its steps (a New Game: ~20 s
  instead of a ~90 s launch). build/test_logs/warm_game.json says which game; anything else (a probe, a seed-mod test,
  an install that changes files, setup/undo) stops it first. A game that dies mid-run is relaunched for the
  requests left (twice at most).
- boot polls: New Game from the moment the title is up (the harness asks again until the title takes it), the
  opening's warp watched, not slept on; polls every 0.25 s.
- the mod installs only when something changed: active already, with the built DLL, its data files and the Magicite
  folder the same as the installed ones, nothing is deployed (and a warm game stays up). The seed mod's bundle and the mod
  switch skip unchanged work inside deploy.sh / the seed mod's bundle script. --defer-restore (queue4.sh): seed and randomizer mods stay installed
  for the next batch, the queue's end puts the mod back (--restore).
- probes: "slot=new" (the mod probe) starts a New Game at once instead of slot=party's wait for the title's demo
  (~60 s sooner while no save loads headless); the probe's selftestmax default is 30 s.
- the line (test_batch.lock's wait tickets, 2026-11-29): shortest first with ageing (queue time + estimate, at most
  30 min ahead), estimates scaled by the batches' real times (test_batch_times.jsonl); waits logged
  (test_batch_waits.jsonl, --waits). The queue (build/batches/queue4.sh, --next): the shortest across every mod, its
  install included (a line passed over 3 times goes next). --part A-B runs requests A..B.
- early stop (2026-11-29): 10 failures in a row, or 8 that are 60% of the requests done, end the batch; its rest
  "not run: early stop"; "early_stop": false (or {"streak", "fails", "share"}) in a batch, or --no-early-stop.
- yield (2026-11-29): a "mod": "none" batch (the ROM-hack mod gates) with 5+ min of requests left lets a waiting batch of
  <= 10 min go first at a request boundary (its game quits; back in line right after; a new launch for the rest);
  "yield": false in a batch, or --no-yield.
- pre-flight (after the build, before any install or launch): the mod's offline suites (each mod's own rules tests and test_mod, test_snes_events
  and the like; PrKit.Tests when the kit
  changed), run when what they read changed, blocking only on failures not in their baseline; a request's
  "offline": [commands] instead; tools/magicite_check.py on the Magicite folders to be installed or copied in, and
  the installed folders checked for files two of them ship before each launch. A failure: nothing installed or
  launched, "failed (pre-flight)" in test_runs.md, exit 5.
"""
import argparse
import csv
import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import time

# (TEST_BATCH_PR: a copy of this file run from elsewhere against the project, e.g. while testing a new version)
PR = os.environ.get("TEST_BATCH_PR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(PR, "tools") not in sys.path:
    sys.path.insert(0, os.path.join(PR, "tools"))
GAME = r"D:\SteamLibrary\steamapps\common\FINAL FANTASY VI PR"
BEP = os.path.join(GAME, "BepInEx")
LOG = os.path.join(BEP, "LogOutput.log")
MAGICITE_DIR = os.path.join(GAME, "FINAL FANTASY VI_Data", "StreamingAssets", "Magicite")
SHELF = os.path.join(BEP, "mod-shelf")
MAGICITE_CFG = os.path.join(BEP, "config", "silvris.magicite.cfg")


def _saves_dir(game="ff6"):
    """a game's save folder (Documents/My Games/<its folder: FINAL FANTASY VI PR, ...>/Steam/<the Steam account's id>):
    FF6PR_SAVES (FF VI) or PRKIT_<ID>_SAVES, else the account folder there (the newest, if several), else the Steam
    folder itself. No user name or account id in the code: the kit is public (repo_publish refuses local user folders)."""
    env = os.environ.get("FF6PR_SAVES") if game == "ff6" else None
    env = env or os.environ.get(f"PRKIT_{game.upper()}_SAVES")
    if env:
        return env
    folder = "FINAL FANTASY VI PR" if game == "ff6" else _games().BY_ID[game].installdir
    steam = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), "Documents", "My Games",
                         folder, "Steam")
    try:
        ids = [d for d in os.listdir(steam) if d.isdigit() and os.path.isdir(os.path.join(steam, d))]
    except OSError:
        return steam
    return max((os.path.join(steam, d) for d in ids), key=os.path.getmtime) if ids else steam


def _games():
    from prkit import games   # (the installs on this PC: Steam's library list, PRKIT_<ID>_DIR)
    return games


SAVES = _saves_dir()

# The game the running run launches: FF VI, or a "kit" run's own "game" (ff4, ff5, ...). launch() sets it (and
# RUN_LOG) for the run's length; its process, BepInEx folder (log, locks), Magicite folder and save folder follow.
RUN_GAME = "ff6"


def run_game(run):
    """a run's game id: a "kit" run's "game" (ff6 if none), every other kind's FF VI. KeyError: no such game"""
    return _games().resolve_id(run.get("game", "ff6")) if run.get("kind") == "kit" else "ff6"


def game_dir(game=None):
    """a game's install folder (FF VI: GAME). FileNotFoundError: not installed here"""
    game = game or RUN_GAME
    return GAME if game == "ff6" else os.path.dirname(_games().get(game).bepinex)


def game_bepinex(game=None):
    return os.path.join(game_dir(game), "BepInEx")


def game_exe(game):
    """a game's process image name (FINAL FANTASY VI.exe, ...)"""
    return "FINAL FANTASY VI.exe" if game == "ff6" else _games().get(game).process + ".exe"


def pr_exes():
    """every Pixel Remaster's process image name: any of them running blocks a launch (the user plays it, or
    another run's game holds the harness port)"""
    return [game_exe(s.id) for s in _games().SPECS]
PY = os.path.join(PR, ".venv", "Scripts", "python.exe")
if not os.path.exists(PY) and os.environ.get("TEST_BATCH_PY"):
    PY = os.environ["TEST_BATCH_PY"]     # a worktree batch's runner without a .venv in the worktree: the main folder's
# (TEST_BATCH_LOGS: logs, summary and runner state elsewhere: an experiment that mustn't touch the real ones)
LOGS = os.environ.get("TEST_BATCH_LOGS") or os.path.join(PR, "build", "test_logs")
RUNS_MD = os.environ.get("TEST_BATCH_RUNS_MD") or (
    os.path.join(LOGS, "test_runs.md") if os.environ.get("TEST_BATCH_LOGS") else os.path.join(PR, "build", "test_runs.md"))
BASH = r"C:\Program Files\Git\bin\bash.exe"
PORT = 47811
PLUGINS = {"bnw": ("plugin/BnwPlugin", "BraveNewWorld.PR.dll", "BraveNewWorld"),
           "wc": ("plugin/WcPlugin", "WorldsCollide.PR.dll", "WorldsCollide"),
           "bc": ("plugin/BcPlugin", "BeyondChaos.PR.dll", "BeyondChaos")}
ACTIVE_MODS = ("BraveNewWorld", "WorldsCollide", "BeyondChaos", "TEdition")   # one plugin folder active at a time
DEFAULT_FAIL = r"Exception|\[Error"
# lines every run logs (not failures): Magicite's exporter signature warning
NOISE = re.compile(r"OnExportError\(System\.String, System\.Exception|unsupported parameter System\.Exception")

WARM_FILE = os.path.join(LOGS, "warm_game.json")
WARM_KINDS = ("harness", "kit")
WARM_IDLE_MIN = 10    # a warm game quits by itself after this long with no client
WARM_CAP_MIN = 120    # a warm launch's own limit (probe_headless.ps1 -Minutes / kit.py --minutes)
IDLE_MARK = "idle <minutes>".encode("utf-16-le")        # in a plugin DLL whose kit harness has "idle"
# ... and a "title" that works (the field's GotoTitle state behind a fade: the first one did nothing, 2026-11-20)
TITLE_MARK = "the field's GotoTitle".encode("utf-16-le")
HARNESS_MARK = "prkit-harness".encode("utf-16-le")      # in every plugin DLL with the kit harness
CREATE_BREAKAWAY_FROM_JOB, CREATE_NEW_PROCESS_GROUP, CREATE_NO_WINDOW = 0x01000000, 0x00000200, 0x08000000
POLL = 0.25           # seconds between an "until"'s checks


def say(*a):
    print(*a, flush=True)


# --- processes ----------------------------------------------------------------------------------------

def tasks(image):
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if image.lower() in l.lower()]


def game_processes(game=None):
    """[(image name, pid)] of a game's processes (game: ff4, ff5, ...), or of every Pixel Remaster's when None"""
    names = {game_exe(game).lower()} if game else {n.lower() for n in pr_exes()}
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return [(row[0], int(row[1])) for row in csv.reader(out.splitlines())
            if len(row) > 1 and row[0].lower() in names and row[1].strip().isdigit()]


def game_pids(game=None):
    """pids of a game's processes, or of every Pixel Remaster's (a warm game of any of them is one of these)"""
    return [pid for _, pid in game_processes(game)]


def pid_alive(pid):
    """a process with this id runs. Asked of Windows itself: tasklist, which this read until 2026-12-27, printed nothing
    for a moment that night, every holder of a test machine counted as dead, and three lanes were given to the next in
    line while their games ran (one was closed by the new holder's install)"""
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() != 87     # 87: no such process; anything else (5, access denied): it's there
    try:
        code = wintypes.DWORD()
        return not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value == 259   # 259: still running
    finally:
        k.CloseHandle(h)


def pid_started(pid):
    """when a live process started (epoch seconds), or None where that can't be told (tools/port.py's _pid_started)"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]   # creation, exit, kernel, user
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        return (t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) / 1e7 - 11644473600
    finally:
        k.CloseHandle(h)


def holds(pid, taken):
    """a lock taken at `taken` (epoch) by pid is still held: pid alive, not this process, and started no later than
    the lock was taken (+5 s): a pid reused after its holder died doesn't count (tools/port.py's _holds)"""
    if not pid or int(pid) == os.getpid() or not pid_alive(pid):
        return False
    started = pid_started(pid)
    if started is None:
        # Windows: a live pid this user can't open (System, csrss, services...) is no holder: a real one is this
        # user's python.exe (port.py's rule, 18:3x)
        return os.name != "nt"
    return taken is None or started <= taken + 5


def replace_retry(tmp, dst, tries=40):
    """os.replace, again for ~10 s while another process has dst open (Windows: PermissionError; two batches at
    once at 18:06 died on the pre-flight state file)"""
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return True
        except PermissionError:
            time.sleep(0.25)
    try:
        os.remove(tmp)
    except OSError:
        pass
    say(f"[batch] {dst} stayed busy: not written")
    return False


def kill_pid(pid):
    subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True)


def blocked():
    if tasks("Wow.exe"):
        return "Wow.exe is running (the user plays): wait"
    running = game_processes()
    if running:
        return f"{running[0][0]} is running"
    return None


def wait_free(game_wait=90, wow_wait=4 * 3600, warm=None):
    """None once nothing blocks a launch: a game still closing (the previous launch's: ~20 s) gets game_wait
    seconds; while Wow.exe runs (the user plays) the queue holds, checking every 30 s, up to wow_wait.
    warm: the warm game this run reuses (it doesn't block); any other warm game is stopped."""
    t = time.time()
    said = None
    while True:
        why = blocked()
        if not why:
            return None
        w = warm_load()
        if why.startswith("Wow") and w:
            cool("Wow.exe is running (the user plays)", w)
        elif w and game_pids() == [w["pid"]]:
            if warm and warm.get("pid") == w["pid"]:
                return None
            cool("a launch needs the game closed", w)
            continue
        waited = time.time() - t
        if why.startswith("Wow") and waited < wow_wait or not why.startswith("Wow") and waited < game_wait:
            if why != said:
                say(f"[batch] waiting: {why} ({time.strftime('%H:%M:%S')})")
                said = why
            time.sleep(30 if why.startswith("Wow") else 3)
            continue
        return why


# --- files --------------------------------------------------------------------------------------------

def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_stat(root, skip_dirs=("__pycache__",)):
    """{relative path: (size, mtime_ns)} of every file under root (scandir: no extra stat call on Windows)"""
    out = {}
    if not os.path.isdir(root):
        return out
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if e.name not in skip_dirs:
                                stack.append(e.path)
                        else:
                            st = e.stat(follow_symlinks=False)
                            out[os.path.relpath(e.path, root).replace(os.sep, "/")] = (st.st_size, st.st_mtime_ns)
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def tree_fp(*roots):
    h = hashlib.sha1()
    for root in roots:
        h.update(f"#{root}\n".encode("utf-8"))
        for k, (s, m) in sorted(tree_stat(root).items()):
            h.update(f"{k}|{s}|{m}\n".encode("utf-8"))
    return h.hexdigest()


def plugins_fp():
    """what a running game loaded: the plugin folders and the Magicite folder (sizes and times)"""
    return tree_fp(os.path.join(BEP, "plugins"), MAGICITE_DIR)


def mirror_same(src, dst):
    """Would robocopy /MIR src dst change nothing that matters? The same files with the same sizes, and the same
    content where the times differ (a porter run rewrites unchanged files). __pycache__ left out."""
    a, b = tree_stat(src), tree_stat(dst)
    if not a or a.keys() != b.keys():
        return False
    for k, (s, m) in a.items():
        s2, m2 = b[k]
        if s != s2:
            return False
        if abs(m - m2) > 2_000_000_000 and md5(os.path.join(src, k)) != md5(os.path.join(dst, k)):
            return False
    return True


def same_file(a, b):
    return os.path.exists(a) and os.path.exists(b) and os.path.getsize(a) == os.path.getsize(b) and md5(a) == md5(b)


def save_digest(game=None):
    """{file: (size, mtime, md5)} of a game's save folder (the running run's game's by default): test runs never save"""
    saves = SAVES if (game or RUN_GAME) == "ff6" else _saves_dir(game or RUN_GAME)
    d = {}
    for root, _, files in os.walk(saves):
        for n in files:
            p = os.path.join(root, n)
            st = os.stat(p)
            d[os.path.relpath(p, saves)] = (st.st_size, st.st_mtime_ns, md5(p))
    return d


def game_log(run):
    """the BepInEx log of the game a run launches: a "kit" run's own game's (its "game": ff4, ff5, ...; the install
    tools/prkit/games.py finds), every other run's FF VI's (LOG). KeyError/FileNotFoundError: no such game here."""
    game = run_game(run)
    return LOG if game == "ff6" else os.path.join(game_bepinex(game), "LogOutput.log")


RUN_LOG = LOG   # the log the running run's checks read (launch() points it at game_log(run), then back at LOG)


def log_size():
    try:
        return os.path.getsize(RUN_LOG)
    except OSError:
        return 0


def read_log(start=0):
    try:
        with open(RUN_LOG, encoding="utf-8", errors="replace", newline="") as f:
            f.seek(start)
            return f.read()
    except OSError:
        return ""


def read_log_lines(pos):
    """(complete new lines of the BepInEx log from byte pos, the position after them)"""
    try:
        with open(RUN_LOG, "rb") as f:
            f.seek(pos)
            data = f.read()
    except OSError:
        return [], pos
    end = data.rfind(b"\n")
    if end < 0:
        return [], pos
    return data[:end].decode("utf-8", errors="replace").splitlines(), pos + end + 1


def log_match(pos, rx):
    """(the first complete log line from byte pos that rx finds, the position after it), or (None, pos)"""
    try:
        with open(RUN_LOG, "rb") as f:
            f.seek(pos)
            data = f.read()
    except OSError:
        return None, pos
    at = pos
    for line in data.split(b"\n")[:-1]:      # (what follows the last newline is not complete yet)
        at += len(line) + 1
        text = line.decode("utf-8", errors="replace").rstrip("\r")
        if rx.search(text):
            return text, at
    return None, pos


# where the log line that ended the last step stands: two log waits in a row lose nothing when the game wrote both lines
# in one go (BepInEx writes its log every 2 s)
_after_match = [None]
ERR = re.compile(r"^\s*(?P<file>[^\s(][^(]*\.cs)\((?P<line>\d+),(?P<col>\d+)\): error (?P<code>\w+): (?P<msg>.*?)(?: \[.*\])?$")


def build(mod, deploy=False):
    """dotnet build -c Release of the mod's plugin (deploy: -p:Deploy=true, the csproj copies it into the
    game's plugin folder). -> (ok, [error lines], seconds)."""
    rel = PLUGINS[mod][0]
    t = time.time()
    quiet = os.path.join(PR, "build", "batches", "quiet.flag")
    said = False
    while os.path.exists(quiet) and time.time() - t < 3600:   # a timing-sensitive batch runs: no CPU load meanwhile
        if not said:
            say("[batch] waiting: build/batches/quiet.flag (no builds during timing checks)")
            said = True
        time.sleep(5)
    restored = os.path.exists(os.path.join(PR, rel, "obj", "project.assets.json"))
    args = ["dotnet", "build", "-c", "Release", "-nologo", "-v", "q"] + (["--no-restore"] if restored else []) + \
        (["-p:Deploy=true"] if deploy else [])
    p = subprocess.run(args, cwd=os.path.join(PR, rel),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    errs = []
    for line in (p.stdout + p.stderr).splitlines():
        m = ERR.match(line)
        if m:
            f = os.path.relpath(m["file"], PR) if os.path.isabs(m["file"]) else m["file"]
            e = f"{f.replace(os.sep, '/')}:{m['line']}: {m['code']} {m['msg']}"
            if e not in errs:
                errs.append(e)
    if restored and p.returncode != 0 and ("NETSDK1004" in p.stdout + p.stderr or "project.assets.json" in p.stdout + p.stderr):
        return build(mod, deploy) if os.path.exists(os.path.join(PR, rel, "obj", "project.assets.json")) and \
            os.remove(os.path.join(PR, rel, "obj", "project.assets.json")) is None else (False, ["restore needed"], time.time() - t)
    if errs:   # each broken file's owner (pr/OWNERS via tools/owners.py): the report says whom to tell
        try:
            import owners as OW
            rules, sessions = OW.load()
            errs = [f"{e}  [owner: {OW.describe(OW.owner_of(e.split(':', 1)[0], rules)[1], sessions)}]" for e in errs]
        except Exception:
            pass
    ok = p.returncode == 0 and not errs
    if not ok and not errs:
        errs = [l for l in (p.stdout + p.stderr).splitlines() if "error" in l.lower()][:10] or ["build failed (no error lines)"]
    return ok, errs, time.time() - t


def installed_mod():
    for m in ("bnw", "wc", "bc"):
        if os.path.isdir(os.path.join(BEP, "plugins", PLUGINS[m][2])):
            return m
    return None


def bc_installed():
    return os.path.exists(os.path.join(BEP, "bc_testinstall.json"))


def run_cmd(args, cwd=PR, timeout=900, env=None):
    if args and isinstance(args, list) and isinstance(args[0], str) and not os.path.isabs(args[0]) and ("/" in args[0] or "\\" in args[0]):
        exe = os.path.join(cwd or PR, args[0])
        for cand in (exe, exe + ".exe"):
            if os.path.isfile(cand):
                args = [cand] + list(args[1:])
                break
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       env=dict(os.environ, **env) if env else None,
                       stdin=subprocess.DEVNULL)
    return p.returncode, (p.stdout + p.stderr)


def bc_restore_if_installed():
    if bc_installed():
        rc, out = run_cmd([PY, "tools/bc_testinstall.py", "restore"])
        say(f"[batch] BC test install restored (rc {rc})")
        return out
    return ""


def wait_quiet(folder, quiet=20, max_wait=300, must=()):
    """Wait until nothing under folder changed for `quiet` seconds and the `must` files exist (a porter run
    rewrites mods/<Mod> in ~30 s; an install meanwhile mirrors half of it). -> None or a reason."""
    t = time.time()
    said = False
    while True:
        newest = max((m for _, m in tree_stat(folder).values()), default=0) / 1e9
        missing = [m for m in must if not os.path.exists(os.path.join(folder, m))]
        if not missing and time.time() - newest >= quiet:
            return None
        if time.time() - t > max_wait:
            return f"{folder} kept changing for {max_wait} s" + (f" (missing {missing})" if missing else "")
        if not said:
            say(f"[batch] waiting for {os.path.relpath(folder, PR)} to settle (a porter run?)")
            said = True
        time.sleep(5)


def crash_handler(game="ff6"):
    """a UnityCrashHandler64.exe of the game's own folder (other Unity games and harnesses run their own: a JRPG Rogue
    harness's held every FF6 batch for 300 s, 2026-12-03); any one counts when its path can't be read"""
    if not tasks("UnityCrashHandler64.exe"):
        return False
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-CimInstance Win32_Process -Filter \"Name='UnityCrashHandler64.exe'\" | ForEach-Object { $_.ExecutablePath }"],
                         capture_output=True, text=True).stdout
    paths = [l.strip() for l in out.splitlines() if l.strip()]
    if not paths:
        return True
    return any(os.path.normcase(p).startswith(os.path.normcase(game_dir(game))) for p in paths)


def probe_lock_held(game="ff6"):
    """BepInEx/probe_run.lock is there and its pid is alive (a dead run's lock, left behind, holds nothing: 12-10
    an install waited 300 s on one from 00:17 whose holder was long gone)"""
    lock = os.path.join(game_bepinex(game), "probe_run.lock")
    if not os.path.exists(lock):
        return False
    try:
        with open(lock, encoding="ascii", errors="replace") as f:
            other = int((f.read().strip() or "0").split()[0])
    except (OSError, ValueError):
        return True
    return bool(other) and pid_alive(other)


def game_gone(quiet=10, max_wait=300, game="ff6"):
    """None once no game process (FINAL FANTASY VI.exe), no crash handler of its own and no BepInEx/probe_run.lock for `quiet` s
    straight (a closing game, its crash handler or the launcher's cleanup still held Magicite/<Mod> when
    another batch's install moved it, 17:04, 2026-11-20), else why not"""
    t0, since = time.time(), None
    while time.time() - t0 < max_wait:
        busy = game_pids(game) or crash_handler(game) or probe_lock_held(game)
        if busy:
            since = None
        else:
            since = since or time.time()
            if time.time() - since >= quiet:
                return None
        time.sleep(1)
    return f"the game (or its crash handler / the probe's lock) didn't go for {max_wait} s"


PORT_LOCKS = {"bnw": ["mods/BraveNewWorld.porting", "build/bnw_port.lock"], "bc": ["mods/BeyondChaos.porting"],
              "wc": [], "ted": ["mods/TEdition.porting"]}


def port_busy(mod):
    """a port of the mod's folder under way (tools/port.py's mods/<Mod>.porting, its owner.txt's pid alive; the mod
    lead's port lock file): the folder's next state isn't there yet"""
    for rel in PORT_LOCKS.get(mod, []):
        p = os.path.join(PR, *rel.split("/"))
        if not os.path.exists(p):
            continue
        owner = os.path.join(p, "owner.txt") if os.path.isdir(p) else p
        try:
            with open(owner, encoding="utf-8", errors="replace") as f:
                m = re.search(r"^pid (\d+)", f.read(), re.M)
            taken = os.path.getmtime(owner)
        except OSError:
            m, taken = None, None
        if m and not holds(int(m[1]), taken):
            continue   # its holder is gone, or its pid is another process's now (port.py takes such a lock over)
        return rel
    return None


def wait_port(mod, max_wait=1800):
    t0, said = time.time(), False
    while time.time() - t0 < max_wait:
        held = port_busy(mod)
        if not held:
            return None
        if not said:
            say(f"[batch] waiting: {held} (a port of {mod} is under way)")
            said = True
        time.sleep(5)
    return f"{port_busy(mod)} held for {max_wait} s"


def built_dll(mod):
    return os.path.join(PR, PLUGINS[mod][0], "bin", "Release", "net6.0", PLUGINS[mod][1])


def magicite_cfg_ok():
    try:
        with open(MAGICITE_CFG, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return True   # deploy.sh only edits one that exists
    return not re.search(r"^Import Directory", text, re.M) or \
        re.search(r"^Import Directory = %StreamingAssets%/Magicite\s*$", text, re.M) is not None


def install_state(mod):
    """-> ("active" | None, why): the mod is the active mod and what an install would put there is there
    already (the built DLL, its data and dialog JSON files, the Magicite folder): nothing to deploy. The seed mod and the randomizer mod
    always go through their installers (deploy.sh / the bundle script skip unchanged work themselves)."""
    if mod != "bnw":
        return None, f"{mod}: its installer decides"
    if bc_installed():
        return None, "BC's test install is in place"
    _, dll, name = PLUGINS[mod]
    plug = os.path.join(BEP, "plugins", name)
    if not os.path.isdir(plug):
        return None, f"{name} isn't the active mod"
    others = [o for o in ACTIVE_MODS if o != name and os.path.isdir(os.path.join(BEP, "plugins", o))]
    if others:
        return None, f"{', '.join(others)} active too"
    if not same_file(built_dll(mod), os.path.join(plug, dll)):
        return None, "the DLL changed"
    for f in ("bnw_data.json", "bnw_dialog.json"):
        src = os.path.join(PR, "mods", "BraveNewWorld", f)
        if os.path.exists(src) and not same_file(src, os.path.join(plug, f)):
            return None, f"{f} changed"
    if not mirror_same(os.path.join(PR, "mods", "BraveNewWorld"), os.path.join(MAGICITE_DIR, name)):
        return None, "the Magicite folder differs"
    if not magicite_cfg_ok():
        return None, "Magicite's import directory isn't the standard one"
    return "active", "unchanged"


def deploy(mod):
    # a snapshot of deploy.sh beside it (its paths come from its own folder): bash reads a script as it runs,
    # and an edit to deploy.sh mid-install broke one ("syntax error near unexpected token", 2026-11-20)
    snap = os.path.join(PR, "tools", ".deploy_test_batch.sh")
    shutil.copyfile(os.path.join(PR, "tools", "deploy.sh"), snap)
    return run_cmd([BASH, "tools/.deploy_test_batch.sh", f"--{mod}", "--pc"], env={"DEPLOY_NO_BUILD": "1"})


def copy_built(mod):
    """the batch's build into the game's plugin folder, as the csproj's Deploy target copies it (the DLL; the mod:
    its data and dialog JSON; the seed mod: its flags JSON): the install is the build the batch checked, without a second
    build (11-20 s, 2026-11-20). -> None or why not"""
    _, dll, name = PLUGINS[mod]
    dst = os.path.join(BEP, "plugins", name)
    built = built_dll(mod)
    if not os.path.exists(built):
        return f"no built {dll} ({built})"
    files = [built]
    if mod == "bnw":
        files += [os.path.join(PR, "mods", "BraveNewWorld", f) for f in ("bnw_data.json", "bnw_dialog.json")]
    elif mod == "wc":
        files.append(os.path.join(PR, "plugin", "WcPlugin", "wc_flags.json"))
    os.makedirs(dst, exist_ok=True)
    for f in files:
        if os.path.exists(f):
            shutil.copy2(f, dst)
    return None if md5(built) == md5(os.path.join(dst, dll)) else "the installed DLL differs from the build's"


def install(mod, built=True):
    """Install the mod on the PC (the others set aside), unless what it would install is there already.
    -> (ok, text); text starts with "[batch] blocked:" when the game couldn't be closed for it."""
    why = wait_port(mod)
    if why:
        return False, f"[batch] blocked: {why}"
    if mod == "bnw":
        why = wait_quiet(os.path.join(PR, "mods", "BraveNewWorld"), quiet=3, must=("bnw_data.json", "port_report.txt"))
        if why:
            return False, why
    where, why = install_state(mod)
    if where == "active":
        return True, f"[batch] {mod}: the installed files are the build's: nothing to install"
    # something to change: the game must be closed (a warm game is stopped), and gone for 10 s
    blocked_why = wait_free() or game_gone()
    if blocked_why:
        return False, f"[batch] blocked: {blocked_why}"
    out = bc_restore_if_installed() if mod != "bc" else ""
    if mod in ("bnw", "wc"):
        where, why2 = install_state(mod)
        if where == "active":
            return True, out + f"\n[batch] {mod}: unchanged after BC's restore"
        out += f"[batch] {mod}: installing ({why2})\n"
        # deploy.sh switches the mods' folders and mirrors the data without building (DEPLOY_NO_BUILD); then the
        # batch's own build is copied in (a batch run --no-build builds here first): what the batch checked is what
        # runs, and a file saved since can't slip in (before 2026-11-20 18:3x: a second, -p:Deploy=true build)
        if not built:
            bok, errs, _ = build(mod)
            if not bok:
                return False, out + "\n[batch] build FAILED:\n  " + "\n  ".join(errs)
        rc, o = deploy(mod)
        out += o
        ok = rc == 0 and " error " not in o
        if ok:
            why = copy_built(mod)
            if why:
                ok = False
                out += f"\n[batch] {why}"
            else:
                out += f"\n[batch] {mod}: the batch's build installed (DLL {md5(built_dll(mod))[:8]})"
        return ok, out
    if mod == "bc":
        # --dev: the baselines and the Magicite folder only (seconds), all the randomizer mod's test install uses; a bare bundle script builds
        # the whole player bundle (Python + Pillow, 2-3 min), which a launch that needs it builds in its own setup
        rc1, o1 = run_cmd([PY, "tools/bc_bundle.py", "--dev"])
        # (QA, 11-21 03:3x) a randomizer mod batch after a randomizer mod batch (--defer-restore keeps the test install) found its own
        # install refused ("already installed for a test: restore first"), so a release-gate batch never ran
        o1 += bc_restore_if_installed()
        rc2, o2 = run_cmd([PY, "tools/bc_testinstall.py", "install"])
        return rc1 == 0 and rc2 == 0, out + o1 + o2
    return True, out


def restore():
    """The PC's usual state: the randomizer mod's test install restored, the mod active (after seed and randomizer mod batches; queue.sh at its end)."""
    if not bc_installed() and installed_mod() == "bnw":
        return True, "[batch] BNW is active already"
    ok, text = install("bnw", built=os.path.exists(built_dll("bnw")))
    if bc_installed():   # (install restores the randomizer mod first only when it has something to change)
        why = wait_free()
        if why:
            return False, f"[batch] blocked: {why}"
        text += bc_restore_if_installed()
        ok, t2 = install("bnw", built=os.path.exists(built_dll("bnw")))
        text += t2
    return ok and installed_mod() == "bnw", text


def data_hash(mod):
    """the installed Magicite folder of the mod (sizes and times), short: with the DLL's md5 it names the install"""
    if mod not in PLUGINS:
        return "-"
    d = os.path.join(MAGICITE_DIR, PLUGINS[mod][2])
    return tree_fp(d)[:8] if os.path.isdir(d) else "-"


def dll_md5(mod):
    if mod not in PLUGINS or not PLUGINS[mod][1]:
        return "-"
    p = os.path.join(BEP, "plugins", PLUGINS[mod][2], PLUGINS[mod][1])
    return md5(p)[:8] if os.path.exists(p) else "-"


# --- the warm game -------------------------------------------------------------------------------------

def warm_load():
    """The warm game's state (build/test_logs/warm_game.json) while its process lives, else None."""
    try:
        with open(WARM_FILE, encoding="utf-8") as f:
            w = json.load(f)
    except (OSError, ValueError):
        return None
    if not w.get("pid") or w["pid"] not in game_pids():
        warm_clear()
        return None
    return w


def warm_save(w):
    tmp = WARM_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(w, f, indent=1)
    replace_retry(tmp, WARM_FILE)


def warm_clear():
    try:
        os.remove(WARM_FILE)
    except OSError:
        pass


def warm_allowed(run, opts=None):
    return (run["kind"] in WARM_KINDS and not getattr(opts, "no_warm", False) and not run.get("no_warm")
            and not run.get("setup") and not run.get("undo") and os.environ.get("TEST_BATCH_NO_WARM") != "1")


def warm_mismatch(w, run, fp=None):
    """None when the warm game can take this run, else why not"""
    if run["kind"] != w.get("kind"):
        return f"a {run['kind']} run (the warm game is a {w.get('kind')} launch)"
    if run["kind"] == "kit" and run.get("game", "ff6") != w.get("game", "ff6"):
        return f"another game ({run.get('game')})"
    if run.get("graphics") and not w.get("graphics"):
        return "the run needs graphics"
    if run.get("graphics") is False and w.get("graphics"):
        return 'the run says "graphics": false (a game that renders nothing)'
    if run.get("fresh"):
        return 'the run asks for a fresh launch ("fresh": true)'
    if (run.get("extra") or "") != (w.get("extra") or "") or (run.get("set") or {}) != (w.get("set") or {}):
        return "other launch settings"
    if run.get("setup") or run.get("undo"):
        return "the run has setup/undo"
    if installed_mod() != w.get("mod"):
        return "another mod is installed"
    if (fp or plugins_fp()) != w.get("fp"):
        return "the installed plugins or Magicite folder changed"
    if time.time() + int(run.get("minutes", 15)) * 60 > w.get("deadline", 0):
        return "not enough time left in its launch"
    return None


def cool(why, w=None):
    """Stop the warm game (its "quit", then the process), and let its launcher clean up (steam_appid.txt, lock)."""
    w = w or warm_load()
    if not w:
        warm_clear()
        return
    say(f"[batch] stopping the warm game (pid {w['pid']}): {why}")
    try:
        h = Harness(connect_timeout=5, timeout=15)
        try:
            h.ask("quit")
        finally:
            h.close()
    except (OSError, ConnectionError):
        pass
    end = time.time() + 30
    while time.time() < end and w["pid"] in game_pids():
        time.sleep(1)
    if w["pid"] in game_pids():
        kill_pid(w["pid"])
    end = time.time() + 20
    while time.time() < end and pid_alive(w.get("launcher_pid")):
        time.sleep(0.5)
    warm_clear()


def harness_has_idle(kind):
    """Does the harness that will answer support "idle" (so a game may be kept warm)? The plugin DLLs say:
    the mod's for its harness runs; any kit plugin's for kit runs (the reply to "idle" decides in the end)."""
    if kind == "harness":
        dlls = [os.path.join(BEP, "plugins", "BraveNewWorld", PLUGINS["bnw"][1])]
    else:
        dlls = [os.path.join(r, n) for r, _, fs in os.walk(os.path.join(BEP, "plugins")) for n in fs if n.endswith(".PR.dll")]
    for p in dlls:
        try:
            with open(p, "rb") as f:
                data = f.read()
        except OSError:
            continue
        if HARNESS_MARK in data and IDLE_MARK in data and TITLE_MARK in data:
            return True
    return False


# --- the harness -------------------------------------------------------------------------------------

class Harness:
    def __init__(self, connect_timeout, timeout=150, alive=None):
        """alive: a function that says False once waiting is pointless (the launcher ended)"""
        end = time.time() + connect_timeout
        while True:
            try:
                self.s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
                break
            except OSError:
                if time.time() > end or (alive and not alive()):
                    raise
                time.sleep(1)
        self.s.settimeout(timeout)
        self.f = self.s.makefile("r", encoding="utf-8", newline="\n")
        self.other_since, self.other_key = None, None
        self.watch = False   # set while the runner itself navigates (run_steps: boot and tofield steps; totitle)

    def ask(self, line):
        self.s.sendall((line + "\n").encode("utf-8"))
        r = self.f.readline()
        if not r:
            raise ConnectionError("the game closed the connection")
        r = r.rstrip("\n")
        if line == "state":
            self.watch_stuck(r)
        return r

    def watch_stuck(self, r):
        if not getattr(self, "watch", True):
            self.other_since = self.other_key = None
            return
        m = re.search(r"scene (\w+); map (\d+);", r)
        if not m or m.group(1) != "other" or "MainGame" not in r or "title window" in r:
            self.other_since = self.other_key = None
            return
        now = time.time()
        if m.group(2) != self.other_key:
            self.other_since, self.other_key = now, m.group(2)
            return
        limit = STUCK_OTHER_MAP0 if m.group(2) == "0" else STUCK_OTHER
        if now - self.other_since > limit:
            self.other_since = now
            raise GameStuck(f"the game has been between scenes (scene other, map {m.group(2)}) for {limit} s: stuck")

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


# until <regex> [timeout s] [check <cmd>] [every <s>] [repeat <cmd>]: send <check> (default "state") until a reply
# matches; "every": seconds between checks (and repeats: e.g. a press every 2 s)
UNTIL = re.compile(r"^until\s+(?P<re>.+?)(?:\s+(?P<t>\d+))?(?:\s+check\s+(?P<chk>.+?))?(?:\s+every\s+(?P<ev>[\d.]+))?(?:\s+repeat\s+(?P<rep>.+))?$")
# "boot": from the run's start to a free field with a party (messages skipped): a NEW GAME, warped off the
# opening to map 112 (the mod's AI tests' quiet map). On this PC no save got past the title headless (2026-11-20:
# "load" = the in-game load does nothing there, "load <slot> title" = the title's LoadAsync reads the save and
# stalls); ~74 s after the title its idle demo plays the opening on map 609 and looks like a loaded field.
# "loadfield" (the newest party save, 3 tries) is kept for a machine whose saves load.
# (the title screen's idle demo runs on a field: "state" says "title window" while the title is up)
# Since 2026-11-20 (speed): "newgamego" asks from the moment the title is up (no fixed 25 s), "warpfree" watches
# the opening carry the party off instead of sleeping, "freefield" wants 1.5 s of free field.
FREE_RX = r"scene field(?!.*title window)(?!.*; script )"
FREE_FIELD = rf"until {FREE_RX} 120"   # (kept for batch files that name it)
QUIET_MAP = (112, 1)
# a battle ended and the party back on the quiet map, settled (after a battle the New Game's opening can
# move the party on: the next "battle" right at the victory's field threw an NRE, 2026-11-20: warpfree watches)
END_BATTLE = ["killall", "until scene field 180 repeat press action", "warpfree"]
# (from anywhere: "totitle" waits for a starting game's title, or takes a game on a field or in a battle back to it;
# a request starting with "boot" after another one in the same launch used to wait 240 s for a title that never came)
BOOT = ["totitle", "newgamego", "skipmsg on", "newfield", "warpfree", "freefield"]
# a run's "boot": "save": the newest save with 3+ in its party loaded at the title instead (PrKit ModSaves.LoadAtTitle,
# runner-saveload 2026-11-20: a free field 15-25 s after the title with a Lv 46-66 party; the run's extra may point
# the save folder at a copy: "savesandbox=<dir>")
BOOT_SAVE = ["totitle", "titlesettle", "skipmsg on", "load party",
             r"until scene field; map [1-9]\d*;(?!.*title window) 60", "freefield"]
# a run's "boot": "wc": a mod with its own start on the kit harness (testing.md "WC on the kit harness"): New Game only
# once the title has settled, then the mod's own start on map 119; never the vanilla opening's warps
BOOT_WC = ["until scene title 240", "skipmsg on", "sleep 12", "newgame",
           r"until scene field; map 119;(?!.*; script ) 180 every 1 repeat press action", "freefield", "skipmsg on"]
BOOTS = {"newgame": BOOT, "save": BOOT_SAVE, "wc": BOOT_WC}
FRAME = re.compile(r"^frame \d+; ")


STUCK_OTHER = 30        # s of "scene other" on one map in a running game (a map change, a battle's start: <= 6 s)
STUCK_OTHER_MAP0 = 90   # map 0: a New Game or a load on its way (a self-test 11-20: 61 s once)


def settle(h, transcript, limit=120):
    """a running game between scenes: wait until it lands (field, battle, title); Harness.watch_stuck gives it up
    when it doesn't"""
    end = time.time() + limit
    while time.time() < end:
        r = h.ask("state")
        if "scene field" in r or "scene battle" in r or "title window" in r or "MainGame" not in r:
            return r
        time.sleep(POLL)
    raise GameStuck(f"the game didn't land on a field, battle or title in {limit} s")


class GameStuck(Exception):
    """the game can't be brought back to a free field (a battle that never ends: a boss its script holds at 0 HP):
    this launch is given up and the requests left get a new one"""


def stamp_key(ts):
    """A save's TimeStamp ("03/06/2022 04:55:32", "6/11/2022 11:07:07 AM") as a sortable tuple."""
    m = re.match(r"(\d+)/(\d+)/(\d+) (\d+):(\d+):(\d+)(?: ([AP]M))?", ts)
    if not m:
        return (0,)
    mo, d, y, h, mi, s = (int(x) for x in m.groups()[:6])
    if m[7] == "PM" and h < 12:
        h += 12
    if m[7] == "AM" and h == 12:
        h = 0
    return (y, mo, d, h, mi, s)


OPENING = re.compile(r"(Wedge|Biggs)")   # the opening's party (its event scripts start on load)


def party_slot(slots):
    """The newest save with 3+ in its party, not the opening's (Terra, Biggs, Wedge: an event script
    starts as soon as it loads), from the harness's "slots" reply."""
    best = None
    for part in slots.split(" | "):
        m = re.match(r"(\d+): (\S+ \S+(?: [AP]M)?) .*\[(.*)\]$", part.strip())
        if not m:
            continue
        members = [x for x in m[3].split(", ") if x.strip()]
        if OPENING.search(m[3]):
            continue
        if len(members) >= 3 and (best is None or stamp_key(m[2]) > best[1]):
            best = (int(m[1]), stamp_key(m[2]))
    return best[0] if best else None


def to_field(h, transcript, boot=None):
    """"tofield": from wherever the run is (title, a battle, the field) to a free field."""
    boot = boot or BOOT
    r = h.ask("state")
    transcript.append(f"  ~ tofield from: {r}")
    if "scene other" in r and "MainGame" in r and "title window" not in r:
        # between scenes in a running game (a New Game or load just asked, a map change): it lands first
        starting = "scene other; map 0;" in r
        r = settle(h, transcript)
        transcript.append(f"  ~ landed: {r[:200]}")
        if starting and "scene field" in r:
            # a New Game / load on its way: the boot's steps after the one that starts it, not a new boot
            k = next((j for j, x in enumerate(boot) if x in ("newgamego", "load party", "loadfield")), None)
            if k is not None:
                return boot[k + 1:]
    if "title window" in r or r.startswith("error") or "scene field" not in r and "scene battle" not in r:
        return boot
    if "map 609;" in r and "script sc_e_0001" in r:
        # the title's idle demo (or the opening): back to the title (a press ends the demo), then the boot
        return ["until title window 60 repeat press action"] + boot[1:]
    if "scene battle" in r:
        lost = re.search(r"battle phase Lose\w*", r)
        # once: a battle that doesn't end here won't end for the next request either (a batch, 2026-11-20: every later
        # request spent 3 minutes pressing at the same boss)
        for st in ("killall", "until scene field 90 repeat press action"):
            ok, fail = run_step(h, st, transcript)
            if not ok:
                raise GameStuck(f"the battle doesn't end ({fail})")
        if lost:
            transcript.append("  ~ the party lost (game over): its field is broken, a new boot")
            return boot
        return ["warpfree"]
    return ["skipmsg on", "freefield"]


def to_title(h, transcript):
    """"totitle": back to the title screen (a warm game's next request starts there, as a launch's would)"""
    r = h.ask("state")
    transcript.append(f"  ~ totitle from: {r}")
    if "title window" in r:
        return True, None
    if "scene field" not in r and "scene battle" not in r:
        if "MainGame" not in r:
            # still starting: the title comes by itself
            return run_step(h, "until title window 240", transcript)
        # a running game between scenes: it lands first (a title asked mid-load wedged a batch, 11-21)
        r = settle(h, transcript)
        transcript.append(f"  ~ landed: {r[:200]}")
        if "title window" in r:
            return True, None
    if "map 609;" in r and "title window" not in r:
        # the title's idle demo (the opening on map 609): a press ends it. A real New Game's opening is on map 609 too:
        # no title comes then, and "title" below takes it back
        ok, _ = run_step(h, "until title window 15 every 1 repeat press action", transcript)
        if ok:
            return True, None
        r = h.ask("state")
    if "scene battle" in r:
        for st in ("killall", "until scene field 90 repeat press action"):
            ok, fail = run_step(h, st, transcript)
            if not ok:
                return False, fail
    r = h.ask("title")
    transcript.append(f"> title\n{r}")
    if r.startswith("error"):
        return False, f"'title': {r}"
    return run_step(h, "until title window 60", transcript)


TURBO_BOOT = 1      # the harness's frame clock ("turbo k") on the way to a free field (boot, tofield)
TITLE_SETTLE = 12   # seconds after the title appears before New Game (the probe's proven delay; 25 s worked too)


def new_game_go(h, transcript, ctx=None):
    """New Game from the title: TITLE_SETTLE s after the title window appeared (asked in its first seconds, the
    title holds it unanswered until its attract demo ~74 s later: live, 2026-11-20, "2 tries, 75.1 s"; at 25 s:
    "1 try, 1.6 s"), before that demo (a title state of NewGame or the opening's field before we asked: a press ends
    it, then the wait again). A harness that answers at once (older ones) is asked again after 5 s."""
    t0 = time.time()
    seen, sent, last = None, 0.0, None
    seen_frame = None   # the frame the title was first seen on (turbo: its settle in frames)
    while time.time() - t0 < 180:
        st = h.ask("state")
        if FRAME.sub("", st) != last:
            transcript.append(f"  ~ state: {st}")
            last = FRAME.sub("", st)
        title = "title window" in st
        if sent and not title and re.search(r"scene (other|field|battle)", st):
            transcript.append(f"  ~ new game under way ({time.time() - t0:.1f} s)")
            return True, None
        if not sent and (re.search(r"title window \(NewGame\)", st) or (not title and "map 609;" in st)):
            # the title's attract demo: a press ends it, then the title's wait again
            transcript.append(f"> press action\n{h.ask('press action')}  (the title's demo)")
            seen = seen_frame = None
            time.sleep(1)
            continue
        if not title:
            time.sleep(POLL)
            continue
        seen = seen or time.time()
        frame = frame_of(st)
        seen_frame = seen_frame if seen_frame is not None else frame
        apply_fast(h, ctx, transcript)   # (the config exists from the title on)
        k = (ctx or {}).get("turbo_now") or 0
        if k and frame is not None and seen_frame is not None:
            # turbo (the frame clock): the title's settle is game time, TITLE_SETTLE s = TITLE_SETTLE*60/k frames
            # (the title runs ~850 frames a second then: ~1 s instead of 12), 1 s at least
            settled = frame - seen_frame >= TITLE_SETTLE * 60 / k and time.time() - seen >= 1
        else:
            settled = time.time() - seen >= TITLE_SETTLE
        if not settled or time.time() - sent < 5:
            time.sleep(POLL)
            continue
        if ctx is not None and not sent:
            ctx["stale_map"] = map_of(st)
        r = h.ask("newgame")
        sent = time.time()
        transcript.append(f"> newgame\n{r}")
        if r.startswith("error") and "didn't take" in r:
            return False, f"'newgame': {r}"
        if r.startswith("error"):
            # "no title window": the title's demo started meanwhile (QA, 2026-11-20): end it, the wait again
            transcript.append(f"> press action\n{h.ask('press action')}  (the title's demo?)")
            sent, seen, seen_frame = 0.0, None, None
            time.sleep(1)
    return False, "the title didn't take New Game (180 s)"


MAP_RX = re.compile(r"; map (\d+);")


FRAME_RX = re.compile(r"^frame (\d+); ")


def frame_of(state):
    m = FRAME_RX.match(state)
    return int(m[1]) if m else None


def map_of(state):
    m = MAP_RX.search(state)
    return int(m[1]) if m else -1


def new_field(h, transcript, ctx, timeout=240):
    """"newfield": the New Game's first field. A warm game back at the title still says the last game's map until
    the new one loads (live, 2026-11-20: "map 112" at once, a warp then, and the battle after it found no field):
    a field whose map differs from the one shown before New Game, or any field after 20 s."""
    stale = (ctx or {}).get("stale_map", 0)
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        r = h.ask("state")
        if FRAME.sub("", r) != last:
            transcript.append(f"  ~ state: {r}")
            last = FRAME.sub("", r)
        if "scene field" in r and "title window" not in r and map_of(r) > 0 and (map_of(r) != stale or time.time() - t0 >= 20):
            transcript.append(f"  ~ the new game's field (map {map_of(r)}, {time.time() - t0:.1f} s)")
            return True, None
        time.sleep(POLL)
    return False, f"no new game's field in {timeout} s (last state: {last[:300] if last else '-'})"


def watch_map(h, m, secs, transcript):
    """Stays the party on map m with no script for secs? -> (True, None) or (False, the state that says not)"""
    end = time.time() + secs
    last = None
    while time.time() < end:
        r = h.ask("state")
        if FRAME.sub("", r) != last:
            transcript.append(f"  ~ state: {r}")
            last = FRAME.sub("", r)
        if f"map {m};" not in r or "; script " in r or "scene field" not in r:
            return False, r
        time.sleep(POLL)
    return True, None


def warp_free(h, transcript, ctx=None):
    """off the opening to the quiet map; the opening's script carries the party off once, a moment after the
    first landing (2026-11-20 transcripts: within 4 s): watched 5 s, then 2 s after a pull. At speed 4 meanwhile
    (the opening's and the map's arrival scripts), speed 1 after."""
    m, p = QUIET_MAP
    r0 = h.ask("state")
    if "scene field" in r0 and "map 609;" in r0 and "; script " not in r0 and "title window" not in r0:
        t0 = time.time()
        while time.time() - t0 < 60:   # three games at once on a laptop: 20 s cut the opening short
            r0 = h.ask("state")
            if "scene field" in r0 and map_of(r0) not in (609, -1):
                transcript.append(f"  ~ warpfree: the opening's own map change landed first (map {map_of(r0)}, "
                                  f"{time.time() - t0:.1f} s)")
                break
            time.sleep(POLL)
        else:
            transcript.append("  ~ warpfree: no map change from 609 in 60 s: warping")
    sped = False
    try:
        r = h.ask("speed 4")
        sped = r.startswith("time scale")
        transcript.append(f"> speed 4\n{r}")
        pulled = False
        ends = []   # where each failed try ended: (map, the script running there)
        for attempt in range(5):
            before = map_of(h.ask("state"))
            ok, fail = run_step(h, f"warp {m} {p}", transcript)
            if ok and before == m:
                # on the quiet map already (or a stale reading): the warp must show (a load, a script) first
                run_step(h, r"until scene other|; script  10", transcript)
            if ok:
                ok, fail = run_step(h, rf"until scene field; map {m};(?!.*; script ) 40", transcript)
            if ok:
                stay, r = watch_map(h, m, 2 if pulled else 5, transcript)
                if stay:
                    return True, None
                pulled = True
                transcript.append(f"  warp try {attempt + 1}: carried off map {m}")
            else:
                transcript.append(f"  warp try {attempt + 1}: {fail}")
                time.sleep(1)
            now = h.ask("state")
            sc = re.search(r"; script (\S+)", now)
            ends.append((map_of(now), sc.group(1) if sc else None))
            last = ends[-3:]
            if len(last) == 3 and len({e[0] for e in last}) == 1 and last[0][0] not in (None, -1, m):
                scripts = sorted({e[1] for e in last if e[1]})
                return False, (f"the party is pulled back to map {last[0][0]} after every warp to map {m} ({len(ends)} tries"
                               f"{'; script ' + ', '.join(scripts) if scripts else ''}): something there re-fires "
                               f"(the opening pulls once)")
        return False, f"couldn't settle on map {m} (5 warps; they ended on maps {[e[0] for e in ends]})"
    finally:
        if sped:
            back = f"speed {(ctx or {}).get('speed', 1):g}"   # the request's own speed (1 unless it asked for more)
            try:
                transcript.append(f"> {back}\n{h.ask(back)}")
            except (OSError, ConnectionError):
                pass


# "untildrawn [s]" (graphics runs): the battle on screen, not just begun. "scene battle; battle phase X" matches
# before anything is drawn (shots came out black, 2026-12-10): this waits for a battle past its set-up phases,
# then for two small shots 0.5 s apart that aren't one colour. Its probe shots go to DRAWN_PROBE's folder
# (remote_batch points it at the machine's shots folder).
DRAWN_PROBE = os.path.join(LOGS, "drawn_probe.png")
SETUP_PHASE = re.compile(r"battle phase (CreateObj|Init\w*|Load\w*|None|Start\w*)\b")


def until_drawn(h, transcript, timeout=60):
    end, good, last = time.time() + timeout, 0, ""
    while time.time() < end:
        r = h.ask("state")
        if "scene battle" not in r or SETUP_PHASE.search(r):
            good, last = 0, "battle not set up yet"
            time.sleep(POLL)
            continue
        r = h.ask(f"shot {DRAWN_PROBE} 64")
        if r.startswith("error"):
            return False, f"'untildrawn': the shot failed ({r[:200]}; a graphics run is needed)"
        if "one colour" in r:
            good, last = 0, "the battle's picture is one colour (a fade, or nothing drawn)"
        else:
            good += 1
            if good >= 2:
                transcript.append(f"  ~ battle drawn: {r[:160]}")
                return True, None
        time.sleep(0.5)
    return False, f"'untildrawn' timed out ({timeout} s): {last}"


EVENT_HOLD = 10     # seconds


def free_field(h, transcript, timeout=120, hold=1.5):
    """a free field (no script, not the title) for `hold` seconds on end (an event script can start a moment
    after the field appears); EVENT_HOLD while the game still says "field state Event": the scene goes on with its next
    script (2026-12-26: a battle started there met the scene's own map change and never ended)"""
    end = time.time() + timeout
    since, last = None, None
    rx = re.compile(FREE_RX)
    while True:
        r = h.ask("state")
        if FRAME.sub("", r) != last:
            transcript.append(f"  ~ state: {r}")
            last = FRAME.sub("", r)
        if rx.search(r):
            since = since or time.time()
            if time.time() - since >= (max(hold, EVENT_HOLD) if "field state Event" in r else hold):
                transcript.append("  ~ free field")
                return True, None
        else:
            since = None
        if time.time() > end:
            return False, f"no free field in {timeout} s (last state: {r[:300]})"
        time.sleep(POLL)


def apply_fast(h, ctx, transcript):
    """the harness's "fast on" (Active battles, the fastest battle and battle-message speeds, no frame cap) or
    "fast off", as the request's run wants it, once the game has its config (the title or later); a harness
    without "fast" (older builds): nothing"""
    if not ctx or ctx.get("fast_done") or ctx.get("fast") is None:
        return
    cmd = "fast on" if ctx["fast"] else "fast off"
    r = h.ask(cmd)
    if r.startswith("error: no config"):
        return   # still starting: asked again once the title is up
    ctx["fast_done"] = True
    transcript.append(f"> {cmd}\n{r}")


def first_step(req):
    return next((s.strip() for s in req.get("steps", []) if s.strip()), "")


def run_steps(h, steps, transcript, keep_going=False, skip_to=None, ctx=None):
    """-> (ok, failure); keep_going: a failed step is noted and the rest still run; skip_to (a step
    prefix, e.g. "battle "): after a failed step, go on from the next step starting with it (via tofield)"""
    failures = []
    expanded, from_boot = [], []   # from_boot: the step is part of the way to a free field (boot, tofield)
    boot = (ctx or {}).get("boot") or BOOT
    for st in steps:
        if st.strip() != "quit":   # the runner ends the run itself
            add = boot if st.strip() == "boot" else [st]
            expanded += add
            from_boot += [st.strip() == "boot"] * len(add)
    i = 0
    while i < len(expanded):
        st = expanded[i].strip()
        boot_step = from_boot[i]
        i += 1
        if not st:
            continue
        deadline = (ctx or {}).get("deadline")
        if deadline and time.time() > deadline:
            fail = f"the run's time budget is used up ({(ctx or {}).get('budget_min')} min): '{st}' and the rest not run"
            transcript.append(f"  STEP FAILED: {fail}")
            failures.append(fail)
            break
        h.watch = boot_step or st == "tofield"
        if ctx is not None and ctx.get("turbo_ok"):
            # the way to a free field (boot, tofield's steps) under the boot's frame clock, the request's own steps
            # under the request's
            want = max(ctx.get("turbo", 0), ctx.get("turbo_boot", 0)) if (boot_step or st == "tofield") else ctx.get("turbo", 0)
            if want != ctx.get("turbo_now", 0):
                ctx["turbo_ok"] = apply_turbo(h, want, transcript) or want == 0
                ctx["turbo_now"] = want if ctx["turbo_ok"] else 0
        if st == "tofield":
            ins = to_field(h, transcript, boot)
            expanded[i:i] = ins
            from_boot[i:i] = [True] * len(ins)
            continue
        if ctx is not None:
            ctx["steps_done"] = ctx.get("steps_done", 0) + 1
        try:
            ok, fail = run_step(h, st, transcript, ctx)
        except (OSError, ConnectionError, GameStuck):
            raise
        except Exception as e:   # a bad regex, a reply the runner can't read: this step fails, the batch goes on
            ok, fail = False, f"'{st}': runner error: {type(e).__name__}: {e}"
        if not ok:
            failures.append(fail)
            transcript.append(f"  STEP FAILED: {fail}")
            if boot_step:
                # the way to a free field failed: whatever comes next would wait out its timeouts on a broken game
                raise GameStuck(f"the way to a free field failed at '{st}': {fail}")
            if skip_to:
                nxt = next((j for j in range(i, len(expanded)) if expanded[j].strip().startswith(skip_to)), None)
                if nxt is None:
                    break
                transcript.append(f"  skipping to step {nxt + 1}: {expanded[nxt]}")
                expanded[nxt:nxt] = ["tofield"]
                from_boot[nxt:nxt] = [False]
                i = nxt
                continue
            if not keep_going:
                h.watch = False
                return False, fail
    h.watch = False
    return (not failures), ("; ".join(failures) if failures else None)


def fast_sleep(secs, ctx, transcript):
    """A request's "sleep N" with fast_sleep: over once the BepInEx log has a line for one of the request's pass
    regexes it hadn't matched yet (since the request began), 1.5 s later; else after the whole N."""
    t0 = time.time()
    end = t0 + secs
    # lines written before this sleep: their regexes count as matched already
    lines, ctx["log_pos"] = read_log_lines(ctx["log_pos"])
    for l in lines:
        ctx["pending"] = [rx for rx in ctx["pending"] if not rx.search(l)]
    while time.time() < end:
        lines, ctx["log_pos"] = read_log_lines(ctx["log_pos"])
        hit = next((rx for l in lines for rx in ctx["pending"] if rx.search(l)), None)
        for l in lines:
            ctx["pending"] = [rx for rx in ctx["pending"] if not rx.search(l)]
        if hit:
            transcript.append(f"  ~ sleep {secs:g}: /{hit.pattern}/ in the log after {time.time() - t0:.1f} s")
            time.sleep(max(0.0, min(1.5, end - time.time())))
            return True, None
        if not ctx["pending"]:
            break   # every pass regex matched: nothing left to wait for, the whole sleep then
        time.sleep(0.5)
    time.sleep(max(0.0, end - time.time()))
    return True, None


def run_step(h, st, transcript, ctx=None):
    """one step -> (ok, failure)"""
    after_match, _after_match[0] = _after_match[0], None
    if st.startswith("sleep "):
        secs = float(st.split()[1])
        if ctx and ctx.get("fast_sleep") and secs >= 4 and ctx.get("pending"):
            return fast_sleep(secs, ctx, transcript)
        time.sleep(secs)
        return True, None
    if st == "newgamego":
        return new_game_go(h, transcript, ctx)
    if st.startswith("newfield"):
        return new_field(h, transcript, ctx)
    if st == "titlesettle":
        # TITLE_SETTLE s since the title window appeared (a load or New Game asked earlier waits or stalls)
        t0, seen, pressed = time.time(), None, 0.0
        while time.time() - t0 < 120:
            r = h.ask("state")
            if "title window" in r:
                seen = seen or time.time()
                if time.time() - seen >= TITLE_SETTLE:
                    return True, None
            else:
                seen = None
                if "map 609;" in r and time.time() - pressed >= 1.0:
                    # the title's idle demo hides the title: a press ends it (11-21)
                    if not pressed:
                        transcript.append("  ~ titlesettle: the title's demo is playing: pressing to end it")
                    h.ask("press action")
                    pressed = time.time()
            time.sleep(POLL)
        return False, "no title window to wait at (120 s)"
    if st == "totitle":
        return to_title(h, transcript)
    if st.startswith("freefield"):
        parts = st.split()
        return free_field(h, transcript, int(parts[1]) if len(parts) > 1 else 120)
    if st == "killall":
        # not while the battle is still being set up (live, 2026-11-20: an endfight in phase CreateObj killed the
        # monster, the setup brought it back at 1 HP "Dying", and the battle never ended)
        end = time.time() + 30
        opening = None
        while time.time() < end:
            r = h.ask("state")
            # set-up phases and the opening messages (PreeMptiveMes, BackAttackMes, ...: any phase ending in "Mes")
            opening = re.search(r"battle phase (CreateObj|Init\w*|Load\w*|None|Start\w*|\w*Mes)\b", r) if "scene battle" in r else None
            if not opening:
                break
            time.sleep(POLL)
        if opening:
            return False, f"'killall': the battle is stuck in its opening (phase {opening.group(1)} for 30 s)"
        # every enemy down: the mod's "endfight" (the game's own death check), else the kit's "enemyhp 1" (a hit is
        # still needed then: the presses that follow)
        # The mod's aikeep first (Active, auto): the game judges a battle's end after an act, and with the party
        # stopped or waiting on menus none comes (2026-11-20: endfight, then 3 minutes of presses, still Play)
        # (the mod's commands: a kit game (the randomizer mod, the ROM-hack mod) answers "unknown command": noted as a poll line ("  ~"), not a
        #  reply, so a request's fail regex "error:" doesn't count it; QA, 01:5x)
        r = h.ask("aikeep on")
        transcript.append(f"  ~ aikeep on: {r}" if r.startswith("error") else f"> aikeep on\n{r}")
        r = h.ask("endfight")
        if r.startswith("error"):
            transcript.append(f"  ~ endfight: {r} (the kit's enemyhp 1 instead)")
            return run_step(h, "enemyhp 1", transcript)
        transcript.append(f"> endfight\n{r}")
        return True, None
    if st == "warpfree":
        return warp_free(h, transcript, ctx)
    if st.startswith("untildrawn"):
        parts = st.split()
        return until_drawn(h, transcript, int(parts[1]) if len(parts) > 1 else 60)
    if st == "loadfield":
        for attempt in range(3):
            ok, fail = run_step(h, "loadparty", transcript)
            if not ok:
                return ok, fail
            # the save's field, not the title's idle demo (map 609 + the opening's script, ~74 s after the title)
            ok, fail = run_step(h, r"until scene field; map (?!609;)\d+(?!.*title window) 40", transcript)
            if ok:
                return True, None
            transcript.append(f"  load try {attempt + 1}: no field yet, loading again")
        return False, "the save didn't load (3 tries)"
    if st == "loadparty":
        sl = h.ask("slots")
        transcript.append(f"> slots\n{sl}")
        sid = party_slot(sl)
        if sid is None:
            return False, f"no save with a party of 3+ ({sl[:200]})"
        st = f"load {sid} title"
    m = UNTIL.match(st)
    if m:
        rx, timeout, rep, chk = re.compile(m["re"]), int(m["t"] or 120), m["rep"], m["chk"] or "state"
        chk = {"log": "logfile"}.get(chk, chk)
        end, last = time.time() + timeout, None
        # "check logfile" (or "log"): the BepInEx log's lines written since this step began (a plugin's log line);
        # "check any": the harness's "state" reply or such a log line; "check <cmd>": <cmd> sent again at every poll
        log_from = after_match if after_match is not None and chk in ("logfile", "any") else log_size()
        while True:
            if chk in ("logfile", "any"):
                new, log_end = log_match(log_from, rx)
                r = new or "(no matching log line yet)"
                if chk == "any" and not new:
                    r = h.ask("state")
            else:
                r = h.ask(chk)
            if FRAME.sub("", r) != last:
                transcript.append(f"  ~ {chk}: {r}")   # "  ~": a poll (its replies count for pass, not fail)
                last = FRAME.sub("", r)
            if rx.search(r):
                transcript.append(f"  ~ matched: {m['re']}")
                if chk in ("logfile", "any") and new:
                    _after_match[0] = log_end
                return True, None
            if time.time() > end:
                hint = ""
                if chk not in ("logfile", "any"):
                    # a log-only line waited for on the harness's replies (a batch lost 9 min so, 2026-12-10)
                    seen = next((l for l in read_log_lines(log_from)[0] if rx.search(l)), None)
                    if seen:
                        hint = f"; the BepInEx log had it ({seen.strip()[:160]}): wait on the log with 'check log'"
                return False, f"'{st}' timed out (last {chk}: {r[:300]}){hint}"
            if rep:
                command = rep.split()[0]
                battle_wait = "scene battle" in m["re"] and command == "press"
                if battle_wait and ("scene other" in r or "scene battle" in r):
                    time.sleep(POLL)   # the hand-over to the battle: no press now
                    continue
                if command == "tedtalk" and chk == "state" and ("field state Player" not in r or "; script " in r):
                    # Repeat the interaction only if the previous one returned control. With a
                    # random battle trigger, tedtalk would otherwise block waiting inside the battle.
                    time.sleep(POLL)
                    continue
                rr = h.ask(rep)
                if rr.startswith("error"):
                    return False, f"'{rep}': {rr}"
                if m["ev"]:
                    time.sleep(float(m["ev"]))   # "every <s>": the pace of the repeats (e.g. a press every 2 s)
                elif battle_wait:
                    time.sleep(1.0)
            else:
                time.sleep(float(m["ev"]) if m["ev"] else POLL)
    r = h.ask(st)
    if r.startswith("error") and "NullReferenceException" in r and st.split()[0] in ("battle", "encount"):
        # the field a moment after a warp isn't ready for a battle (a batch, 2026-11-20: FieldController
        # .ScreenShotMainView): 2 s, a free field, then once more ("  ~": the first reply isn't a failure line)
        transcript.append(f"  ~ {st}: {r[:200]} (the field wasn't ready: again in 2 s)")
        time.sleep(2)
        free_field(h, transcript, timeout=30, hold=1.0)
        r = h.ask(st)
        if r.startswith("error") and "NullReferenceException" in r and not (ctx or {}).get("reboot_tried"):
            # still: the field itself is broken (after a game over, laptop ai-2a 01:35: every later battle failed)
            transcript.append(f"  ~ {st}: {r[:160]} (the field is broken: a new boot, then once more)")
            if ctx is not None:
                ctx["reboot_tried"] = True
            ok, fail = run_steps(h, ["boot"], transcript, ctx=ctx)
            if ctx is not None:
                ctx["reboot_tried"] = False
            if not ok:
                return False, f"'{st}': the field was broken and a new boot failed ({fail})"
            r = h.ask(st)
    if st.split()[0] in ("battle", "encount") and r.startswith("error") and "without its battle script" in r \
            and not (ctx or {}).get("battle_retry"):
        transcript.append(f"  ~ {st}: {r[:200]} (retry: tofield, then the same battle)")
        if ctx is not None:
            ctx["battle_retry"] = True
        try:
            ok, fail = run_steps(h, ["tofield"], transcript, ctx=ctx)
        finally:
            if ctx is not None:
                ctx["battle_retry"] = False
        if not ok:
            return False, f"'{st}': started without its battle script, and back to a field failed ({fail})"
        r = h.ask(st)
        transcript.append(f"  ~ {st}: retried")
    transcript.append(f"> {st}\n{r}")
    if r.startswith("error"):
        return False, f"'{st}': {r}"
    return True, None


class LiveLog(list):
    """The harness transcript, also written to its file as it grows (follow a long run with tail -f)."""
    def __init__(self, path):
        super().__init__()
        self.path = path

    def append(self, line):
        super().append(line)
        stamp = time.strftime("%H:%M:%S")
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {line}\n")


# --- one launch ---------------------------------------------------------------------------------------

def launcher(run, warm=False):
    """the launch command; warm: a launch that may be kept up after the run (its own limit WARM_CAP_MIN)"""
    kind = run["kind"]
    minutes = str(max(int(run.get("minutes", 15)), WARM_CAP_MIN) if warm else run.get("minutes", 15))
    if kind == "kit":
        args = [PY, "tools/kit.py", "run", run.get("game", "ff6"), "--harness", "--minutes", minutes]
        if run.get("graphics"):
            args.append("--graphics")
        if run.get("lean"):
            args.append("--lean")
        for k, v in (run.get("set") or {}).items():
            args += ["--set", f"{k}={v}"]
        return args
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(PR, "tools", "probe_headless.ps1"),
            "-Minutes", minutes]
    if run.get("graphics"):
        args.append("-Graphics")
    if run.get("lean"):
        args.append("-Lean")
    if kind == "probe":
        extra = run.get("extra") or ""
        if extra:
            args += ["-Extra", extra]
        if run.get("until"):
            args += ["-Until", run["until"]]
    elif kind == "harness":
        extra = "harness=1" + (";" + run["extra"] if run.get("extra") else "")
        args += ["-Extra", extra, "-Until", r"\[probe\] done"]
    elif kind == "wctest":
        args += ["-WcTest", run["wctest"]]
        if run.get("until"):
            args += ["-Until", run["until"]]
    elif kind == "live":
        args += ["-Live", run["live"]]
    return args


def regex_error(rx):
    try:
        re.compile(rx)
        return None
    except (re.error, TypeError) as e:
        return str(e)


def request_errors(req, run=None):
    """what's wrong with a request before anything runs: an "until" step, a pass or a fail regex that doesn't compile
    (a batch, 18:31: a ";" split cut "until scene field(?!.*; script ) 60" in two, and the batch died 24 min in)"""
    errs = []
    for st in req.get("steps", []):
        st = st.strip() if isinstance(st, str) else ""
        if st.startswith("until "):
            m = UNTIL.match(st)
            if not m:
                errs.append(f"step {st[:80]!r}: not an until step")
            elif regex_error(m["re"]):
                errs.append(f"step {st[:80]!r}: {regex_error(m['re'])}")
        elif st.startswith("untildrawn") and run is not None and not run.get("graphics"):
            errs.append(f"step {st[:80]!r}: needs a graphics run (\"graphics\": true)")
    if run is not None and (run.get("boot") or "newgame") not in BOOTS:
        errs.append(f"boot {run.get('boot')!r}: one of {', '.join(BOOTS)}")
    for rx in req.get("pass", []):
        if regex_error(rx):
            errs.append(f"pass /{rx[:80]}/: {regex_error(rx)}")
    if req.get("fail") and regex_error(req["fail"]):
        errs.append(f"fail /{req['fail'][:80]}/: {regex_error(req['fail'])}")
    if "speed" in req:
        try:
            sp = float(req["speed"])
        except (TypeError, ValueError):
            sp = None
        if sp is None or not 1 <= sp <= 10:
            errs.append(f"speed {req['speed']!r}: a number from 1 to 10")
        elif sp != 1 and req.get("timing"):
            errs.append('speed: not on a timing check ("timing": true)')
        # (battles allowed again 2026-11-21: boss 446's instant end at 3x was the harness start race, not the speed;
        # the laptop rerun at 1x/2x/3x played the same)
        elif sp != 1 and run is not None and run.get("kind") not in WARM_KINDS:
            errs.append(f"speed: only on harness/kit runs (this one is {run.get('kind')}: WcTest timing, the formula probe)")
    k = turbo_k(req, run)
    if k is None:
        errs.append(f"turbo {req.get('turbo', (run or {}).get('turbo'))!r}: true, false or a number from 1 to 10")
    elif k and req.get("timing"):
        errs.append('turbo: not on a timing check ("timing": true)')
    elif k and run is not None and run.get("kind") not in WARM_KINDS:
        errs.append(f"turbo: only on harness/kit runs (this one is {run.get('kind')})")
    tb = req.get("turbo_boot", (run or {}).get("turbo_boot", True))
    if not (isinstance(tb, bool) or isinstance(tb, int) and 1 <= tb <= 10):
        errs.append(f"turbo_boot {tb!r}: true, false or a number from 1 to 10")
    return errs


def turbo_k(req, run=None):
    """a request's "turbo" (else its run's): the harness's frame clock, k/60 s of game time a frame with no frame
    cap (the headless form of frame skip). true = 1, false/absent = 0 (off), 1-10; None when it's neither"""
    v = req.get("turbo", (run or {}).get("turbo", 0))
    if v is True:
        return 1
    if v is False or v is None:
        return 0
    if isinstance(v, (int, float)) and float(v).is_integer() and 0 <= v <= 10:
        return int(v)
    return None


def turbo_start(h, req, run, ctx, transcript):
    """a request's frame clock (harness "turbo"), before its steps: the request's (or run's) "turbo" for its own steps
    (opt-in), TURBO_BOOT on the way to a free field (boot, tofield: run_steps switches) unless the request is a timing
    check or the request/run says "turbo_boot": false. Harness/kit runs only; an older harness: nothing.
    Measured 2026-11-27 (the mod, PC, test_logs/20261127-004657_turbo2): 250-380 frames a second instead of the 60 cap;
    a warm boot 26-31 s -> 12-17 s (the title's settle in frames, New Game taken at the first try 1.5 s after the
    title); a fight's 20 s 5-8 actions -> 25-27 at k 1, and no more at k 3 (battles go by frames)."""
    ctx["turbo"] = turbo_k(req, run) or 0
    tb = req.get("turbo_boot", run.get("turbo_boot", True))
    ctx["turbo_boot"] = 0 if req.get("timing") or tb is False else (TURBO_BOOT if tb is True else int(tb))
    if run.get("kind") not in WARM_KINDS:
        ctx["turbo"] = ctx["turbo_boot"] = 0
    ctx["turbo_ok"] = apply_turbo(h, ctx["turbo"], transcript) or ctx["turbo"] == 0
    ctx["turbo_now"] = ctx["turbo"] if ctx["turbo_ok"] else 0
    if run.get("kind") not in WARM_KINDS:
        ctx["turbo_ok"] = False


def turbo_end(h, ctx, transcript):
    """after a request's steps: its measured clock, then the frame clock off"""
    if ctx.get("turbo_now"):
        transcript.append(f"> clock\n{h.ask('clock')}")
        apply_turbo(h, 0, transcript)
        ctx["turbo_now"] = 0


def apply_turbo(h, k, transcript):
    """the request's frame clock on ("turbo k") or off; a harness without "turbo" (older builds): nothing"""
    cmd = f"turbo {k}" if k else "turbo off"
    r = h.ask(cmd)
    if "unknown command" in r:
        return False
    if k or "already" not in r:
        transcript.append(f"> {cmd}\n{r}")
    return r.startswith("turbo on")


def check_batch(batch):
    """-> (the batch without its broken requests (runs left empty dropped), [(run, request id, from, [errors])])"""
    bad = []
    for run in batch.get("runs", []):
        keep = []
        for req in run.get("requests", []):
            errs = request_errors(req, run)
            if errs:
                bad.append((run["name"], req.get("id"), req.get("from"), errs))
            else:
                keep.append(req)
        run["requests"] = keep
    batch["runs"] = [r for r in batch.get("runs", []) if r.get("requests")]
    return batch, bad


def evaluate(req, text, step_fail):
    res = {"id": req.get("id"), "from": req.get("from"), "pass": [], "fail": [], "ok": True}
    if step_fail:
        res["ok"] = False
        res["step_failure"] = step_fail
    lines = text.splitlines()
    for rx in req.get("pass", []):
        if regex_error(rx):
            res["ok"] = False
            res["pass"].append({"re": rx, "hits": [f"bad regex: {regex_error(rx)}"], "count": 0})
            continue
        r = re.compile(rx)
        hits = [l for l in lines if r.search(l)]
        res["pass"].append({"re": rx, "hits": hits[:4], "count": len(hits)})
        if not hits:
            res["ok"] = False
    frx = re.compile(req.get("fail") or DEFAULT_FAIL) if not regex_error(req.get("fail") or DEFAULT_FAIL) else re.compile(DEFAULT_FAIL)
    for i, l in enumerate(lines):
        if l.startswith("  ~ "):   # an "until" poll: early replies ("not loaded yet") are expected
            continue
        if frx.search(l) and not NOISE.search(l):
            # the line plus its stack head
            head = [l] + [x for x in lines[i + 1:i + 4] if x.startswith((" ", "\t", "  at ", "at "))]
            res["fail"].append(" | ".join(x.strip() for x in head)[:600])
    if res["fail"]:
        res["ok"] = False
    return res


def launch(run, stamp, opts=None):
    """one run on its own game (run_game: a "kit" run's "game", else FF VI): its pass/fail matches and its report's
    log come from that game's BepInEx log, the lock check from its BepInEx folder, the "saves unchanged" check from
    its save folder, the Magicite check from its Magicite folder"""
    global RUN_LOG, RUN_GAME
    try:
        game = run_game(run)
        log = game_log(run)
    except (KeyError, OSError) as e:
        return {"run": run["name"], "skipped": f"no game {run.get('game')!r} here: {e}"}
    RUN_GAME, RUN_LOG = game, log
    try:
        return launch_run(run, stamp, opts)
    finally:
        RUN_GAME, RUN_LOG = "ff6", LOG


def launch_run(run, stamp, opts=None):
    reuse = None
    w = warm_load()
    if w:
        why = warm_mismatch(w, run) if warm_allowed(run, opts) else f"a {run['kind']} run can't use it"
        if why is None:
            reuse = w
        else:
            cool(why, w)
    why = wait_free(warm=reuse)
    if why:
        return {"run": run["name"], "skipped": why}
    if reuse and not warm_load():
        reuse = None   # (stopped meanwhile: Wow.exe)
    if reuse:
        OUR_GAMES.add(reuse["pid"])   # this batch uses it now: a crash stops it too
    if not reuse:
        for name in ("probe_run.lock", "prkit_run.lock"):
            lock = os.path.join(game_bepinex(), name)
            if os.path.exists(lock):
                try:
                    with open(lock, encoding="ascii", errors="replace") as f:
                        other = int((f.read().strip() or "0").split()[0])
                except (OSError, ValueError):
                    other = 0
                if other and pid_alive(other):
                    return {"run": run["name"], "skipped": f"BepInEx/{name} is held by pid {other} (another run?)"}
    before = save_digest()
    # "setup" / "undo": commands (argv lists, run in pr/) before the launch and after it, e.g. a test-only
    # Magicite folder copied in and removed again
    for cmd in run.get("setup", []):
        rc, o = run_cmd(cmd)
        if rc != 0:
            for u in run.get("undo", []):
                run_cmd(u)
            return {"run": run["name"], "skipped": f"setup failed ({' '.join(cmd)}): {o.strip()[-300:]}"}
    try:
        if not reuse:
            conflicts = magicite_conflicts(MAGICITE_DIR if RUN_GAME == "ff6" else _games().get(RUN_GAME).magicite_dir)
            if conflicts:
                return {"run": run["name"], "skipped": "pre-flight: two installed Magicite folders ship the same files (the game "
                        f"reads one): {'; '.join(conflicts[:3])}" + (f" (+{len(conflicts) - 3})" if len(conflicts) > 3 else "")}
        return launch_inner(run, stamp, before, reuse, opts)
    finally:
        for cmd in run.get("undo", []):
            rc, o = run_cmd(cmd)
            if rc != 0:
                say(f"[batch] UNDO FAILED ({' '.join(cmd)}): {o.strip()[-300:]}")


OUR_GAMES, OUR_LAUNCHERS = set(), []   # this process's launches: a crash stops these, never another game


def stop_ours(why):
    """A crash (a batch, 18:31: one bad step ended the batch and its game ran on under a 120-min launcher until a person
    killed it): this batch's games, then their launchers (each gets 5 s to clean up after its game: steam_appid.txt,
    the probe's lock), and the warm game's record."""
    w = warm_load()
    pids = set(OUR_GAMES) | ({w["pid"]} if w and w.get("pid") in OUR_GAMES else set())
    alive = [pid for pid in pids if pid in game_pids()]
    for pid in alive:
        kill_pid(pid)
    if alive:
        say(f"[batch] {why}: stopped this batch's game(s) {sorted(alive)}")
    end = time.time() + 5
    for proc in OUR_LAUNCHERS:
        while proc.poll() is None and time.time() < end:
            time.sleep(0.25)
        if proc.poll() is None:
            proc.kill()
    if w and w.get("pid") in pids:
        warm_clear()


def start_launcher(args, out_path, detach):
    """the launcher, its output appended to out_path; detach (a game that may stay warm): out of this process's
    job and console group where Windows allows, so it outlives this batch and the queue's shell"""
    # (CREATE_NO_WINDOW: a console of its own, never shown: the queue's console closing doesn't end it)
    detached = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    with open(out_path, "a", encoding="utf-8") as out:
        for flags in ((CREATE_BREAKAWAY_FROM_JOB | detached, detached, 0) if detach else (0,)):
            try:
                proc = subprocess.Popen(args, cwd=PR, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        creationflags=flags)
                OUR_LAUNCHERS.append(proc)
                return proc
            except OSError:
                if flags == 0:
                    raise


def harness_requests(run, t, transcript, out_path, reuse, opts):
    """the requests of a harness/kit run on one game: the warm one, or a launch (another one when the game dies
    with requests left, twice at most). -> (step results, transcript segments, log text, notes)"""
    reqs = run.get("requests", [])
    # "fast": true on a run: the harness's quick game settings (opt-in; its one measurement, the mod's boss 446, was a
    # battle started without its script, so it proved nothing either way). Otherwise "fast off" (a warm game may have it on)
    run_fast = bool(run.get("fast", False)) and not any(r.get("timing") for r in reqs)
    step_results, segments, log_parts, notes = {}, {}, [], []
    req_logs, in_launch = {}, []   # each request's launch's log (a crash's lines stay with the requests it hit)
    allow_warm = warm_allowed(run, opts)

    def close_part(log_from):
        text = read_log(log_from)
        log_parts.append(text)
        for rid in in_launch:      # requests cut off by a crash or a lost game: the whole launch's part (its crash lines)
            req_logs[rid] = text
        in_launch.clear()

    def own_log(rid, start):
        """a request that ended normally: its own slice of the log (start to now; 0.3 s for the log's last lines)"""
        time.sleep(0.3)
        req_logs[rid] = read_log(start)
        if rid in in_launch:
            in_launch.remove(rid)

    # a run's "relaunches": how many new launches its lost games get (default 2); a gate whose scenes may hang
    # (a story-gate batch: one lost game per hung scene) gives more, so the requests after them still run
    max_relaunches = int(run.get("relaunches", 2))
    w, proc = reuse, None
    i, relaunches, prev_pid = 0, 0, None
    while True:
        cold = w is None
        if cold:
            if proc is not None or relaunches:
                # a launch of this run died (or a warm game was given up): its game gone first, then a new one
                if proc is not None:
                    try:
                        proc.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                if prev_pid and prev_pid in game_pids():
                    kill_pid(prev_pid)
                why = wait_free(game_wait=60)
                if why:
                    for r in reqs[i:]:
                        step_results[r.get("id")] = f"no new launch: {why}"
                    break
            capable = allow_warm and harness_has_idle(run["kind"])
            proc = start_launcher(launcher(run, warm=capable), out_path, capable)
            launched = time.time()
            minutes = max(int(run.get("minutes", 15)), WARM_CAP_MIN) if capable else int(run.get("minutes", 15))
            w = {"kind": run["kind"], "game": run.get("game", "ff6"), "graphics": bool(run.get("graphics")),
                 "extra": run.get("extra") or "", "set": run.get("set") or {}, "mod": installed_mod(),
                 "launcher_pid": proc.pid, "started": launched, "deadline": launched + minutes * 60 - 120, "runs": 0, "pid": None}
            log_from = 0   # the launcher set the old log aside
        else:
            log_from = log_size()
        launcher_proc = proc if cold else None
        try:
            h = Harness(connect_timeout=run.get("connect", 150) if cold else 15,
                        alive=(lambda: launcher_proc.poll() is None) if launcher_proc else None)
        except OSError as e:
            transcript.append(f"harness: no connection ({e})")
            if not cold and relaunches < max_relaunches:
                cool(f"no connection ({e})", w)
                w, relaunches = None, relaunches + 1
                continue
            for r in reqs[i:]:
                step_results[r.get("id")] = f"no harness connection ({e})"
            close_part(log_from)
            break
        if cold:
            pids = game_pids(RUN_GAME)
            w["pid"] = pids[0] if len(pids) == 1 else None
            if w["pid"]:
                OUR_GAMES.add(w["pid"])
        prev_pid = w.get("pid")
        w["runs"] += 1
        transcript.append(f"[{int(time.time() - t)} s] harness connected" +
                          ("" if cold else f" (the warm game, pid {w['pid']}, launched {time.strftime('%H:%M', time.localtime(w['started']))}, run {w['runs']})"))
        notes.append("warm game reused" if not cold else ("launched" if not relaunches else "relaunched"))
        idle_ok = False
        try:
            if allow_warm:
                r = h.ask(f"idle {WARM_IDLE_MIN}")
                transcript.append(f"> idle {WARM_IDLE_MIN}\n{r}")
                idle_ok = not r.startswith("error")
            # a reused game: back to the title first (as a launch starts), unless the run goes on from where it is
            if not cold and i < len(reqs) and first_step(reqs[i]) != "tofield" and reqs[i].get("needs") != "title":
                h.watch = True
                ok, fail = to_title(h, transcript)
                h.watch = False
                if not ok:
                    transcript.append(f"  the warm game: {fail}: a new launch instead")
                    h.close()
                    cool(f"no way back to the title ({fail})", w)
                    w, relaunches = None, relaunches + 1
                    continue
        except (OSError, ConnectionError, GameStuck) as e:
            transcript.append(f"harness: {e}")
            h.close()
            if relaunches < max_relaunches:
                cool(f"connection: {e}", w)
                w, relaunches = None, relaunches + 1
                continue
            for r in reqs[i:]:
                step_results[r.get("id")] = f"connection: {e}"
            break
        crashed = False
        budget_min = int(run.get("minutes", 15))
        i_launch, yielded = i, None
        while i < len(reqs):
            req = reqs[i]
            shorts = yield_wanted(run, reqs, i, i_launch, t)
            if shorts:
                yielded, waited, why = yield_line(h, w, proc, shorts, len(reqs) - i, t, i, transcript)
                t += waited   # the run's "minutes" budget doesn't count the wait
                notes.append(f"yielded to {len(shorts)} short batch{'es' if len(shorts) > 1 else ''} ({waited / 60:.0f} min)")
                if not yielded:
                    for r in reqs[i:]:
                        step_results[r.get("id")] = f"not run: {why}"
                    transcript.append(f"  {why}: {len(reqs) - i} requests not run")
                    i = len(reqs)
                close_part(log_from)
                break
            if time.time() - t > budget_min * 60 + 60:
                for r in reqs[i:]:
                    step_results[r.get("id")] = f"not run: the run's time budget ({budget_min} min, its \"minutes\") is used up"
                transcript.append(f"  time budget used up ({budget_min} min): {len(reqs) - i} requests not run")
                i = len(reqs)
                break
            if EARLY.why:
                for r in reqs[i:]:
                    step_results[r.get("id")] = EARLY.note()
                transcript.append(f"  early stop ({EARLY.why}): {len(reqs) - i} requests not run")
                i = len(reqs)
                break
            i += 1
            rt = time.time()
            seg_start = len(transcript)
            again = False
            transcript.append(f"--- {req.get('id')}")
            in_launch.append(req.get("id"))
            ctx = {"fast_sleep": bool(req.get("fast_sleep")), "log_pos": log_size(), "speed": float(req.get("speed", 1) or 1),
                   "fast": run_fast,
                   "pending": [re.compile(x) for x in req.get("pass", []) if regex_error(x) is None],
                   "boot": BOOTS.get(run.get("boot") or "newgame", BOOT),
                   "deadline": t + budget_min * 60 + 60, "budget_min": budget_min}
            steps = req.get("steps", [])
            if req.get("needs") == "title":
                # "needs": "title": its steps at the title screen (no New Game, load or warp)
                steps = ["totitle"] + [x for x in steps if x.strip() not in ("boot", "tofield")]
            try:
                apply_fast(h, ctx, transcript)
                # the frame clock: the request's (or its run's) "turbo", else off (a warm game may have it on)
                turbo_start(h, req, run, ctx, transcript)
                if ctx["speed"] != 1:
                    sp = f"speed {ctx['speed']:g}"
                    transcript.append(f"> {sp}\n{h.ask(sp)}")
                ok, fail = run_steps(h, steps, transcript, req.get("keep_going", False), req.get("skip_to"), ctx)
                if ctx["speed"] != 1:
                    transcript.append(f"> speed 1\n{h.ask('speed 1')}")
                turbo_end(h, ctx, transcript)
            except (OSError, ConnectionError) as e:
                ok, fail = False, f"connection: {e}"
            except Exception as e:
                if not isinstance(e, GameStuck):
                    ok, fail = False, f"runner error: {type(e).__name__}: {e}"
                    transcript.append(f"  {fail}")
                    step_results[req.get("id")] = fail
                    transcript.append(f"--- {req.get('id')}: FAILED: {fail} ({int(time.time() - rt)} s)")
                    segments[req.get("id")] = "\n".join(transcript[seg_start:])
                    own_log(req.get("id"), ctx["log_pos"])
                    EARLY.add(True)
                    continue
                ok, fail = False, f"connection: the game was given up: {e}"
                transcript.append(f"  {e}: this game is given up")
                h.close()
                if w.get("pid") and w["pid"] in game_pids():
                    kill_pid(w["pid"])
                if not ctx.get("steps_done") and relaunches < max_relaunches:
                    # none of the request's steps ran (a game reused in a battle that never ends, its first
                    # tofield gave it up): the request again, on a new launch, instead of failing it
                    transcript.append(f"  nothing of {req.get('id')} ran: it runs again on a new launch")
                    i -= 1
                    again = True
            step_results[req.get("id")] = fail
            transcript.append(f"--- {req.get('id')}: {'steps ok' if ok else 'FAILED: ' + fail} ({int(time.time() - rt)} s)")
            segments[req.get("id")] = "\n".join(transcript[seg_start:])
            if not (fail and fail.startswith("connection")):
                own_log(req.get("id"), ctx["log_pos"])
            if not again:
                # the request's verdict as evaluate() will give it (its own log slice and transcript part)
                EARLY.add(bool(fail) or not evaluate(req, req_logs.get(req.get("id"), "") + "\n" +
                                                     segments.get(req.get("id"), ""), None)["ok"])
            if fail and fail.startswith("connection"):
                crashed = True
                break
        if yielded is not None:
            if yielded:
                w = None   # a new launch (the cold path waits for the old launcher), not counted as a relaunch
                continue
            break
        if crashed:
            h.close()
            if i < len(reqs) and EARLY.why:
                # no new launch only to stop: the requests left are the early stop's
                for r in reqs[i:]:
                    step_results[r.get("id")] = EARLY.note()
                transcript.append(f"  early stop ({EARLY.why}): {len(reqs) - i} requests not run")
                i = len(reqs)
            if i < len(reqs) and relaunches < max_relaunches:
                transcript.append("  the game closed the connection: a new launch for the requests left")
                close_part(log_from)
                warm_clear()
                w, relaunches = None, relaunches + 1
                continue
            if cold:
                try:
                    proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill()
            warm_clear()
            close_part(log_from)
            break
        # every request done: keep the game warm for the next run, or quit it. Not a game left in a battle or with a
        # script running (dream's game ended in a battle that never ends; the next run reused it, lost 90 s)
        keep = bool(allow_warm and idle_ok and w.get("pid"))
        if keep:
            try:
                end_state = h.ask("state")
            except (OSError, ConnectionError, GameStuck):
                end_state = "scene battle (no answer, or stuck)"
            if "scene battle" in end_state or "; script " in end_state:
                why_not = "in a battle" if "scene battle" in end_state else "with a script running"
                transcript.append(f"  ~ not kept warm: the run ended {why_not} ({end_state[:200]})")
                notes.append(f"not kept: ended {why_not}")
                keep = False
        if keep:
            try:
                h.ask("speed 1")
                h.ask("turbo off")
            except (OSError, ConnectionError):
                pass
            h.close()
            close_part(log_from)
            w["fp"] = plugins_fp()
            warm_save(w)
            transcript.append(f"> (kept warm: pid {w['pid']}; it quits by itself after {WARM_IDLE_MIN} idle minutes)")
            notes.append("kept warm")
            break
        try:
            transcript.append(f"> quit\n{h.ask('quit')}")
        except (OSError, ConnectionError):
            pass
        h.close()
        warm_clear()
        if cold:
            try:
                proc.wait(timeout=int(run.get("minutes", 15)) * 60 + 120)
            except subprocess.TimeoutExpired:
                proc.kill()
        else:
            cool("not kept for the next run", w)
        close_part(log_from)
        break
    return step_results, segments, "\n".join(log_parts), notes, req_logs


def launch_inner(run, stamp, before, reuse, opts=None):
    t = time.time()
    out_path = os.path.join(LOGS, f"{stamp}_{run['name']}.launcher.txt")
    open(out_path, "w").close()
    segments, step_results, notes, req_logs = {}, {}, [], {}
    transcript = LiveLog(os.path.join(LOGS, f"{stamp}_{run['name']}.harness.txt"))
    if run["kind"] in WARM_KINDS:
        step_results, segments, log, notes, req_logs = harness_requests(run, t, transcript, out_path, reuse, opts)
    else:
        proc = start_launcher(launcher(run), out_path, False)
        try:
            proc.wait(timeout=int(run.get("minutes", 15)) * 60 + 120)
        except subprocess.TimeoutExpired:
            proc.kill()
        log = read_log(0)
    secs = int(time.time() - t)
    log_copy = os.path.join(LOGS, f"{stamp}_{run['name']}.log")
    with open(log_copy, "w", encoding="utf-8", newline="") as f:
        f.write(log)
    with open(out_path, encoding="utf-8", errors="replace") as f:
        launcher_out = f.read()
    trans = "\n".join(transcript)
    after = save_digest()
    saves = "unchanged" if before == after else "CHANGED: " + ", ".join(
        sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k)))
    # each request: its launch's log (the run's), the launcher output, and its own part of the harness transcript
    multi = len(run.get("requests", [])) > 1

    def launcher_part(r):
        f = str(step_results.get(r.get("id")) or "")
        return launcher_out if not multi or f.startswith(("connection", "no harness", "no new launch", "runner error")) else ""
    results = [evaluate(r, req_logs.get(r.get("id"), log) + "\n" + segments.get(r.get("id"), trans if not segments else "") + "\n" +
                        launcher_part(r), step_results.get(r.get("id"))) for r in run.get("requests", [])]
    first = launcher_out.strip().splitlines()[:1] or ([f"warm game (pid {(warm_load() or {}).get('pid')})"] if "kept warm" in notes else [])
    return {"run": run["name"], "kind": run["kind"], "seconds": secs, "saves": saves, "log": log_copy,
            "launcher": first, "notes": notes, "results": results}


def md_summary(batch, stamp, mod, build_info, install_info, runs, install_note="", preflight_info=None):
    t = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    failed_pf = preflight_info is not None and not preflight_info[0]
    lines = [f"## {t} {batch['name']}{batch.get('part_note', '')} ({mod}, DLL {dll_md5(mod) if mod in PLUGINS else '-'}, "
             f"data {data_hash(mod)})"
             + (" failed (pre-flight)" if failed_pf else ""), ""]
    if build_info:
        lines.append(f"- build: {'ok' if build_info[0] else 'FAILED'} ({build_info[2]:.0f} s)" +
                     ("" if build_info[0] else ": " + "; ".join(build_info[1][:5])))
    for x in batch.get("invalid", []):
        lines.append(f"- not run: {x['id']} ({x.get('from')}) in {x['run']}: " + "; ".join(x["errors"])[:400])
    if preflight_info is not None:
        ok, pf_lines, secs = preflight_info
        lines.append(f"- pre-flight: {'ok' if ok else 'FAILED: nothing installed or launched'} ({secs:.0f} s)" +
                     ("" if ok else ": " + " || ".join(x[:400] for x in pf_lines[:4])))
    if install_info is not None:
        lines.append(f"- install: {'ok' if install_info else 'FAILED'}{install_note}")
    for r in runs:
        if "skipped" in r:
            lines.append(f"- run {r['run']}: skipped ({r['skipped']})")
            continue
        notes = f", {'; '.join(r['notes'])}" if r.get("notes") else ""
        lines.append(f"- run {r['run']} ({r['kind']}, {r['seconds']} s{notes}, saves {r['saves']}, log {os.path.relpath(r['log'], PR)})")
        for x in r["results"]:
            why = ""
            if not x["ok"]:
                miss = [p["re"] for p in x["pass"] if not p["count"]]
                why = (f" step: {x.get('step_failure')};" if x.get("step_failure") else "") + \
                      (f" missing: {miss};" if miss else "") + (f" fail lines: {len(x['fail'])}" if x["fail"] else "")
            lines.append(f"  - {x['id']} ({x.get('from')}): {'PASS' if x['ok'] else 'FAIL'}{why}")
    lines.append("")
    old = ""
    if os.path.exists(RUNS_MD):
        with open(RUNS_MD, encoding="utf-8") as f:
            old = f.read()
    head = "# PC test runs (tools/test_batch.py; newest first)\n\n"
    if old.startswith(head):
        old = old[len(head):]
    with open(RUNS_MD, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n" + old)


def print_results(runs):
    for r in runs:
        if "skipped" in r:
            say(f"== {r['run']}: SKIPPED: {r['skipped']}")
            continue
        notes = f" [{'; '.join(r['notes'])}]" if r.get("notes") else ""
        say(f"== {r['run']} ({r['kind']}): {r['seconds']} s, saves {r['saves']}; {r['launcher']}{notes}")
        say(f"   log: {r['log']}")
        for x in r["results"]:
            say(f"  [{'PASS' if x['ok'] else 'FAIL'}] {x['id']} ({x.get('from')})")
            if x.get("step_failure"):
                say(f"     step: {x['step_failure']}")
            for p in x["pass"]:
                say(f"     {'+' if p['count'] else '-'} /{p['re']}/ x{p['count']}" + (f": {p['hits'][0][:300]}" if p["hits"] else ""))
            for fl in x["fail"][:6]:
                say(f"     ! {fl[:400]}")
            if len(x["fail"]) > 6:
                say(f"     ! ... {len(x['fail']) - 6} more")


# --- the pre-flight gate: offline checks before an install or a launch ---------------------------------------
# (the user, through the cross-mod coordinator, 2026-11-20: "a broken request bounces back in seconds instead of
# costing a game launch"; that day 36 of 43 requests failed, some catchable without the game)
# Per mod: its offline suites (game-free, seconds each, three at a time), skipped while nothing they read changed
# since their last run; a suite blocks only with a failure that isn't in its baseline (build/test_logs/
# preflight_state.json: the failures it had when first run here, shrunk as they get fixed), so a suite that already
# fails today doesn't hold every batch. Then tools/magicite_check.py on the Magicite folders about to be installed
# or copied in by a run's setup. A request's "offline": [commands] (bash, in pr/) replaces its mod's suites; every
# command must pass ([] runs none).
PREFLIGHT_STATE = os.environ.get("TEST_BATCH_PREFLIGHT") or os.path.join(LOGS, "preflight_state.json")
SUITES = {
    "bnw": ["dotnet Rules.Tests", "py BraveNewWorld test_mod"],
    "wc": ["dotnet Wc.Tests", "dotnet WcAi.Tests"],
    "bc": ["dotnet Bc.Tests", "py - test_bc"],
    "ted": ["dotnet Ted.Tests", "py TEditionPort test_mod", "py - test_snes_events"],
}
PRKIT_SUITE = "dotnet PrKit.Tests"      # also, when the kit's sources changed since its last run
MAGICITE_SRC = {"bnw": ["mods/BraveNewWorld"], "bc": ["mods/BeyondChaos"], "wc": [], "ted": ["mods/TEdition"]}
MAGICITE_REPORT_ONLY = {"ted"}   # its findings are listed, the batch still runs
BUILD_DIRS = ("__pycache__", "bin", "obj", ".git")


def mod_key(batch, name=""):
    """a batch's mod key (or none): whose suites, whose queue turn"""
    m = batch.get("mod", "none") if batch else "none"
    if m in PLUGINS:
        return m
    n = (batch or {}).get("name") or name or ""
    return "ted" if n.startswith("ted") or (batch or {}).get("preflight") == "ted" else "none"


def suite_inputs(suite):
    """what a suite reads (its fingerprint decides whether it runs again)"""
    kind, rest = suite.split(" ", 1)
    if kind == "dotnet":
        return [os.path.join(PR, "plugin"), os.path.join(PR, "mods", "BraveNewWorld", "bnw_data.json")]
    mod, _ = rest.split(" ", 1)
    roots = [os.path.join(PR, "tests"), os.path.join(PR, "tools"), os.path.join(PR, "data")]
    if mod != "-":
        roots.append(os.path.join(PR, "mods", mod))
    return roots


def inputs_fp(paths):
    h = hashlib.sha1()
    for p in paths:
        if os.path.isfile(p):
            st = os.stat(p)
            h.update(f"{p}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8"))
            continue
        for k, (s, m) in sorted(tree_stat(p, BUILD_DIRS).items()):
            h.update(f"{k}|{s}|{m}\n".encode("utf-8"))
    return h.hexdigest()


FAIL_LINE = re.compile(r"^(?:FAIL|ERROR): (\S+) \(([\w.]+)\)(.*)$")
DOTNET_FAIL = re.compile(r"^FAIL\s+(.+?)(?::\s|$)")
CS_ERROR = re.compile(r"error CS\d+: .*")


def run_suite(suite):
    """-> (failures (a set of names), output tail, seconds)"""
    kind, rest = suite.split(" ", 1)
    t = time.time()
    if kind == "dotnet":
        rc, out = run_cmd(["dotnet", "run", "-c", "Debug"], cwd=os.path.join(PR, "plugin", rest), timeout=600)
        fails = {m[1].strip() for m in (DOTNET_FAIL.match(l) for l in out.splitlines()) if m}
        errs = sorted({m.group(0)[:200] for m in (CS_ERROR.search(l) for l in out.splitlines()) if m})
        fails |= {f"build: {e}" for e in errs[:3]}
    else:
        mod, test = rest.split(" ", 1)
        env = {"PYTHONIOENCODING": "utf-8"}
        if mod != "-":
            env["PR_MOD"] = mod
        rc, out = run_cmd([PY, "-m", "unittest", f"tests.{test}"], timeout=600, env=env)
        # (a subtest keeps its label: a new failing case of an already failing test counts as new)
        fails = {f"{m[2].split('.')[-2] if m[2].count('.') > 1 else m[2]}.{m[1]}{m[3].strip()[:120] and ' ' + m[3].strip()[:120]}"
                 for m in (FAIL_LINE.match(l) for l in out.splitlines()) if m}
    if rc != 0 and not fails:
        fails = {f"exit {rc}"}
    return fails, "\n".join(out.strip().splitlines()[-6:]), time.time() - t


def load_preflight_state():
    try:
        with open(PREFLIGHT_STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"suites": {}, "baseline": {}, "stats": {"blocked": 0, "minutes": 0.0}}


def save_preflight_state(st):
    tmp = PREFLIGHT_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    replace_retry(tmp, PREFLIGHT_STATE)


def setup_magicite_sources(batch):
    """folders a run's setup copies into the game's Magicite folder (cp -r SRC ".../Magicite/...")"""
    out = []
    for run in batch.get("runs", []):
        for cmd in run.get("setup", []):
            text = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
            for m in re.finditer(r'cp -r "?([^"\s]+)"?\s+("[^"]*Magicite[^"]*"|\S*Magicite\S*)', text):
                out.append(m[1])
    return out


def preflight(batch, quiet=False):
    """-> (ok, lines for the summary and the requester, seconds)"""
    from concurrent.futures import ThreadPoolExecutor
    t = time.time()
    key = mod_key(batch)
    st = load_preflight_state()
    lines, blocking = [], []
    custom = [c for run in batch.get("runs", []) for r in run.get("requests", []) if "offline" in r for c in (r["offline"] or [])]
    has_custom = any("offline" in r for run in batch.get("runs", []) for r in run.get("requests", []))
    if has_custom:
        for c in dict.fromkeys(custom):
            rc, out = run_cmd([BASH, "-c", c], timeout=600, env={"PYTHONIOENCODING": "utf-8"})
            tail = " | ".join(out.strip().splitlines()[-4:])[:500]
            lines.append(f"offline `{c}`: {'ok' if rc == 0 else f'FAILED (rc {rc})'}" + ("" if rc == 0 else f": {tail}"))
            if rc != 0:
                blocking.append(lines[-1])
    else:
        suites = list(SUITES.get(key, []))
        kit_fp = inputs_fp([os.path.join(PR, "plugin", "PrKit")])
        if st.get("prkit_fp") != kit_fp and PRKIT_SUITE not in suites:
            suites.append(PRKIT_SUITE)
        todo = []
        for s in suites:
            fp = inputs_fp(suite_inputs(s))
            prev = st["suites"].get(s)
            if prev and prev.get("fp") == fp:
                lines.append(f"{s}: unchanged since {prev.get('when')} ({len(prev.get('fails', []))} known failures)")
                continue
            todo.append((s, fp))
        with ThreadPoolExecutor(max_workers=3) as ex:
            results = list(ex.map(lambda sf: (sf, run_suite(sf[0])), todo))
        for (s, fp), (fails, tail, secs) in results:
            base = st["baseline"].get(s)
            if base is None:
                base = sorted(fails)   # first run here: today's failures are the baseline
                st["baseline"][s] = base
            new = sorted(set(fails) - set(base))
            st["baseline"][s] = sorted(set(base) & set(fails)) if not new else base   # fixed ones leave it
            line = f"{s}: {len(fails)} failures ({len(new)} new) in {secs:.0f} s"
            if new:
                line += ": " + "; ".join(new[:5]) + f" | {tail[-400:]}"
                blocking.append(line)
            else:
                st["suites"][s] = {"fp": fp, "fails": sorted(fails), "when": time.strftime("%H:%M")}
            lines.append(line)
            if s == PRKIT_SUITE and not new:
                st["prkit_fp"] = kit_fp
    # the Magicite folders about to be installed or copied in
    folders = [os.path.join(PR, f) for f in MAGICITE_SRC.get(key, []) + setup_magicite_sources(batch)]
    folders = [f for f in dict.fromkeys(folders) if os.path.isdir(f)]
    if folders:
        import magicite_check
        c = magicite_check.check(folders)
        line = f"magicite check ({', '.join(os.path.relpath(f, PR) for f in folders)}): " + \
               ("ok" if not c.errors else f"{len(c.errors)} errors: " + "; ".join(c.errors[:4]))
        clean_once = st.setdefault("magicite_clean", {})
        if not c.errors:
            clean_once[key] = clean_once.get(key) or time.strftime("%Y-%m-%d %H:%M")
        report_only = key in MAGICITE_REPORT_ONLY and not clean_once.get(key)
        if c.errors and report_only:
            line += " (reported only until this mod's first clean check; blocking from then on)"
        lines.append(line)
        if c.errors and not report_only:
            blocking.append(line)
    save_preflight_state(st)
    secs = time.time() - t
    if not quiet:
        for l in lines:
            say(f"[pre-flight] {l}")
    return not blocking, lines if not blocking else blocking, secs


def preflight_blocked(batch, secs_saved):
    st = load_preflight_state()
    s = st.setdefault("stats", {"blocked": 0, "minutes": 0.0})
    s["blocked"] = s.get("blocked", 0) + 1
    s["minutes"] = round(s.get("minutes", 0.0) + secs_saved / 60, 1)
    save_preflight_state(st)
    return s


def magicite_conflicts(magicite_dir=MAGICITE_DIR):
    """asset files two installed Magicite folders both ship (the game reads one): checked before each launch"""
    try:
        folders = [os.path.join(magicite_dir, d) for d in sorted(os.listdir(magicite_dir))
                   if os.path.isdir(os.path.join(magicite_dir, d))]
    except OSError:
        return []
    if len(folders) < 2:
        return []
    import magicite_check
    c = magicite_check.Checker(None)
    c.check_across(folders)
    return c.errors


# --- the queue's turns: one mod at a time ------------------------------------------------------------------
# (the user, through the cross-mod coordinator: 26 batches had 19 mod changes, ~4.5 min each for the seed mod) A mod's turn runs
# every batch of that mod queued, with no time limit (the user: "undo the 30 minute cap per mod"): its install once,
# its warm game for all of them; a batch of that mod queued during its turn joins it. Then the next mod in this order
# that has batches queued.
TURN_FILE = os.path.join(PR, "build", "batches", "turn.json")
MOD_ORDER = ["bnw", "wc", "bc", "ted", "none"]


def turn_load():
    try:
        with open(TURN_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def turn_save(t):
    tmp = TURN_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(t, f, indent=1)
    replace_retry(tmp, TURN_FILE)


def turn_add(key, seconds):
    """a batch of the turn's mod ended: its time counts toward the turn's cap"""
    t = turn_load()
    if t.get("mod") == key:
        t["spent"] = round(t.get("spent", 0) + seconds)
        turn_save(t)


# --- parts, estimates and the queue ---------------------------------------------------------------------

def parse_part(spec):
    """"A-B" / "A-" / "A" (1-based, inclusive) -> (A, B or None)"""
    m = re.fullmatch(r"(\d+)(?:-(\d*))?", spec.strip())
    if not m:
        raise ValueError(f"--part {spec!r}: A-B, A- or A")
    a = int(m[1])
    b = (int(m[2]) if m[2] else None) if m[2] is not None else a
    return a, b


def apply_part(batch, spec):
    """only requests A..B of the batch (counted across its runs, 1-based); runs left without requests dropped"""
    if not spec:
        return batch
    a, b = parse_part(spec)
    batch = json.loads(json.dumps(batch))
    n = 0
    for run in batch["runs"]:
        keep = []
        for req in run.get("requests", []):
            n += 1
            if n >= a and (b is None or n <= b):
                keep.append(req)
        run["requests"] = keep
    batch["runs"] = [r for r in batch["runs"] if r["requests"]]
    batch["part_note"] = f" (part {spec}: requests {a}-{b if b is not None else n} of {n})"
    return batch


def est_steps(steps):
    s = 0.0
    for st in steps:
        st = st.strip()
        w = st.split()[0] if st else ""
        if w == "boot":
            s += 35
        elif w in ("tofield", "totitle"):
            s += 15
        elif w == "sleep":
            try:
                s += float(st.split()[1])
            except (IndexError, ValueError):
                s += 5
        elif w == "until":
            m = UNTIL.match(st)
            s += min(int(m["t"] or 120), 20) if m else 10
        elif w in ("killall", "endfight", "warpfree", "loadfield", "freefield"):
            s += 8
        elif w in ("battle", "encount", "warp", "script", "title", "newgame", "shot"):
            s += 2
        else:
            s += 0.3
    return s


def est_run_fixed(run):
    k = run["kind"]
    extra = run.get("extra") or ""
    if k == "probe":
        if "sweep=0" in extra:
            m = re.search(r"selftestmax=(\d+)", extra)
            return 70 + (int(m[1]) if m else 30)
        return 300
    if k == "wctest":
        return 150
    if k == "live":
        return 120
    return 45   # a launch (a warm game: less)


def estimate(batch, installed="?"):
    total = 10.0   # the pre-flight build
    mod = batch.get("mod", "none")
    if mod in PLUGINS and (installed_mod() if installed == "?" else installed) != mod:
        total += {"bnw": 30, "wc": 60, "bc": 90}[mod]
    for run in batch["runs"]:
        total += est_run_fixed(run)
        if run["kind"] in WARM_KINDS:
            total += sum(est_steps(r.get("steps", [])) for r in run.get("requests", []))
    return total


def load_batch(name):
    """build/batches/<name>.json, made again from its .py first when that's newer (None if neither)"""
    d = os.path.join(PR, "build", "batches")
    js, py = os.path.join(d, name + ".json"), os.path.join(d, name + ".py")
    if os.path.exists(py) and (not os.path.exists(js) or os.path.getmtime(py) > os.path.getmtime(js)):
        run_cmd([PY, py], timeout=120)
    try:
        with open(js, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


MAX_SKIPS = 3          # a queue line passed over this often (within its mod's turn) goes next


def queue_entries(lines):
    out = []
    for idx, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        body, _, mark = line.partition("#")
        sk = re.search(r"skips=(\d+)", mark)
        words = body.split()
        if not words:
            continue
        part = None
        if "--part" in words[1:]:
            k = words.index("--part")
            part = words[k + 1] if k + 1 < len(words) else None
        out.append({"idx": idx, "raw": raw, "line": " ".join(words), "name": words[0], "args": words[1:],
                    "part": part, "skips": int(sk[1]) if sk else 0})
    return out


def strip_part(words):
    out, skip = [], False
    for w in words:
        if skip:
            skip = False
        elif w == "--part":
            skip = True
        else:
            out.append(w)
    return out


def queue_pick(entries, installed=None, batches=None, turn=None, now=None):
    """-> (the entry taken, the line to run now, None (nothing put back: kept for --part lines a person writes),
    the entries passed over, the turn). Since 11-29 the shortest across every mod (batch_estimate, its install
    included: a batch of the mod installed now is that much cheaper); a line passed over MAX_SKIPS times first. The
    turn is the picked batch's mod (turn.json, for turn_add's bookkeeping). Until 11-29: the turn's mod while it had
    batches queued, then the next in MOD_ORDER (a 2-min mod batch waited out a ROM-hack mod turn). A line may name a part
    of a batch itself ("<batch> --part 3-"): it runs as written."""
    now = time.time() if now is None else now
    for e in entries:
        b = batches.get(e["name"]) if batches is not None else load_batch(e["name"])
        if b is not None and e["part"]:
            try:
                b = apply_part(b, e["part"])
            except ValueError:
                pass
        e["batch"] = b
        e["est"] = batch_estimate(b, installed) if b else 0
        e["key"] = mod_key(b, e["name"])
    turn = dict(turn or {})
    starved = [e for e in entries if e["skips"] >= MAX_SKIPS]
    pick = starved[0] if starved else min(entries, key=lambda e: (e["est"], e["idx"]))
    if turn.get("mod") != pick["key"]:
        turn = {"mod": pick["key"], "started": now, "spent": 0}
    passed = [e for e in entries if e["idx"] < pick["idx"]]
    return pick, pick["line"], None, passed, turn


def queue_next(path):
    """Take the next line of the queue file (queue_pick) and print it; the file keeps the others (lines passed
    over get "#skips=N"), a long batch's rest in its place; build/batches/turn.json the mod whose turn it is.
    Prints nothing when it's empty."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return 0
    entries = queue_entries(lines)
    if not entries:
        return 0
    old = turn_load()
    pick, run_line, back, passed, turn = queue_pick(entries, installed_mod(), turn=old)
    if turn != old:
        turn_save(turn)
    # the file again (lines added meanwhile kept), then the change
    with open(path, encoding="utf-8") as f:
        now = f.read().splitlines()
    passed_raw = {e["raw"]: e for e in passed}
    out, done = [], False
    for raw in now:
        if not done and raw == pick["raw"]:
            done = True
            if back:
                out.append(back)
            continue
        if raw in passed_raw:
            e = passed_raw.pop(raw)
            out.append(f"{e['line']} #skips={e['skips'] + 1}")
            continue
        out.append(raw)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
    os.replace(tmp, path)
    say(run_line)
    return 0


# --- batch times, the line's order and the early stop (2026-11-29, "why do all the FF6 tests take so long") ---------
# 11-28/29 on the PC: 9.4 h of game time, the ROM-hack mod story gates 67% of it (7-87 min each), the mod 30% (1-7 min each).
# The line was first come, first served, so a 2-minute the mod check queued during a gate waited the gate out and every
# batch queued before it: the mod batches waited 15-45 min (build/test_logs/test_batch_waits.jsonl measures it now).
# Now the line is shortest first, with ageing: a ticket's place is its queue time plus its estimate (capped at
# LINE_YIELD_CAP), so a batch goes ahead of an older one only when it is that much shorter, and a long batch never
# waits more than LINE_YIELD_CAP for batches queued after it. Estimates are estimate() scaled by what the same batch
# (by name), else the same mod's batches of the same kinds, really took (TIMES): the raw estimate puts gates at 3-4x.
TIMES = os.path.join(LOGS, "test_batch_times.jsonl")   # one line per batch that ran all its launches: estimate, time
WAITS = os.path.join(LOGS, "test_batch_waits.jsonl")   # one line per lock taken: how long it waited in line
LINE_YIELD_CAP = 1800


def batch_requests(batch):
    return sum(len(r.get("requests", [])) for r in (batch or {}).get("runs", []))


def batch_kinds(batch):
    return "+".join(sorted({r.get("kind", "?") for r in (batch or {}).get("runs", [])}))


def times_row(batch, secs, full, t=None):
    return {"t": round(time.time() if t is None else t), "name": batch.get("name"), "mod": mod_key(batch),
            "kinds": batch_kinds(batch), "nreq": batch_requests(batch), "est": round(estimate(batch, batch.get("mod"))),
            "secs": int(secs), "full": bool(full)}


def times_backfill(days=14):
    """TIMES made from the batch results already in LOGS (its first use)"""
    rows, cut = [], time.time() - days * 86400
    try:
        names = sorted(os.listdir(LOGS))
    except OSError:
        names = []
    for n in names:
        m = re.fullmatch(r"(\d{8}-\d{6})_(.+)\.json", n)
        if not m or n.endswith(".result.json") or "@" in n:
            continue
        p = os.path.join(LOGS, n)
        try:
            if os.path.getmtime(p) < cut:
                continue
            with open(p, encoding="utf-8") as f:
                r = json.load(f)
            b, runs = r["batch"], r.get("runs") or []
            full = bool(runs) and not any("skipped" in x for x in runs) and not r.get("early_stop")
            t = datetime.datetime.strptime(m[1], "%Y%m%d-%H%M%S").timestamp()
            rows.append(times_row(b, r["seconds"], full, t))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    try:
        with open(TIMES, "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(json.dumps(x) + "\n" for x in rows))
    except OSError:
        pass


_TIMES_CACHE = {}


def times_load():
    if not os.path.exists(TIMES):
        times_backfill()
    try:
        st = os.stat(TIMES)
    except OSError:
        return []
    key = (st.st_mtime_ns, st.st_size)
    if _TIMES_CACHE.get("key") != key:
        rows = []
        with open(TIMES, encoding="utf-8", errors="replace") as f:
            for l in f:
                try:
                    rows.append(json.loads(l))
                except ValueError:
                    pass
        _TIMES_CACHE.update(key=key, rows=rows)
    return _TIMES_CACHE["rows"]


def times_add(batch, secs, full):
    times_load()   # the backfill first, if this is the first line
    try:
        with open(TIMES, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(times_row(batch, secs, full)) + "\n")
    except OSError:
        pass


def batch_estimate(batch, installed="?"):
    """estimate() scaled by history: the median real/estimated time of the batch's last 5 full runs by name, else of
    its mod's last 20 with the same run kinds (3 at least), clamped 0.2-3; the install's cost as estimate() has it"""
    raw = estimate(batch, installed)
    base = estimate(batch, batch.get("mod"))
    rows = [r for r in times_load() if r.get("full") and r.get("secs", 0) > 0 and r.get("est", 0) > 0]
    same = [r for r in rows if r.get("name") == batch.get("name")][-5:]
    if not same:
        same = [r for r in rows if r.get("mod") == mod_key(batch) and r.get("kinds") == batch_kinds(batch)][-20:]
        if len(same) < 3:
            return raw
    ratio = min(3.0, max(0.2, statistics.median(r["secs"] / r["est"] for r in same)))
    return raw - base + base * ratio


def line_estimate(path, part=None, default=600.0):
    """a batch file's estimate for its place in line (default when it can't be read)"""
    try:
        with open(path, encoding="utf-8") as f:
            return batch_estimate(apply_part(json.load(f), part))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return default


# A batch failing most of its requests stops (11-28/29: 361 of 1064 requests failed; a gate batch ran 87 min with its
# first 36 requests failing, most by timing out). Its rest is reported "not run: early stop (...)". Default: 10
# failures in a row, or 8 failures that are 60% of the requests done; a batch's "early_stop": {"streak": n, "fails": n,
# "share": x} changes it, "early_stop": false or --no-early-stop runs everything. On 11-28/29's batches the default
# stops 4 of 16 long batches and saves ~2 h of game time.
class EarlyStop:
    def __init__(self, cfg=None):
        self.on = cfg is not False
        cfg = cfg if isinstance(cfg, dict) else {}
        self.streak_max = int(cfg.get("streak", 10))
        self.fails_min = int(cfg.get("fails", 8))
        self.share = float(cfg.get("share", 0.6))
        self.done = self.failed = self.streak = 0
        self.why = None

    def add(self, failed):
        self.done += 1
        if failed:
            self.failed += 1
            self.streak += 1
        else:
            self.streak = 0
        if self.on and not self.why:
            if self.streak >= self.streak_max:
                self.why = f"{self.streak} requests failed in a row"
            elif self.failed >= self.fails_min and self.failed >= self.share * self.done:
                self.why = f"{self.failed} of {self.done} requests failed"

    def note(self):
        return (f"not run: early stop ({self.why}): the batch's rest skipped (\"early_stop\": false in the batch, or "
                f"--no-early-stop, runs everything)")


EARLY = EarlyStop(False)   # run_batch sets the batch's own


# A long batch yields to short ones at a request boundary (2026-11-29): the line alone can't help a 2-min check queued
# while a 20-min gate already runs. A "mod": "none" batch (the ROM-hack mod gates: their install is the PC's as is, so a
# another mod's batch in between changes nothing they test) whose harness/kit run has >= 5 min of requests left, while a
# batch estimated at <= 10 min (and at most half of that) waits: its game quits, the lock goes to the waiting short
# batches, and it gets back in line right after them (a ticket keyed just past theirs), then a new launch runs the
# requests left (at least one per launch; 10 yields per batch at most; not for a run with "setup"/"undo"). The
# run's "minutes" budget doesn't count the wait. "yield": false in a batch, or --no-yield, keeps the lock throughout.
YIELD_SHORT = 600
YIELD_MAX = 10


class LineYield:
    def __init__(self, on=False, mod="none"):
        self.on, self.mod = on, mod
        self.count, self.waited = 0, 0.0


YIELD = LineYield()   # run_batch sets the batch's own


def short_waiters(max_est):
    """the live tickets in line whose estimate is at most max_est: [(name, est)]"""
    try:
        names = sorted(os.listdir(BATCH_WAIT))
    except OSError:
        return []
    out = []
    for name in names:
        try:
            stamp, pid = name.split("_")
            queued = int(stamp) / 1e9
        except ValueError:
            continue
        if not holds(int(pid), queued):
            continue
        est = ticket_est(name)
        if est is not None and est <= max_est:
            out.append((name, est))
    return out


def yield_wanted(run, reqs, i, i_launch, t):
    """-> the short batches waiting that this run should let go first, or []"""
    if not YIELD.on or YIELD.count >= YIELD_MAX or i <= i_launch or run.get("setup") or run.get("undo"):
        return []
    left = len(reqs) - i
    left_secs = (time.time() - t) / max(i, 1) * left
    if left < 3 or left_secs < 300:
        return []
    return short_waiters(min(YIELD_SHORT, left_secs / 2))


def yield_line(h, w, proc, shorts, left, t, i, transcript):
    """this run's game quit, the lock given to the short batches waiting, back in line right after them.
    -> (True, seconds waited, None) with the lock again and the game free, or (False, seconds, why not)"""
    YIELD.count += 1
    left_secs = (time.time() - t) / max(i, 1) * left
    msg = (f"yield {YIELD.count}: {len(shorts)} short batch{'es' if len(shorts) > 1 else ''} waiting (~"
           f"{max(e for _, e in shorts) / 60:.0f} min at most); this run's {left} requests left (~{left_secs / 60:.0f} "
           f"min) go on after them")
    transcript.append(f"  {msg}")
    say(f"[batch] {msg} {time.strftime('%H:%M:%S')}")
    try:
        transcript.append(f"> quit\n{h.ask('quit')}")
    except (OSError, ConnectionError, GameStuck):
        pass
    h.close()
    warm_clear()
    if proc is not None:
        try:
            proc.wait(timeout=90)
        except subprocess.TimeoutExpired:
            proc.kill()
    if w.get("pid") and w["pid"] in game_pids():
        kill_pid(w["pid"])
    stamp_ns = max(int(n.split("_")[0]) + int(min(e, LINE_YIELD_CAP) * 1e9) for n, e in shorts) + 1_000_000
    t0 = time.time()
    release_batch_lock()
    why = take_batch_lock(est=0, stamp_ns=stamp_ns)
    waited = time.time() - t0
    YIELD.waited += waited
    if why:
        return False, waited, f"no lock again after yielding ({why})"
    if YIELD.mod == "none" and (bc_installed() or installed_mod() == "wc"):
        ok, text = restore()
        transcript.append(f"  the usual install back first (BNW): {'ok' if ok else 'FAILED'}")
    why = wait_free(game_wait=90)
    if why:
        return False, waited, f"no new launch after yielding: {why}"
    transcript.append(f"  back after {waited / 60:.1f} min: a new launch for the {left} requests left")
    say(f"[batch] back in after {waited / 60:.1f} min ({time.strftime('%H:%M:%S')}): {left} requests left")
    return True, waited, None


def waits_report(hours=24):
    """--waits: how long batches waited in line (WAITS), by their estimate: short (< 10 min) and long ones"""
    cut, rows = time.time() - hours * 3600, []
    try:
        with open(WAITS, encoding="utf-8", errors="replace") as f:
            for l in f:
                try:
                    r = json.loads(l)
                except ValueError:
                    continue
                if r.get("started", 0) >= cut:
                    rows.append(r)
    except OSError:
        pass
    if not rows:
        say(f"[waits] nothing in {WAITS} for the last {hours:g} h")
        return 0
    for label, sel in (("all", rows), ("short (est < 10 min)", [r for r in rows if (r.get("est") or 600) < 600]),
                       ("long (est >= 10 min)", [r for r in rows if (r.get("est") or 600) >= 600])):
        w = sorted(r["wait"] for r in sel)
        if not w:
            continue
        p90 = w[min(len(w) - 1, int(len(w) * 0.9))]
        say(f"[waits] {label}: {len(w)} batches, median {statistics.median(w) / 60:.1f} min, p90 {p90 / 60:.1f} min, "
            f"max {w[-1] / 60:.1f} min, total {sum(w) / 60:.0f} min")
    return 0


BATCH_LOCK = os.path.join(LOGS, "test_batch.lock")
# the waiting runners' line (2026-11-28): every waiter used to retry the lock every 5 s, so a batch started later often
# went first (a 20-batch gate's next batch waited behind every mod batch queued after it). A waiter writes a ticket
# <time_ns>_<pid> here (its args, then "est <s>") and tries the lock only when no live runner's ticket is ahead of it
# (line_key: shortest first with ageing, 11-29); a gone runner's ticket is dropped. A ticket without "est" (a runner
# from before 11-29) is estimated from its args. Runners from before 11-28 (no ticket) still try at any time.
BATCH_WAIT = os.path.join(LOGS, "test_batch.wait")
_TICKET_EST = {}


def wait_ticket(est=None, stamp_ns=None):
    try:
        os.makedirs(BATCH_WAIT, exist_ok=True)
        path = os.path.join(BATCH_WAIT, f"{stamp_ns or time.time_ns():020d}_{os.getpid()}")
        with open(path, "w", encoding="utf-8") as f:
            f.write(" ".join(sys.argv[1:])[:300] + "\n" + (f"est {est:.0f}\n" if est is not None else ""))
        return path
    except OSError:
        return None     # no ticket: this runner tries the lock as before


def ticket_est(name):
    """a ticket's estimate: its "est" line, else its args' batch file estimated (cached per ticket)"""
    if name in _TICKET_EST:
        return _TICKET_EST[name]
    try:
        with open(os.path.join(BATCH_WAIT, name), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None     # gone meanwhile
    m = re.search(r"^est (\d+)", text, re.M)
    if m:
        est = float(m[1])
    else:
        words = text.split()
        if "--restore" in words or "--preflight" in words:
            est = 120.0
        else:
            js = next((w for w in words if w.endswith(".json")), None)
            part = words[words.index("--part") + 1] if "--part" in words[:-1] else None
            est = line_estimate(js if js and os.path.isabs(js) else os.path.join(PR, js), part) if js else 600.0
    _TICKET_EST[name] = est
    return est


def line_key(name, est):
    stamp = int(name.split("_")[0]) / 1e9
    return (stamp + min(max(est or 0, 0), LINE_YIELD_CAP), name)


def ahead_in_line(ticket):
    """how many live runners are ahead of this one in line (line_key: their queue time plus their estimate)"""
    if not ticket:
        return 0
    mine, n = os.path.basename(ticket), 0
    my_est = ticket_est(mine)
    my_key = line_key(mine, my_est if my_est is not None else 600)
    try:
        names = sorted(os.listdir(BATCH_WAIT))
    except OSError:
        return 0
    for name in names:
        if name == mine:
            continue
        try:
            stamp, pid = name.split("_")
            queued = int(stamp) / 1e9
        except ValueError:
            continue
        if not holds(int(pid), queued):
            try:
                os.remove(os.path.join(BATCH_WAIT, name))   # its runner is gone
            except OSError:
                pass
            _TICKET_EST.pop(name, None)
            continue
        est = ticket_est(name)
        if est is not None and line_key(name, est) < my_key:
            n += 1
    return n


def take_batch_lock(max_wait=4 * 3600, est=None, stamp_ns=None):
    """One batch (or --restore) at a time on this PC: two queue runners started the same batch twice at 18:06 (both died in
    pre-flight). A second one waits, in line (BATCH_WAIT: shortest first, with ageing); a lock whose holder is gone
    (or whose pid is another process's) is taken over. est: this one's seconds (its place in line); stamp_ns: its
    ticket's time (a yielding batch's: just past the short batches it lets go first). -> None or why not"""
    if os.environ.get("TEST_BATCH_LOCK_HELD"):
        return None     # a worktree batch's runner: its parent (run_for_worktree) holds the lock
    ticket = wait_ticket(est, stamp_ns)
    try:
        return _take_batch_lock(max_wait, ticket, est, back_in=stamp_ns is not None)
    finally:
        if ticket:
            try:
                os.remove(ticket)
            except OSError:
                pass


def _take_batch_lock(max_wait, ticket, est=None, back_in=False):
    t0, said, said_line = time.time(), False, -1
    while time.time() - t0 < max_wait:
        ahead = ahead_in_line(ticket)
        if ahead:
            if ahead != said_line:
                say(f"[batch] waiting in line: {ahead} batch{'es' if ahead > 1 else ''} ahead of this one (shortest "
                    f"first; this one {'back in after them' if back_in else f'~{(est or 600) / 60:.0f} min'}) "
                    f"{time.strftime('%H:%M:%S')}")
                said_line = ahead
            time.sleep(5)
            continue
        try:
            fd = os.open(BATCH_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"pid {os.getpid()}\nstart {time.strftime('%Y-%m-%d %H:%M:%S')}\nargs {' '.join(sys.argv[1:])[:300]}\n".encode("utf-8"))
            os.close(fd)
            try:
                with open(WAITS, "a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps({"queued": round(t0), "started": round(time.time()), "wait": round(time.time() - t0),
                                        "est": round(est) if est is not None else None, "yield": back_in,
                                        "args": " ".join(sys.argv[1:])[:200]}) + "\n")
            except OSError:
                pass
            return None
        except FileExistsError:
            try:
                with open(BATCH_LOCK, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                taken = os.path.getmtime(BATCH_LOCK)
            except OSError:
                continue
            m = re.search(r"^pid (\d+)", text, re.M)
            if not m or not holds(int(m[1]), taken):
                try:
                    os.remove(BATCH_LOCK)   # stale
                except OSError:
                    time.sleep(1)
                continue
            if not said:
                say(f"[batch] waiting: another batch runs ({' '.join(text.split())[:200]})")
                said = True
            time.sleep(5)
    return f"another batch held {BATCH_LOCK} for {max_wait} s"


def release_batch_lock():
    if os.environ.get("TEST_BATCH_LOCK_HELD"):
        return
    try:
        with open(BATCH_LOCK, encoding="utf-8", errors="replace") as f:
            mine = re.search(r"^pid (\d+)", f.read(), re.M)
        if mine and int(mine[1]) == os.getpid():
            os.remove(BATCH_LOCK)
    except OSError:
        pass


def order_runs(runs, opts):
    """the batch's own order: its author puts launches that may stall last on purpose (for example a triggers batch, then
    tower)"""
    return list(runs)


def worktree_of(batch_path):
    """A batch's "worktree": a session worktree's folder, or its name under <repo>/.claude/worktrees (architecture
    roadmap item 2). None: a main-folder batch. "": named but not a worktree of this project."""
    if not batch_path:
        return None
    try:
        with open(batch_path, encoding="utf-8") as f:
            wt = json.load(f).get("worktree")
    except (OSError, ValueError, AttributeError):
        return None
    if not wt:
        return None
    if not os.path.isabs(wt):
        wt = os.path.join(os.path.dirname(PR), ".claude", "worktrees", wt)
    wt = os.path.normpath(wt)
    return wt if os.path.isfile(os.path.join(wt, "pr", "tools", "test_batch.py")) else ""


def run_for_worktree(wt, batch_path=None, part=None):
    """A worktree's batch: this runner again with the worktree's pr/ as the project (its build and port output built,
    pre-flighted, installed, tested), under this lock, into these logs and test_runs.md; its own pre-flight baseline
    (a worktree's fix mustn't shrink the main folder's known failures)."""
    why = take_batch_lock(est=line_estimate(batch_path, part)) if batch_path else take_batch_lock()
    if why:
        say(f"[batch] not running: {why}")
        return 3
    try:
        head = subprocess.run(["git", "-C", wt, "log", "-1", "--format=%h %s"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace").stdout.strip()
        name = os.path.basename(wt)
        say(f"[batch] worktree {name} ({head or '?'}): its build and port output ({os.path.join(wt, 'pr')}) are tested")
        env = dict(os.environ, TEST_BATCH_PR=os.path.join(wt, "pr"), TEST_BATCH_LOGS=LOGS, TEST_BATCH_RUNS_MD=RUNS_MD,
                   TEST_BATCH_PREFLIGHT=os.path.join(LOGS, f"preflight_state.{name}.json"), TEST_BATCH_LOCK_HELD="1",
                   TEST_BATCH_PY=PY)
        sys.stdout.flush()
        return subprocess.run([sys.executable, os.path.abspath(__file__)] + sys.argv[1:], env=env).returncode
    finally:
        release_batch_lock()


def main():
    # replies carry game text (Japanese names, symbols): a cp1252 console would end the run at the first one
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("batch", nargs="?")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--no-install", action="store_true")
    ap.add_argument("--only", action="append", help="run only these runs (by name)")
    ap.add_argument("--part", help="only requests A-B of the batch (1-based, across its runs): queue4.sh's parts")
    ap.add_argument("--defer-restore", action="store_true", help="leave WC/BC installed (queue4.sh's end restores)")
    ap.add_argument("--no-warm", action="store_true", help="no warm game: every run its own launch, quit after")
    ap.add_argument("--no-preflight", action="store_true", help="skip the offline suites and the Magicite check")
    ap.add_argument("--preflight", metavar="BATCH", help="the pre-flight gate alone for a batch (no build, no game)")
    ap.add_argument("--build", choices=list(PLUGINS))
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--cool", action="store_true", help="stop the warm game")
    ap.add_argument("--restore", action="store_true", help="BC's test install restored, BNW active")
    ap.add_argument("--next", metavar="QUEUE", help="take the queue file's next line and print it")
    ap.add_argument("--estimate", metavar="BATCH", help="seconds the batch should take")
    ap.add_argument("--no-early-stop", action="store_true", help="run every request even when most of them fail")
    ap.add_argument("--no-yield", action="store_true", help="a long mod-none batch keeps the lock (no yield to short ones)")
    ap.add_argument("--waits", nargs="?", const=24, type=float, metavar="HOURS",
                    help="how long batches waited in line (test_batch_waits.jsonl), the last HOURS (24)")
    a = ap.parse_args()
    os.makedirs(LOGS, exist_ok=True)
    if a.check:
        w = warm_load()
        why = blocked()
        if why and w and not why.startswith("Wow") and game_pids() == [w["pid"]]:
            say(f"warm: a {w.get('mod')} {w['kind']} game is up (pid {w['pid']}, launched "
                f"{time.strftime('%H:%M', time.localtime(w['started']))}, {w.get('runs')} runs): the next matching run "
                f"uses it, any other launch stops it first (--cool stops it now)")
        else:
            say(why or "free")
        return 0
    if a.cool:
        cool("asked (--cool)")
        say("[batch] no warm game")
        return 0
    if a.waits is not None:
        return waits_report(a.waits)
    if a.restore:
        why = take_batch_lock(est=120)
        if why:
            say(f"[batch] {why}")
            return 3
        try:
            ok, text = restore()
        finally:
            release_batch_lock()
        say("\n".join(l for l in text.splitlines() if l.strip())[-1500:])
        say(f"[batch] restore: {'ok' if ok else 'FAILED'}")
        return 0 if ok else 4
    if a.next:
        return queue_next(a.next)
    # a batch for a session's worktree ("worktree" in its JSON): its own build, port output and pre-flight
    if not os.environ.get("TEST_BATCH_LOCK_HELD") and not (a.estimate or a.build):
        wt = worktree_of(a.preflight or a.batch)
        if wt == "":
            say("[batch] not running: its \"worktree\" isn't a worktree of this project (<repo>/.claude/worktrees/<name>)")
            return 7
        if wt:
            return run_for_worktree(wt, a.preflight or a.batch, a.part)
    if a.preflight:
        # under the batch lock too: a lone --preflight beside a batch's ran the same suites on the same temp folders
        why = take_batch_lock(est=120)
        if why:
            say(f"[pre-flight] not running: {why}")
            return 3
        try:
            with open(a.preflight, encoding="utf-8") as f:
                ok, lines, secs = preflight(apply_part(json.load(f), a.part))
        finally:
            release_batch_lock()
        say(f"[pre-flight] {'ok' if ok else 'FAILED'} ({secs:.0f} s)")
        return 0 if ok else 5
    if a.estimate:
        with open(a.estimate, encoding="utf-8") as f:
            b = apply_part(json.load(f), a.part)
        say(f"{batch_estimate(b):.0f}")   # scaled by the batch's (or its kind's) real times; estimate() alone: raw
        return 0
    if a.build:
        ok, errs, s = build(a.build)
        say(f"build {a.build}: {'ok' if ok else 'FAILED'} ({s:.0f} s)")
        for e in errs:
            say("  " + e)
        return 0 if ok else 1
    why = take_batch_lock(est=line_estimate(a.batch, a.part) if a.batch else None)
    if why:
        say(f"[batch] not running: {why}")
        return 3
    try:
        return run_batch(a)
    except BaseException:
        stop_ours("the batch crashed")
        raise
    finally:
        release_batch_lock()


def run_batch(a):
    global EARLY
    with open(a.batch, encoding="utf-8") as f:
        batch = apply_part(json.load(f), a.part)
    EARLY = EarlyStop(False if getattr(a, "no_early_stop", False) else batch.get("early_stop", {}))
    global YIELD
    YIELD = LineYield(batch.get("mod", "none") == "none" and batch.get("yield", True) is not False
                      and not getattr(a, "no_yield", False) and not os.environ.get("TEST_BATCH_LOCK_HELD"),
                      batch.get("mod", "none"))
    batch, invalid = check_batch(batch)
    for run_name, rid, who, errs in invalid:
        say(f"[batch] request {rid} ({who}) in {run_name} not run: " + "; ".join(errs))
    mod = batch.get("mod", "none")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    if invalid:
        batch["invalid"] = [{"run": r, "id": i, "from": f, "errors": e} for r, i, f, e in invalid]
    if not batch["runs"]:
        md_summary(batch, stamp, mod, None, None, [])
        say("[batch] nothing left to run (every request had a broken step or regex)")
        return 6
    build_info = install_ok = None
    install_note = ""
    t0 = time.time()
    if mod in PLUGINS and not a.no_build:
        build_info = build(mod)
        say(f"[batch] build {mod}: {'ok' if build_info[0] else 'FAILED'} ({build_info[2]:.0f} s)")
        for e in build_info[1]:
            say("  " + e)
        if not build_info[0]:
            md_summary(batch, stamp, mod, build_info, None, [])
            return 2
    preflight_info = None
    if not a.no_preflight:
        preflight_info = preflight(batch)
        say(f"[batch] pre-flight: {'ok' if preflight_info[0] else 'FAILED'} ({preflight_info[2]:.0f} s)")
        if not preflight_info[0]:
            saved = estimate(batch)
            stats = preflight_blocked(batch, saved)
            say(f"[batch] pre-flight FAILED: nothing installed or launched (~{saved / 60:.0f} min of launches saved; "
                f"{stats['blocked']} batches so far, ~{stats['minutes']:.0f} min)")
            for l in preflight_info[1]:
                say("  " + l)
            md_summary(batch, stamp, mod, build_info, None, [], preflight_info=preflight_info)
            with open(os.path.join(LOGS, f"{stamp}_{batch['name']}.json"), "w", encoding="utf-8") as f:
                json.dump({"batch": batch, "build": build_info, "preflight": preflight_info, "runs": [],
                           "seconds": int(time.time() - t0)}, f, indent=1)
            turn_add(mod_key(batch), time.time() - t0)
            return 5
    if mod == "none" and not a.no_install and (bc_installed() or installed_mod() == "wc"):
        # "installed as is" means the PC's usual state (a deferred seed or randomizer mod batch may have left another mod)
        ok, text = restore()
        say(f"[batch] the usual install back first (BNW): {'ok' if ok else 'FAILED'}")
        say("\n".join(l for l in text.splitlines() if l.strip())[-800:])
    if mod != "none" and not a.no_install:
        ti = time.time()
        install_ok, text = install(mod, built=build_info is not None)
        if text.startswith("[batch] blocked:"):
            say(f"[batch] not installing: {text[len('[batch] blocked: '):]}")
            return 3
        install_note = f" ({time.time() - ti:.0f} s{'; nothing changed' if 'nothing to install' in text else ''})"
        say(f"[batch] install {mod}: {'ok' if install_ok else 'FAILED'}{install_note}")
        say("\n".join(l for l in text.splitlines() if l.strip())[-1500:])
        if not install_ok:
            md_summary(batch, stamp, mod, build_info, False, [], install_note, preflight_info)
            turn_add(mod_key(batch), time.time() - t0)
            return 4
    runs = []
    todo = [r for r in batch["runs"] if not a.only or r["name"] in a.only]
    for run in order_runs(todo, a):
        if EARLY.why:
            runs.append({"run": run["name"], "skipped": f"early stop ({EARLY.why}): not launched"})
            say(f"[batch] {run['name']} skipped: early stop ({EARLY.why})")
            continue
        say(f"[batch] run {run['name']} ({run['kind']}) ...")
        try:
            r = launch(run, stamp, a)
        except Exception as e:
            import traceback
            stop_ours(f"run {run['name']} crashed")
            r = {"run": run["name"], "skipped": f"runner error: {type(e).__name__}: {e} | " +
                 " | ".join(traceback.format_exc().strip().splitlines()[-4:])[:500]}
        runs.append(r)
        if "skipped" in r:
            say(f"[batch] {run['name']} skipped: {r['skipped']}")
        else:
            print_results([r])   # each launch's verdict as soon as it ends (the summary repeats them)
            if run["kind"] not in WARM_KINDS:   # (harness/kit requests count as each one ends)
                for x in r.get("results", []):
                    EARLY.add(not x.get("ok"))
            with open(os.path.join(LOGS, f"{stamp}_{run['name']}.result.json"), "w", encoding="utf-8") as f:
                json.dump(r, f, indent=1)
    # another mod's batch: the mod back active (the randomizer mod's test install restored, which brings the held the mod back), unless the
    # queue does it at its end (--defer-restore: the next batch may want the same mod)
    if mod in ("wc", "bc") and not batch.get("keep_installed") and not a.defer_restore:
        ok, text = restore()
        say(f"[batch] BNW back active: {'ok' if ok else 'FAILED'}")
    if EARLY.why:
        batch["part_note"] = batch.get("part_note", "") + f" (early stop: {EARLY.why})"
        say(f"[batch] early stop: {EARLY.why}; the rest not run (--no-early-stop or \"early_stop\": false runs it all)")
    with open(os.path.join(LOGS, f"{stamp}_{batch['name']}.json"), "w", encoding="utf-8") as f:
        json.dump({"batch": batch, "build": build_info, "install": install_ok, "runs": runs,
                   "seconds": int(time.time() - t0), "early_stop": EARLY.why,
                   "yielded": {"times": YIELD.count, "seconds": round(YIELD.waited)}}, f, indent=1)
    md_summary(batch, stamp, mod, build_info, install_ok, runs, install_note, preflight_info)
    turn_add(mod_key(batch), time.time() - t0)
    times_add(batch, time.time() - t0 - YIELD.waited, bool(runs) and not EARLY.why and not any("skipped" in x for x in runs))
    print_results(runs)
    say(f"[batch] {batch['name']}: {int(time.time() - t0)} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
