"""Give Battle Options its own request for a test_batch kit launch."""

import sys
from pathlib import Path

from prkit.games import get


path = Path(get("ff6").bepinex) / "battleoptions_test.request"
if len(sys.argv) > 1 and sys.argv[1] == "--remove":
    path.unlink(missing_ok=True)
else:
    if path.exists():
        raise SystemExit(f"existing test request: {path}")
    path.write_text("harness=1\nminutes=12\n", encoding="ascii")
