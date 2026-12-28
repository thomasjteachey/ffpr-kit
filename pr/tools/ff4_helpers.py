"""Attacks of FF IV that only show something: their effect is 7E, which does nothing, and their animation (01/EE26) is a scene.

    SHOWS     B3-B7 put somebody on the screen who stays: Anna beside Edward (B3), and the four pairs who help in the last fight.
              B8 takes them away. The remaster has an ability for each, which its own scripts use twice, once to show them and
              once more to take them away (sc_ai_197, sc_b_0074_4).
    LIKE      the approach of the Demon Wall (AF) is an ability of the remaster's too; the shake before a big attack (BB) is its
              effect 168 on an ability without any function.
    QUIET     every other attack with that effect: a turn without an act.

A mod may choose who the helpers are: `helpers` of its battle rules (ff4_battle)
    {"away": [(event bit, class)..], "others": {0x40: class}}
says what the numbers of the picture table (0D/FD1C) mean which vanilla doesn't have: 10-2F is the so-many-th of the classes in
`away` whose bit is off, in that order; `others` are single ones. looks() is what EffectLooks shows for them, and settings()
what the plugin needs to know who is away (PrKit/Ff4/SnesHelpers).

In the last fight nobody in the party is asked for a command before the last of the pairs has come: held().
"""
from ff4_rows import FIRST

NO_EFFECT = 0x7E
SHOWS = {0xB3: 441, 0xB4: 389, 0xB5: 388, 0xB6: 390, 0xB7: 391}
GONE = 0xB8
APPROACH, SHAKE = 0xAF, 0xBB
LIKE = {APPROACH: 343}
IDLE, SHAKES = 226, 168                 # the remaster's idle act (ability) and its shaking (battle_effect_asset)
TABLE, ROW = 0x0DFD1C, {0xB4: 1, 0xB5: 2, 0xB6: 3, 0xB7: 4}         # two pictures and two palettes a row, 8 bytes
AWAY = range(0x10, 0x30)
HOLD = 0x03A37B, ("ad0018c9", "d00aad0118f005adf738f060")               # a fighter whose turn has come: battle 1xx, and $38F7 is 0
SCENES, FIRST_SCENE, LETS = 0x01EE26, 0xA9, "eef738"                    # a scene's routine that begins with INC $38F7
FRAME = "Sprite0{}"                      # the pair's two layers in the remaster's effects


def harmless(records):
    """The attacks that do nothing. records: ff4_battle.attack_records."""
    return {k for k, r in enumerate(records) if r[3] & 0x7F == NO_EFFECT}


def abilities(records, known, port=None):
    """{attack: ability} for the harmless ones that have none of their own; port: the porter, who gets the row of the shake."""
    out = {}
    for slot in sorted(harmless(records) - set(known) - {GONE}):
        out[slot] = SHOWS.get(slot) or LIKE.get(slot) or IDLE
    if SHAKE in out and hasattr(port, "_new_ability"):      # (a port that keeps the remaster's rows makes none)
        out[SHAKE] = port._new_ability(FIRST + SHAKE, IDLE, "", battle_effect_asset_id=SHAKES)
    return out


def pictures(data, at=TABLE):
    """{attack: (picture, picture)}: the high bytes of the two sprites' addresses."""
    base = (at >> 16) * 0x8000 + (at & 0x7FFF)
    return {a: (data[base + 8 * k + 1], data[base + 8 * k + 3]) for a, k in ROW.items()}


def held(data):
    """{battle: the attacks after which the party gets its turns}."""
    def read(at, size):
        o = (at >> 16) * 0x8000 + (at & 0x7FFF)
        return bytes(data[o:o + size])
    at, (head, tail) = HOLD
    code = read(at, 17)
    if code[:4].hex() != head or code[5:].hex() != tail:
        return {}
    scenes = {a: int.from_bytes(read(SCENES + 2 * (a - FIRST_SCENE), 2), "little") for a in SHOWS}
    return {0x100 + code[4]: sorted(a for a, routine in scenes.items() if read(SCENES & 0xFF0000 | routine, 3).hex() == LETS)}


def changed(mod, van, rules):
    """{attack: {0 or 1: ("away", n) or ("class", c)}}: who a mod shows in place of vanilla's."""
    out = {}
    others = (rules or {}).get("others", {})
    old = pictures(van)
    for attack, pair in pictures(mod).items():
        for k, v in enumerate(pair):
            if v == old[attack][k]:
                continue
            if v in AWAY and (rules or {}).get("away"):
                out.setdefault(attack, {})[k] = ("away", v & 15)
            elif v in others:
                out.setdefault(attack, {})[k] = ("class", others[v])
            else:
                raise ValueError(f"the last fight's helpers: attack {attack:02X} shows {v:02X}, which the mod's rules don't tell")
    return out


def groups(port):
    """{class: the group of its battle frames}."""
    rows, jobs = port.mm.table("character_asset").rows.values(), port.class_jobs()
    first = {}
    for r in rows:
        if r["asset_type"] == "1":
            first.setdefault(int(r["job_id"]), r["asset_name"])
    return {c: first[j] for c, j in jobs.items() if j in first}


def looks(port, rules):
    """{battle_effect_asset id: its look}."""
    try:
        who_else = changed(port.mod.img.data, port.van.img.data, rules)
    except ValueError as e:
        port.skip(str(e))
        return {}
    if not who_else:
        return {}
    ability, of = port.mm.table("ability"), groups(port)
    out = {}
    for attack, who in who_else.items():
        effect = int(ability[SHOWS[attack]]["battle_effect_asset_id"])
        out[effect] = {"layers": {FRAME.format(k): {"frames": {"*": f"@away {n}" if kind == "away" else f"@{of[n]}"}}
                                  for k, (kind, n) in sorted(who.items())}}
    return out


def settings(port, rules):
    """[[event bit, battle group]..]: who can be away, in the order they are counted."""
    of = groups(port)
    return [[bit, of[c]] for bit, c in rules["away"]]
