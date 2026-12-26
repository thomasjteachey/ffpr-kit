"""Render an FF6 driver cue in isolation with the windowless SNES harness."""

from array import array
from pathlib import Path
from tempfile import TemporaryDirectory

from snes_harness import Snes
from snes_song_ref import first_sound
from snes_songs import unheader


def sound_rom(rom, cue):
    """Start the cartridge's C5 driver and send native play-SFX command $18 at centered pan."""
    rom = bytearray(unheader(rom))
    if not 0 <= cue <= 255 or rom[0x50000:0x50008] != bytes.fromhex("4c 34 00 ea 4c 31 01 ea"):
        raise ValueError("expected an FF6 sound driver and a byte-sized effect ID")
    boot = (
        bytes.fromhex("78 18 fb c2 10 a2 ff 1f 9a e2 20")  # native mode, stack $1FFF, 8-bit A
        + bytes.fromhex("22 00 00 c5")                    # JSL InitSound_ext
        + bytes.fromhex("a9 18 8d 00 13")                 # command $18 at $1300
        + bytes((0xA9, cue, 0x8D, 0x01, 0x13))             # cue at $1301
        + bytes.fromhex("a9 80 8d 02 13")                 # centered pan at $1302
        + bytes.fromhex("22 04 00 c5 80 fe")              # JSL ExecSound_ext, then idle
    )
    # The reset bank maps to the upper half of an ExHiROM. Write its HiROM mirror too.
    header_banks = (0, 0x400000) if len(rom) > 0x400000 else (0,)
    for bank in header_banks:
        reset = int.from_bytes(rom[bank + 0xFFFC:bank + 0xFFFE], "little")
        if not 0x8000 <= reset <= 0xFFB0:
            raise ValueError(f"unexpected sound fixture reset vector ${reset:04X}")
        rom[bank + reset:bank + reset + len(boot)] = boot
    return rom


def record(rom, cue, frames=180, endless=False):
    """Return the sample rate and interleaved 16-bit stereo PCM of one cue; endless: one that never stops by itself."""
    with TemporaryDirectory(prefix="ff6-sfx-") as tmp:
        path = Path(tmp) / "cue.sfc"
        path.write_bytes(sound_rom(rom, cue))
        snes = Snes(str(path))
        try:
            snes.capture_audio()
            snes.run(frames)
            pcm, rate = bytes(snes.audio), round(snes.audio_rate())
        finally:
            snes.close()
    start = first_sound(pcm)
    if start is None:
        raise ValueError(f"SNES effect ${cue:02X} rendered silence")
    if endless:
        return rate, pcm[start * 4:]
    samples = array("h", pcm)
    stop = next(i // 2 for i in range(len(samples) - 1, -1, -1) if abs(samples[i]) > 8)
    tail = rate // 20
    if stop + tail >= len(samples) // 2:
        raise ValueError(f"SNES effect ${cue:02X} did not finish within {frames} frames")
    return rate, pcm[max(0, start - rate // 200) * 4:(stop + tail) * 4]
