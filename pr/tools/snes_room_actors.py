"""SNES NPCs that position matching leaves without a PR object: scene actors (any SNES-era Pixel Remaster).

The event VM ties an SNES map's NPC slots to the PR room's objects by place (the nearest NPC object to the SNES NPC's
cell). A scene's actors often start hidden somewhere else and are put in place by the event (FF V's D3), so their
start cell says nothing; the PR keeps them as objects of its own story layouts, standing where the scene uses them.
Such a slot gets the room's free NPC object that wears the same picture (the PR asset its SNES sprite most often is,
voted over the slots position matching did tie), first among the objects of the room's own layout (always on the
field, where the PR parks its scene actors off the map) and then among its story layouts', nearest to the cell the
event first puts it on (else its own cell). A game's front end supplies the sprites, the objects and the destinations.
"""
import collections


def sprite_votes(pairs):
    """pairs: [(SNES sprite, PR asset id)] from position-matched NPCs -> {sprite: {asset: share}}."""
    c = collections.defaultdict(collections.Counter)
    for g, a in pairs:
        c[g][a] += 1
    return {g: {a: n / sum(v.values()) for a, n in v.items()} for g, v in c.items()}


def match(slots, objects, used, votes, min_share=0.25):
    """slots: [(slot, sprite, (x, y) PR cell to be near)]; objects: [(entity id, asset id, x, y[, rank])] the room's
    NPC objects (rank 0: the room's own layout, 1: a story layout); used: entity ids already tied. Returns {slot:
    entity id}: per slot, the free object of the lowest rank, then nearest, whose asset has at least min_share of its
    sprite's votes (ties: the asset with more votes, then the lower entity id)."""
    out = {}
    taken = set(used)
    for slot, sprite, (x, y) in slots:
        assets = {a: s for a, s in votes.get(sprite, {}).items() if s >= min_share}
        best = None
        for e, a, ox, oy, *rank in objects:
            if e in taken or a not in assets:
                continue
            key = (rank[0] if rank else 0, abs(ox - x) + abs(oy - y), -assets[a], e)
            if best is None or key < best[0]:
                best = (key, e)
        if best:
            out[slot] = best[1]
            taken.add(best[1])
    return out
