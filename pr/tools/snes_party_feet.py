"""Vanilla FF VI's party-feet table (port_encounters.PARTY_FEET_DOC): each PR monster party's monsters' feet where the
SNES draws them. An add-on drawing the SNES battle backgrounds bundles it; a mod's porter writes its own
parties' table beside its data (port.py, snes_party_feet.json).

Dev PC only (reads the vanilla ROM): python tools/snes_party_feet.py OUT.json

A PR party is matched to the SNES formation with its line-up: formation id - 1 when that one has it, else the only
formation that does (parties with no single match are left out, and keep the game's layout)."""
import sys
from collections import defaultdict

import ff6snes as S
import idmap as M
import port as P
import port_encounters as E
import prdata as PD


def table(van):
    porter = E.EncounterPorter(van, van, {}, lambda *a: None)
    by_lineup = defaultdict(list)
    lineups = {}
    for f in range(576):
        en = E.formation(van, f)
        if en:
            lineups[f] = tuple(sorted(M.monster(e) for e, _, _ in en))
            by_lineup[lineups[f]].append(f)
    out, skipped = {}, 0
    for r in PD.Table("monster_party"):
        pid, members = int(r["id"]), E.party_members(r)
        if not members:
            continue
        f = pid - 1 if lineups.get(pid - 1) == members else (by_lineup[members][0] if len(by_lineup[members]) == 1 else None)
        if f is None:
            skipped += 1
            continue
        slots = E.snes_slots(r, E.formation(van, f), porter.feet)
        if slots:
            out[pid] = slots
    return out, skipped


if __name__ == "__main__":
    parties, skipped = table(S.Rom(P.VANILLA_ROM))
    E.write_party_feet(sys.argv[1], parties)
    print(f"{len(parties)} parties ({skipped} with no single SNES formation left out) -> {sys.argv[1]}")
