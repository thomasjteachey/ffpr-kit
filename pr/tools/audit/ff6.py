"""FF VI for the column audit: a ROM's data records by the PR row each stands for, and the template each ported
spell was built on (read off the porter as it runs)."""
import contextlib


def records(rom_path, vanilla=False):
    """{PR table: {PR row id: the SNES record}} of a ROM: spells, monsters (with their steal and drop bytes), items,
    weapons and armor. vanilla=True: by the vanilla game's own slots (no mod's id overrides). With a mod's item identity
    a monster's item bytes name the vanilla slots of the same items, so that they compare with vanilla's."""
    import ff6snes as S
    import idmap as M
    rom = S.Rom(rom_path)
    out = {"ability": {}, "monster": {}, "weapon": {}, "armor": {}, "item": {}}
    for i, d in enumerate(rom.table(*S.SPELLS)):
        k = M.spell(i)
        if k is not None and i != 255:
            out["ability"].setdefault(int(k), bytes(d))
    van_slot = {} if vanilla or not M.ITEM_OVERRIDES else {M.default_item(i): i for i in range(255)}
    item_byte = lambda b: van_slot.get(M.item(b), b) if b != 0xFF else b  # noqa: E731
    for e in S.enemies(rom):
        k = M.monster(e.id)
        if k is not None and not S.blank_enemy(rom, e.id):
            out["monster"].setdefault(int(k), bytes(e.raw) + bytes(map(item_byte, e.items)))
    for it in S.items(rom):
        m = (M.default_item if vanilla else M.item)(it.id)
        if m and m[0] in out:
            out[m[0]].setdefault(int(m[1]), bytes(it.raw))
    return out


@contextlib.contextmanager
def templates():
    """While a port runs: -> {"ability": {PR ability: the PR ability its row was built on}}, filled when the spell
    porter is done."""
    import idmap as M
    import port_spells
    got, orig = {}, port_spells.SpellPorter.port

    def port(self):
        r = orig(self)
        got["ability"] = {int(k): int(M.spell(t)) for k, t in self.templates.items() if M.spell(t) is not None}
        return r
    port_spells.SpellPorter.port = port
    try:
        yield got
    finally:
        port_spells.SpellPorter.port = orig


# --- a fixed mod's port, for its audit profile ---

def make_port(profile, dest, pr):
    """Port a mod (a porter profile object) into dest/port, and write beside it what the column audit reads
    (records.json: the vanilla and the mod's records by PR row, each ported spell's template)."""
    import json
    import os
    import port
    import prdata as P
    out = os.path.join(dest, "port")
    cls = profile.__class__
    profile.__class__ = type(cls.__name__, (cls,), {"out": property(lambda self: out)})
    os.chdir(pr)
    try:
        with templates() as tmpl:
            port.main(profile)
    finally:
        profile.__class__ = cls
    hexed = lambda recs: {t: {str(k): v.hex() for k, v in rows.items()} for t, rows in recs.items()}  # noqa: E731
    with open(os.path.join(dest, "records.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"vanilla": hexed(records(P.VANILLA_ROM, vanilla=True)), "mod": hexed(records(profile.rom)),
                   "templates": tmpl}, f)


def open_port(folder, vanilla):
    """The audits' port object of a folder made by make_port."""
    from .model import Port
    return Port(folder, vanilla)


def rows(port):
    """The column audit's rows of a port made by make_port."""
    import json
    import os
    from .columns import Rows
    with open(os.path.join(port.dir, "records.json"), encoding="utf-8") as f:
        doc = json.load(f)
    read = lambda recs: {int(k): bytes.fromhex(v) for k, v in recs.items()}  # noqa: E731
    return [Rows(t, read(doc["vanilla"].get(t, {})), read(doc["mod"].get(t, {})), doc["templates"].get(t))
            for t in sorted(doc["mod"]) if t != "ability" or doc["templates"].get(t)]


