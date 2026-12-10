"""Install the just-built Battle Options DLL only for the locked background batch."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from prkit.games import get


pr = Path(__file__).resolve().parents[1]
bepinex = Path(get("ff6").bepinex)
target = bepinex / "plugins" / "BattleOptions" / "BattleOptions.PR.dll"
request = bepinex / "battleoptions_test.request"
project = pr / "plugin" / "BattleOptionsPlugin"
built = project / "bin" / "Release" / "net6.0" / "BattleOptions.PR.dll"
release_dll = os.environ.get("BO_TEST_DLL")
backup = pr / "build" / "test_logs" / "bo-snesbg-test-original.dll"
test_request = "harness=1\nminutes=12\n# bo-snesbg batch\n"
if sandbox := os.environ.get("FF6PR_SAVES"):
    test_request += f"savesandbox={sandbox}\n"

if "--restore" in sys.argv:
    if backup.exists():
        shutil.copy2(backup, target)
        # The game consumes its request on launch. Only remove it if launch failed
        # before consumption and the file still belongs to this batch.
        if request.exists() and request.read_text(encoding="ascii") == test_request:
            request.unlink()
        backup.unlink()
        print("Battle Options test DLL restored")
else:
    if request.exists() or backup.exists():
        raise SystemExit("Battle Options test request or DLL backup already exists")
    if release_dll:
        built = Path(release_dll)
    else:
        subprocess.run(["dotnet", "build", str(project), "-c", "Release", "-v:q"], check=True)
    if not target.exists() or not built.exists():
        raise SystemExit("installed or built Battle Options DLL missing")
    shutil.copy2(target, backup)
    try:
        shutil.copy2(built, target)
        request.write_text(test_request, encoding="ascii")
    except Exception:
        shutil.copy2(backup, target)
        backup.unlink()
        request.unlink(missing_ok=True)
        raise
    print("fresh Battle Options DLL installed for locked test")
