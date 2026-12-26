"""Parse FF6 SNES monster AI scripts (pointers at 0x0F8400, data at 0x0F8700)."""
AI_PTRS, AI_DATA = 0x0F8400, 0x0F8700

SIZES = {0xF0: 4, 0xF1: 2, 0xF2: 4, 0xF3: 3, 0xF4: 4, 0xF5: 4, 0xF6: 4, 0xF7: 2,
         0xF8: 3, 0xF9: 4, 0xFA: 4, 0xFB: 3, 0xFC: 4, 0xFD: 1, 0xFE: 1, 0xFF: 1}
NAMES = {0xF0: "random", 0xF1: "target", 0xF2: "formation", 0xF3: "message", 0xF4: "command",
         0xF5: "enemies", 0xF6: "item", 0xF7: "event", 0xF8: "var", 0xF9: "bits",
         0xFA: "animate", 0xFB: "misc", 0xFC: "if", 0xFD: "wait", 0xFE: "endif", 0xFF: "end"}


def parse(data, start):
    """Return (main, counter): lists of (name, args) with args a tuple of ints."""
    sections, i = [], start
    for _ in range(2):
        ops = []
        while i < len(data):
            op = data[i]
            size = SIZES.get(op, 1)
            args = tuple(data[i + 1:i + size])
            ops.append(("attack", (op,)) if op < 0xF0 else (NAMES[op], args))
            i += size
            if op == 0xFF:
                break
        sections.append(ops)
    return sections[0], sections[1]


def morph_slots(data, self_slot):
    """Yield (outgoing, incoming) slots for consecutive F5 morph commands."""
    for ops in parse(data, 0):
        for (before, show), (after, hide) in zip(ops, ops[1:]):
            if before != "enemies" or after != "enemies" or len(show) != 3 or len(hide) != 3:
                continue
            animation, reveal, incoming = show
            exit_animation, leave, outgoing = hide
            incoming = incoming or 1 << self_slot
            outgoing = outgoing or 1 << self_slot
            if (animation == exit_animation == 0x0E and reveal in (0, 2) and leave in (1, 3)
                and incoming in (1, 2, 4, 8, 16, 32) and outgoing in (1, 2, 4, 8, 16, 32)
                and incoming != outgoing):
                yield outgoing.bit_length() - 1, incoming.bit_length() - 1


def script(rom, enemy_id):
    import ff6snes as S        # a mod that moved its AI (the ROM-hack mod): ff6snes.LAYOUT
    d = rom.data
    ptrs = S.layout(rom, "ai_ptrs", (AI_PTRS,))[0]
    data = S.layout(rom, "ai_data", (AI_DATA,))[0]
    off = int.from_bytes(d[ptrs + 2 * enemy_id:ptrs + 2 * enemy_id + 2], "little")
    return parse(d, data + off)


def directs(main, counter, formation):
    """True for a monster that in this formation only runs battle events (F7): no act of its own and no answer to one. The
    SNES has such monsters stage a scene as a battle (Kefka and the espers at the Sealed Gate); nobody fights them. One
    script serves several of these scenes, each part for one formation (FC 1B)."""
    acts = {"attack", "random", "command", "item"}
    if any(name in acts for name, _ in main + counter):
        return False
    runs = True
    for name, args in main:
        if name == "if" and args[0] == 0x1B and args[1] | args[2] << 8 != formation:
            runs = False
        elif name == "endif":
            runs = True
        elif name == "event" and runs:
            return True
    return False


def fmt(ops):
    return " ; ".join(name if not args else f"{name} {' '.join(f'{a:02x}' for a in args)}" for name, args in ops)