def spell_effects(profile, shipped=None, beside=None, added=None):
    """audit(port): what each spell's ability row does against what the mod's battle code does with its ROM record (the
    record and the effect routines the profile names: snes_spell_effects), for a mod that names them. The row is read
    from the port's finished tables, not from the porter that wrote it.

      differs   the row (with the plugin's rule for it) does something else than the spell
      menu      the record's menu bit and the row's menu functions disagree
      reflect   the record's "Reflect can't bounce it" bit and the row's disagree
      rules     the plugin's rules aren't the ROM's

    shipped(port): the plugin data the port goes with ({"spell_effects": [rules], "float_miss": {"on", "off"}}), None for
    what the tools would write now. beside(port): the folder with records.json (the port's own unless it says).
    added(port): (profile, {ability: (spell, SNES slot of the vanilla spell its row is built on)}) for attacks the mod has
    outside the game's 256 (SpellPorter.added_attack), or None."""
    import json
    import os
    from .model import finding

    def run(port):
        import ff6snes as S
        import idmap as M
        import port_spells as PS
        import prdata as P
        import snes_spell_effects as E
        with open(os.path.join(beside(port) if beside else port.dir, "records.json"), encoding="utf-8") as f:
            built_on = json.load(f)["templates"]["ability"]
        van, rom = S.spells(S.Rom(P.VANILLA_ROM)), S.Rom(profile.rom)
        van_rows, rows = port.vanilla_table("ability"), port.table("ability")
        of_ability = {M.spell(s.id): s for s in reversed(van) if s.id != 255 and M.spell(s.id) is not None}
        mine = {M.spell(s.id): (s, of_ability[int(built_on[str(M.spell(s.id))])]) for s in S.spells(rom)
                if s.id != 255 and str(M.spell(s.id)) in built_on}
        sets = [(profile, mine)]
        want_rules = {r["ability_id"]: r for r in E.plugin_rules(S.spells(rom), profile, PS.copies_by_spell())}
        ground = {"on": PS.ground_abilities(S.spells(rom), profile.effect_routines), "off": PS.ground_abilities(van)}
        more = added(port) if added else None
        if more:
            attacks = {k: (s, van[slot]) for k, (s, slot) in more[1].items()}
            sets.append((more[0], attacks))
            want_rules.update((k, r) for k, r in ((k, E.rule_for(E.spell_facts(s, more[0]), k)) for k, (s, _) in attacks.items()) if r)
            ground["on"] |= {k for k, (s, _) in attacks.items() if "ground" in E.spell_facts(s, more[0]).also}
        data = shipped(port) if shipped else None
        out = []
        if data is not None:
            have = {r["ability_id"]: r for r in data.get("spell_effects", [])}
            for k in sorted(set(want_rules) | set(have)):
                if want_rules.get(k) != have.get(k):
                    out.append(finding("effects", "rules", f"ability:{k}", "high",
                                       f"ability {k}: the plugin's rule is {have.get(k)}, the ROM's {want_rules.get(k)}"))
            want_rules = have
            on, off = (set(data["float_miss"][x]) for x in ("on", "off"))
            ground["on"] = ground["off"] - off | on
        tables = E.Tables(port.table("function_group"), port.table("condition_group"))
        for whose, attacks in sets:
            porter = E.Porter(van, van_rows, tables, whose)
            for k, (s, template) in sorted(attacks.items(), key=lambda a: (a[1][0].id, a[0])):
                if k not in rows:
                    out.append(finding("effects", "differs", f"ability:{k}", "high", f"ability {k} (spell {s.id:02X} {s.name}): no row"))
                    continue
                row, name = rows[k], (s.name if whose is not profile else S.spell_label(rom, s.id, s.name) or s.name) or str(s.id)
                miss = porter.misses(s, template, row, ground["on"], want_rules)
                if miss:
                    out.append(finding("effects", "differs", f"ability:{k}", "high",
                                       f"ability {k} (spell {s.id:02X} {name}): the ROM's does {E.describe(miss[0])}; the row does "
                                       f"{E.describe(miss[1])}", ability=k, spell=s.id))
                for rule, bit, has, what in (("menu", PS.MENU_FLAG, row["menu_function_group_id"] != "0", "works in the menu"),
                                             ("reflect", PS.NO_REFLECT_FLAG, row["invalid_reflection"] == "1", "goes past Reflect")):
                    if bool(s.flags2 & bit) != has:
                        out.append(finding("effects", rule, f"ability:{k}", "medium",
                                           f"ability {k} (spell {s.id:02X} {name}): the ROM's {'' if s.flags2 & bit else 'never '}{what}, "
                                           f"the row's {'does' if has else 'does not'}", ability=k, spell=s.id))
        return out
    return run


REPORT_BAD = (r"Traceback \(most recent call last\)", r"^\s*warning:", r"^\s*error:", r"\bskipped\b", r"\bfailed\b",
              r"not found")      # a porter's report line that says something was left out
