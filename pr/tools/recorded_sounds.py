"""A mod's own SNES sound effects, as recordings of its ROM: the ones its hack changed, and the ones no Pixel Remaster
sound stands for.

The mod's pr/data/snes_sounds.json names them (cues in hex, as the SNES play-sound command takes them):

  {"replace": {"261": "22"},     a PR sound id -> the cue it plays instead (one of the game's, or a row the mod made)
   "base": 9400,                 the PR id of a new cue: base + cue
   "cues": ["0D", "34"],         cues no PR sound is tied to
   "loops": ["E1"],              the ones that never end by themselves: they play on the environment channel
   "silent": ["E7"]}             cues that play nothing

ties()       what event_translate and port_ai play for each cue
add_rows()   the new ids' se_asset rows (a script loads a sound's asset before it plays it)
write()      recorded_sounds.json and one stereo PCM file per sound, which PrKit/Snes/RecordedSounds.cs plays
"""
import json
import os

import prdata as P

DATA = "snes_sounds.json"
OUT = "recorded_sounds.json"
LOAD_ROW = 101            # the row a new sound's asset is loaded from: any of the game's that is there


def spec():
    """The mod's snes_sounds.json; empty without one."""
    path = os.path.join(P.ROOT, "data", DATA)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def sounds(d=None):
    """{PR sound id: cue} of every recording."""
    d = spec() if d is None else d
    out = {int(k): int(v, 16) for k, v in d.get("replace", {}).items()}
    taken = set(out.values())
    for c in list(d.get("cues", [])) + list(d.get("loops", [])):
        cue = int(c, 16)
        if cue not in taken:
            out[d["base"] + cue] = cue
    return out


def ties(d=None):
    """(sounds that end {cue: PR id}, sounds that loop {cue: PR id}, silent cues)."""
    d = spec() if d is None else d
    loops = {int(c, 16) for c in d.get("loops", [])}
    by_cue = {cue: i for i, cue in sorted(sounds(d).items(), reverse=True)}
    return ({c: i for c, i in by_cue.items() if c not in loops}, {c: i for c, i in by_cue.items() if c in loops},
            {int(c, 16) for c in d.get("silent", [])})


def new_ids(d=None):
    d = spec() if d is None else d
    return sorted(set(sounds(d)) - {int(k) for k in d.get("replace", {})})


def add_rows(rows, vanilla, d=None):
    """Gives each new sound its row: rows = the mod's se_asset rows {id: row}, vanilla = the game's. -> how many."""
    ids = new_ids(d)
    for i in ids:
        if i in vanilla:
            raise ValueError(f"{DATA}: {i} is one of the game's sounds")
        rows[i] = dict(vanilla[LOAD_ROW], id=str(i))
    return len(ids)


def loop_points(pcm, rate, lead=1.0, fade=0.1, longest=4.0):
    """An endless sound's recording -> (its PCM up to the end of one round, the frame the round starts at). The round is
    the lag the sound is most like itself at, in its waveform and in its loudness (a noise has only that); its end runs
    into what came before its start, so the seam isn't heard."""
    import numpy as np

    def alike(x, lags):
        x = x - x.mean()
        spectrum = np.fft.rfft(x, 2 * len(x))
        power = np.concatenate([[0.0], np.cumsum(x * x)])
        return (np.fft.irfft(spectrum * np.conj(spectrum))[lags]
                / np.sqrt((power[-1] - power[lags]) * power[len(x) - lags] + 1))

    a = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2).astype(np.float64)
    start, blend, most = int(lead * rate), int(fade * rate), int(longest * rate)
    x = a[start:].sum(1)
    if start < blend or len(x) < 2 * most:
        raise ValueError(f"an endless sound needs a recording of {lead + 2 * longest:.0f} s, not {len(a) / rate:.1f}")
    lags, step = np.arange(rate // 4, most), rate // 200
    loud = np.sqrt((x[:len(x) // step * step].reshape(-1, step) ** 2).mean(1))
    coarse = np.arange(lags[0] // step, most // step + 1)
    score = alike(x, lags) + np.interp(lags / step, coarse, alike(loud, coarse))
    lag = int(lags[int(np.argmax(score))])
    end = start + lag
    ramp = np.linspace(0.0, 1.0, blend)[:, None]
    one = a[:end].copy()
    one[end - blend:end] = a[end - blend:end] * np.sqrt(1 - ramp) + a[start - blend:start] * np.sqrt(ramp)
    return np.clip(np.rint(one), -32768, 32767).astype("<i2").tobytes(), start


def write(rom, folder, log=print, d=None):
    """Records every sound from `rom` (the hack's own cartridge image) into `folder`."""
    from snes_harness import CORE
    import snes_sfx_ref
    d = spec() if d is None else d
    out = {"sounds": {}}
    path = os.path.join(folder, OUT)
    if not os.path.isfile(CORE):
        log(f"recorded sounds: none, the SNES core isn't at {CORE}: the game's own play")
    else:
        os.makedirs(folder, exist_ok=True)
        own, loops = set(new_ids(d)), set(ties(d)[1].values())
        for i, cue in sorted(sounds(d).items()):
            row = {"file": f"se_{i}.pcm"}
            if i in loops:
                rate, pcm = snes_sfx_ref.record(rom, cue, 900, endless=True)
                pcm, row["loop"] = loop_points(pcm, rate)
            else:
                rate, pcm = snes_sfx_ref.record(rom, cue, 480)
            if out.setdefault("sample_rate", rate) != rate:
                raise ValueError("the recordings have different sample rates")
            if i in own:
                row["own"] = True                      # no sound of the game's to fall back on
            with open(os.path.join(folder, row["file"]), "wb") as f:
                f.write(pcm)
            out["sounds"][str(i)] = row
        named = {row["file"] for row in out["sounds"].values()}
        for name in os.listdir(folder):                # an earlier build's
            if name.endswith(".pcm") and name not in named:
                os.remove(os.path.join(folder, name))
        log(f"recorded sounds: {len(out['sounds'])} of the mod's own ({len(loops)} endless)")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    return out
