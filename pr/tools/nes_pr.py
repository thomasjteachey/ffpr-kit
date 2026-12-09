"""The Pixel Remaster side of FF I-III for the NES art tools: master tables and asset bundles, read
from the Steam installs (nothing is extracted to disk)."""

import csv
from functools import lru_cache

import pr_bundle
from snes_art_45 import bundles

ASSETS = "Assets/GameAssets/Serial/Res/"


@lru_cache(maxsize=None)
def _master_files(game):
    path = next(bundles(game).glob("master_assets_all_*.bundle"))
    return {name.split("/")[-1].lower(): raw for name, raw in pr_bundle.text_assets(path)}


@lru_cache(maxsize=None)
def master(game, table):
    """A master table's rows as dicts (strings), e.g. master(1, "monster")."""
    raw = _master_files(game)[f"{table}.csv"]
    return list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))


def bundle(game, group):
    """The path of an asset group's bundle, or None."""
    return next(bundles(game).glob(f"{group.lower()}_assets_all_*.bundle"), None)


def groups(game, prefix):
    """Asset group names (upper case) that start with a prefix, e.g. groups(1, "mo_ff1_n")."""
    return sorted(path.name.split("_assets_all_")[0].upper() for path in bundles(game).glob(f"{prefix.lower()}*_assets_all_*.bundle"))
