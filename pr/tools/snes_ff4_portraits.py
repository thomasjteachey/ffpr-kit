"""FF IV's SNES menu portraits for Extra Options' FF4 SNES interface (the Status tab), from your own ROM.

    python tools/snes_ff4_portraits.py <FF IV / FF II US ROM> <main-menu state> [out.png]

The state is a Snes9x save state with the main menu open (build/bo_menu_layouts/snes_menu_boot.py ff4 makes one).
For each SNES class 0-13 it closes the menu, writes the class into the first party slot ($1001), reopens the menu,
opens Status and copies the 32x32 portrait from the screen (window blue -> transparent). Out: a 14x1 atlas,
plugin/BattleOptionsPlugin/Portraits/ff4_snes_portraits.png by default (class order, see ClassicMenuMotion.cs).
"""
import os
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from snes_harness import Snes

ROM, STATE = sys.argv[1], sys.argv[2]
OUT = sys.argv[3] if len(sys.argv) > 3 else str(Path(__file__).resolve().parents[1] /
                                                 "plugin/BattleOptionsPlugin/Portraits/ff4_snes_portraits.png")
WINDOW = (0, 0, 98)
CLASSES, BOX = 14, (152, 8, 184, 40)


def tap(s, button):
    s.press(button); s.run(2); s.release(); s.run(24)


s = Snes(ROM)
atlas = Image.new("RGBA", (32 * CLASSES, 32), (0, 0, 0, 0))
Path(OUT).parent.mkdir(parents=True, exist_ok=True)
tmp = Path(OUT).with_suffix(".tmp.png")
for cls in range(CLASSES):
    s.load_state(STATE); s.run(2)
    tap(s, "b"); s.run(40)
    s.wr(0x1001, cls)
    tap(s, "x"); s.run(40)
    for b in ("down", "down", "down", "a", "a"):
        tap(s, b)
    s.run(40)
    s.screenshot(str(tmp), scale=1)
    face = Image.open(tmp).convert("RGBA").crop(BOX)
    face.putdata([(0, 0, 0, 0) if p[:3] == WINDOW else p for p in face.getdata()])
    atlas.paste(face, (32 * cls, 0))
os.remove(tmp)
s.close()
atlas.save(OUT)
print(OUT)
