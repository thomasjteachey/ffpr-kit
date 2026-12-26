"""FF V fights that go on when a monster falls: the members a SNES formation keeps hidden until then, and the remaster's
own way to bring them in.

On the SNES a formation can hold more monsters than it shows: a monster's death script (condition $0F) reveals the
next ones (action F2: an effect and the slots it shows). The PR's monster_party rows hold only what is shown at the
start, and a battle script swaps the party when the monster is down to its last HP point; the monster holds on at 1 HP
through its flag group (flag 18), so the fight isn't won in between. Party 504 with sc_b_30601 is the game's own: the
last Exdeath, then Neo Exdeath (party 608).

    reveals(game, monster)      the slots its death script shows (a mask as Formation.props["visible"]), 0 for none
    chain(game, formation)      [[monsters of the first form], [the second], ...]
    script(name, parties)       the battle script that brings those parties in, one after another
"""
HOLDS_ON = 5                 # monster_flag_group of a monster that stays at 1 HP (the PR's own Exdeath, 299 and 357)
FORM_SLOT = 6                # the monster_party slot the PR's HP check looks at (SystemCall.Current.ExDeathBranch)
DOWN = "エクスデスのHPブランチ"    # that check: script variable 1 becomes 1 once the monster in FORM_SLOT has 1 HP
NEXT = "KIT:next_form"       # the kit's own swap (PrKit/Ff5/BattleForms.cs), as the PR's (which always takes party 608)
DEATH = b"\x0f\x00\x00\x00"


def blocks(data, at):
    """One AI script's blocks, [(conditions, actions)]: its turns up to an $FF, then its reactions up to the next.
    Conditions are 4 bytes each up to $FE; an action is one byte, or $FD with 3 more; $FE starts the next block."""
    out = []
    for _part in range(2):
        while True:
            conds, acts = [], []
            while data[at] != 0xFE:
                if data[at] == 0xFF or len(conds) > 16:
                    return out          # no reactions, or not a script
                conds.append(bytes(data[at:at + 4]))
                at += 4
            at += 1
            while data[at] not in (0xFE, 0xFF):
                n = 4 if data[at] == 0xFD else 1
                acts.append(bytes(data[at:at + n]))
                at += n
            out.append((conds, acts))
            end, at = data[at] == 0xFF, at + 1
            if end:
                break
    return out


def reveals(game, monster):
    mask = 0
    for conds, acts in blocks(game.data, monster.ai_offset):
        if DEATH in conds:
            for a in acts:
                if a[:2] == b"\xfd\xf2":
                    mask |= a[3]
    return mask


def chain(game, formation):
    monsters = game.monsters()
    seen, now, out = 0, formation.props["visible"], []
    while now:
        out.append(formation.members(now))
        seen |= now
        now = 0
        for m in out[-1]:
            now |= reveals(game, monsters[m])
        now &= ~seen
        if not formation.members(now):
            break
    return out


def script(name, parties, op):
    """The PR battle script of a fight whose first party goes on as `parties`. op: port_ff5.script_op. Each form's
    loop asks the PR's HP check; SyncBattleAI ends the loop when the battle does (a loss, the last form's death)."""
    rows = [op("ExecBattleAI")]
    var = ["ScriptLocalVariable"]
    for party in list(parties) + [None]:
        loop = len(rows)
        rows += [op("Nop"), op("Blank")]
        if party is not None:
            swap = loop + 7
            rows += [op("SysCall", s=[DOWN]), op("Branch", i=[1, 1, swap], s=var + ["＝", "imm"])]
        rows += [op("SyncBattleAI", s=var), op("Branch", i=[0, 0, loop], s=var + ["＝", "imm"]), op("Exit")]
        if party is not None:
            assert len(rows) == swap
            rows += [op("BattleInteractive"), op("BattlePause", i=[1]), op("SysCall", s=[f"{NEXT} {party}"]),
                     op("BattleInteractive", i=[1]), op("BattlePause")]
    return {"Mnemonics": rows, "Name": name,
            "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(rows)}],
            "ScriptLocal": ["BattleAIFlag", "FormDown"], "ScriptLocalValue": [0, 0], "SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": 0, "KeepBadStatusVisual": 0,
                                              "RidingVehicle": 0}}
