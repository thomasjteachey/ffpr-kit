"""FF IV for the audits: what every attack deals in the port against what the mod's own ROM makes of it."""


def damage(rom):
    """audit(port): the ROM's battle code is run for every spell, monster's attack, cast and item, and what comes out set beside
    what the remaster makes of the port's rows with the kit's rules on top (romjudge.attacks_ff4; some seconds).

      differs   the port's numbers, how much of them lands, or the ailments left aren't the ROM's
      unknown   the row runs code of the remaster's that nobody has written down, or the ROM's routine doesn't end
      remaster  it differs as the plain game's remaster does from the plain game

    An attack a plugin's hook changes in a way the judge doesn't know goes in the baseline, with where that is and what a game
    showed. rom: the mod's ROM, or rom(port)."""
    from .model import finding

    def run(port):
        from romjudge import attacks_ff4 as A
        severity = {"differs": "high", "unknown": "medium", "remaster": "low"}
        found = A.judge(rom(port) if callable(rom) else rom, port.table, port.json_file("combat.json"), port.json_file("snes_ids.json"))
        return [finding("damage", v.what, v.key, severity[v.what], f"{v.key} ({v.name}): {'' if v.ratio is None else f'x{v.ratio:.2f}: '}{v.text}")
                for v in found if v.what in severity]
    return run
