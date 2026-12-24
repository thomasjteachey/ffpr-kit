#!/usr/bin/env python3
"""Does a text carry a base translation's wording? A mod built on a fan translation keeps that translation's sentences,
and a port ships none of them. The translation's script itself can't be in the repo either, so its wording is kept as
hashes (32 bits) of its runs of WORDS words and of its short lines: enough to know a sentence again, not to read it.

    IX = load(path); share("What the text says", IX) -> 0.0 to 1.0, the part of its word runs the script has
    data/<game>_wording.bin (path) is written with the game's line map (a game's *_line_map.py build, from the ROM the
    mods are built on); audit/lint.py checks every port of that game with it.
"""
import array
import hashlib
import os
import sys

import snes_line_map as SL

WORDS = 4           # a run: long enough that two writers rarely share one
SHORT = 3           # a line of SHORT to WORDS words counts whole
COPIED = 0.5        # share() from which a text is the translation's


def _hash(words):
    return int.from_bytes(hashlib.blake2b(" ".join(words).encode(), digest_size=4).digest(), "little")


def runs(text):
    """The hashes that stand for a text (PR message text): its runs of words, or the whole of a short one."""
    w = [x for x in (x.replace("'", "") for x in SL.said(text)) if x]
    if len(w) <= WORDS:
        return [_hash(["^"] + w)] if len(w) >= SHORT else []
    return [_hash(w[i:i + WORDS]) for i in range(len(w) - WORDS + 1)]


def build(texts):
    """The index of a script's lines (an iterable of PR message texts)."""
    return frozenset(h for t in texts for h in runs(t))


def share(text, index):
    got = runs(text)
    return sum(h in index for h in got) / len(got) if got else 0.0


def copied(texts, index):
    """[(name, share)] of the texts ({name: text}) that are the indexed script's wording"""
    return [(k, s) for k, t in texts.items() if (s := share(t, index)) >= COPIED]


def write(index, path):
    a = array.array("I", sorted(index))
    if sys.byteorder == "big":
        a.byteswap()
    with open(path, "wb") as f:
        f.write(a.tobytes())


def load(path):
    a = array.array("I")
    with open(path, "rb") as f:
        a.frombytes(f.read())
    if sys.byteorder == "big":
        a.byteswap()
    return frozenset(a)


def path(game):
    return os.path.join(SL.PR_ROOT, "data", f"{game}_wording.bin")
