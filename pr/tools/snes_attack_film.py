"""FF VI attacks as the SNES draws them: each one's animation played over the first Magitek attack of the opening battle,
in the windowless harness (snes_harness.py), a row of frames for each. To see which of the remaster's effects an attack
of a mod is (port_attack_looks.py) and in which colors. Dev PC only.

    python tools/snes_attack_film.py OUT.png ROM ATTACK [ATTACK ...] [--original ROM] [--frames 14] [--scale 0.45]

ATTACK is the attack's number in hex (0E). With --original (the original game's ROM), "0E:23" puts ROM's attack 0E beside
the original game's 23, and "v23" is the original game's 23 alone; either is played in ROM's engine, whose own copies of
the animations it shows. The ROM is only read: a patched copy lives in a temp folder while its battle runs.
"""
import argparse
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff6snes as S  # noqa: E402
import port_attack_looks as L  # noqa: E402
from snes_harness import Snes  # noqa: E402

PLAYED_AS = range(0x83, 0x8B)     # the Magitek attacks' records: every one plays the filmed attack
BATTLE, NMI = 0xC1, 0x1503        # the bank the interrupt jumps to
MONSTER_HP = 0x3BF4               # word per target; the monsters are targets 4-9
READY = 240                       # frames until the first fighter's menu is open, from the battle's first frame
MENU, BANNER = 24, 170            # frames after each button; and until the attack's name is gone
STEP, SHOTS, CHANGED = 5, 60, 150
FIELD = (0, 45, 256, 145)         # where a change counts: under the name's box, over the windows


def record(rom, attack):
    at = L.TABLE.get(rom[L.REGION], L.TABLE[0]) + L.SIZE * attack
    return bytes(rom[at:at + L.SIZE])


def to_battle(rom, folder):
    """A state at the opening battle's first menu."""
    path, state = os.path.join(folder, "rom.sfc"), os.path.join(folder, "battle.state")
    with open(path, "wb") as f:
        f.write(rom)
    s = Snes(path)
    try:
        while s.rd(NMI) != BATTLE:
            k = s.frame % 40
            if k < 2:
                s.press("a")
            elif 10 <= k < 30 and s.frame // 2000 % 2:
                s.press("up")
            else:
                s.release()
            s.run(1)
            if s.frame > 200000:
                raise RuntimeError("no battle by frame 200000")
        s.release()
        while not s.rd(0x3AA0) & 1:
            s.run(1)
        s.run(READY)
        s.save_state(state)
    finally:
        s.close()
    return state


def film(rom, state, look, frames, folder):
    """`frames` pictures of the attack with the 14-byte record `look`, spread over the time it changes the field."""
    from PIL import Image, ImageChops
    patched = bytearray(rom)
    at = L.TABLE.get(rom[L.REGION], L.TABLE[0])
    for attack in PLAYED_AS:
        patched[at + L.SIZE * attack:at + L.SIZE * (attack + 1)] = look
    path, shot = os.path.join(folder, "rom.sfc"), os.path.join(folder, "shot.png")
    with open(path, "wb") as f:
        f.write(patched)
    s = Snes(path)

    def picture():
        s.screenshot(shot, 1)
        with Image.open(shot) as im:
            return im.convert("RGB")
    try:
        s.run(5)
        s.load_state(state)
        for target in range(8, 20, 2):
            s.wr(MONSTER_HP + target, 0xFF)
            s.wr(MONSTER_HP + target + 1, 0x7F)
        s.run(READY + 120)              # the battle goes on from the state: the menu opens again
        for _ in range(3):                      # Magitek, its first attack, the first monster
            s.press("a")
            s.run(3)
            s.release()
            s.run(MENU)
        s.run(60)
        still = picture().crop(FIELD)
        s.run(BANNER - 60)
        shots = []
        for _ in range(SHOTS):
            im = picture()
            d = ImageChops.difference(im.crop(FIELD), still).convert("L").point(lambda v: 255 if v > 24 else 0)
            shots.append((d.histogram()[255], im.crop((0, 0, 256, 150))))
            s.run(STEP)
    finally:
        s.close()
    busy = [im for n, im in shots if n > CHANGED] or [im for _, im in shots]
    return [busy[i * len(busy) // frames] for i in range(frames)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out")
    ap.add_argument("rom")
    ap.add_argument("attacks", nargs="+")
    ap.add_argument("--original")
    ap.add_argument("--frames", type=int, default=14)
    ap.add_argument("--scale", type=float, default=0.45)
    a = ap.parse_args()
    from PIL import Image, ImageDraw
    rom, original = S.rom_bytes(a.rom), S.rom_bytes(a.original) if a.original else None
    folder = tempfile.mkdtemp(prefix="snes_attack_")
    try:
        state, rows = to_battle(rom, folder), []
        for text in a.attacks:
            mine, _, other = text.partition(":")
            row = []
            for source, number in ((original, mine[1:]) if mine.startswith("v") else (rom, mine), (original, other)):
                if number:
                    look = record(source, int(number, 16))
                    row.append((f"{'original ' if source is original else ''}{number} {look.hex()}",
                                film(rom, state, look, a.frames, folder)))
            rows.append(row)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    w, h, gap = round(256 * a.scale), round(150 * a.scale), 12
    wide = a.frames * w + 10
    sheet = Image.new("RGB", (wide * max(map(len, rows)), (h + gap) * len(rows)))
    draw = ImageDraw.Draw(sheet)
    for y, row in enumerate(rows):
        for x, (name, shots) in enumerate(row):
            draw.text((x * wide + 2, y * (h + gap)), name, fill="white")
            for k, im in enumerate(shots):
                sheet.paste(im.resize((w, h), Image.LANCZOS), (x * wide + k * w, y * (h + gap) + gap))
    sheet.save(a.out)
    print(f"{len(rows)} attacks -> {a.out}")


if __name__ == "__main__":
    main()
