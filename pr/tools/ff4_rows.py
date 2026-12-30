"""The FF IV porter for a mod that reworked the whole game: every record of the ROM written whole onto its Pixel Remaster row.

port_ff4.Port writes what changed between vanilla's record and the mod's, so it needs both to mean the same thing. A mod that
gave the ids new meanings (its item 57 is another weapon, its attack 81 a creature) is told apart by its own tables instead:

    ITEMS  = {36: Like(43, "Thor's Hammer", "A hammer of lightning."), 28: Is(13, "A sword imbued with flame.")}
    SPELLS = {14: Is(6), 13: Like(23, "Nova", "Magic of the highest order.")}
    WholePort(rom, "MyMod", items=ITEMS, spells=SPELLS, ...).run()

Is(row): the thing is the PR's own row and keeps its name and look; Like(row, name): a new row with that row's look (icon,
animation, menu sound, initial sort order). Everything else in the row is what the ROM's record says (ff4_effects for what an attack or
consumable does), so a test can read each row back and compare it with the ROM.

New rows have fixed ids, so other tools and saves can rely on them: FIRST + the SNES id (content CONTENT + ability id, or
ITEM_CONTENT + item id). A learned spell whose list isn't its own row's kind (an enemy attack in a character's list) is a copy in
that list's group (LEARNED). ids() gives the ties a mod's plugin or events need (snes_ids.json beside the port).
"""
import json
import os
import re
from dataclasses import dataclass

import ff4_battle as FB
import ff4_effects as FX
import ff4_idmap as M4
import ff4snes as F4
import snes_pr_map as SM
from port_ff4 import Port
from snes_port import pr_plain, readable

FIRST = 1000                                    # a new weapon, armor, item or ability row: FIRST + its SNES id
ITEM_CONTENT, CONTENT = 3000, 3000              # content rows: an item's 3000 + SNES id; an ability's 3000 + ability id (4000 up)
LEARNED = {"white": 1200, "black": 1400, "summon": 1600, "ninja": 1800, "tools": 2200}   # + the attack slot
CASTS = 2000                                    # + the weapon's id: what it casts when used in battle
EGGS = 1300                                     # + a monster's slot: it in its egg
SHOP_TITLES = {(2,): "MSG_SYSTEM_236", (3,): "MSG_SYSTEM_237", (2, 3): "MSG_SYSTEM_400"}        # by what it sells (content types)
ITEM_SHOP, PUB = "MSG_SYSTEM_238", "MSG_SYSTEM_401"
SHOPS = 1000                                    # + a shop's number: its product group, when the PR has none
SCAN = 18                                       # the magic effect that shows a monster's data
F4_MAPS = 383
SORT_STEP = 10                                  # room between the PR's sort numbers for new rows

EVERYONE, NOBODY = 4, 38                        # job_group rows
AIR, EARTH = 6, 7
ENEMY = 0x5E                                    # attacks from here up are the monsters' (their targets are picked for them)
SPIRIT = 0x19                                   # the ROM's spells below this use spirit, all others intellect
MENU_SLOTS = range(14, 28)                      # the spells the field menu can cast (menu/magic.asm)


@dataclass
class Is:
    """This SNES id is the PR's row. name: another name than the PR's; text: a description of its own."""
    row: int
    text: str = ""
    name: str = ""
    field: bool = None                          # an item usable from the field menu (None: as the PR's row is)
    key: bool = None                            # an item of the key item list (None: as the PR's row is)
    wears: int = 0                              # a condition_group its wearer has all the time, by the mod's code
    new = False


@dataclass
class Like:
    """A new row with the look of this PR row."""
    row: int
    name: str = ""
    text: str = ""
    field: bool = None
    icon: str = ""                              # another icon tag than the PR row's name has ("IC_FLL")
    key: bool = None                            # an item of the key item list
    teaches: int = None                         # the attack slot a scroll teaches
    battle: str = ""                            # the attack name a summon shows
    wears: int = 0                              # a condition_group its wearer has all the time, by the mod's code
    new = True


# --- what the player reads -------------------------------------------------------------------------
ELEMENT_NAMES = {1: "fire", 2: "ice", 3: "lightning", 4: "dark", 5: "holy", 6: "wind"}
SPECIES_NAMES = {0x01: "dragon", 0x02: "machine", 0x04: "reptile", 0x08: "ghoul", 0x10: "giant", 0x20: "flan", 0x40: "mage",
                 0x80: "undead"}
PLURAL = {"undead": "the undead"}
AILMENTS = {5: "instant death", 6: "silence", 7: "sleep", 8: "paralysis", 9: "darkness", 10: "poison", 11: "petrification",
            12: "confusion", 13: "mini", 14: "toad", 15: "pig", 17: "gradual petrification", 18: "a curse", 21: "float", 22: "berserk"}


def listed(words, last="and"):
    words = list(words)
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])}{',' if len(words) > 2 else ''} {last} {words[-1]}"


def slashed(words, last=None):
    return "/".join(w.removeprefix("the ").removeprefix("a ").removeprefix("instant ") for w in words)


def ailments(status, some="various status ailments", say=listed):
    got = [AILMENTS[c] for c in sorted(FX.conditions(status))]
    if len(got) <= 3:
        return say(got) if got else ""
    return say([AILMENTS[FX.KO], some]) if status & 0x80 else some


def kinds(mask, plural, say=listed):
    names = [n for bit, n in SPECIES_NAMES.items() if mask & bit]
    if len(names) == 8:
        return "all enemies" if plural and say is listed else "all"
    if len(names) > 4:
        rest = [n for bit, n in SPECIES_NAMES.items() if not mask & bit]
        return "all but " + say([PLURAL.get(n, n + "s") for n in rest]) if plural else "all but " + say(rest)
    return say([PLURAL.get(n, n + "s") for n in names] if plural else names)


def equipment_order(rows, stat):
    """Optimize prefers the highest sort_id. Reuse the existing keys, with ties in their original order.

    The original tables rank armor by defense and weapons by attack, except that arrows and bows each
    have their own range. A copied item's look is not a guide to its strength. Leave empty slots alone.
    """
    groups = {}
    for i, r in rows.items():
        if int(r["type_id"]) != 1:
            continue
        category = int(r.get("category_type", 0))
        group = category if stat == "attack" and category in (12, 13) else 0
        groups.setdefault(group, []).append((int(r[stat]), int(r["sort_id"]), i))
    for group in groups.values():
        keys = sorted(key for _, key, _ in group)
        for (_, old, i), key in zip(sorted(group), keys):
            if old != key:
                yield i, key


class WholePort(Port):
    """items, spells: {SNES id: Is or Like}; effects: {(effect, power): ff4_effects.Own} for the mod's own routines;
    lists: {spell list: kind} for the lists that aren't what the class table calls them (an engineer's tools in the black
    magic slot); learned: {(kind, attack): PR row} for a learned spell that has a PR row beside the attack's own (the summon
    spells); monsters: {slot: name} of the mod's own monsters, Like(row, name) for a slot without a PR row, None for one of the
    PR's own under another spelling; hidden_in_party: the monsters that hide at first are in the party's row too (for a host
    that hides them)."""

    STAGES = ("port_spells", "port_looks", "port_spell_copies", "add_items", "port_items") + tuple(
        s for s in Port.STAGES if s not in ("add_items", "port_items", "port_spells", "port_looks")) + ("port_bestiary",)
    WRITE_STAGES = Port.WRITE_STAGES + ("write_ids", "write_battles")

    def __init__(self, mod_data, name, vanilla_data=None, *args, items=None, spells=None, effects=None, lists=None, learned=None,
                 monsters=None, bestiary=None, hidden_in_party=False, **kw):
        self.item_specs, self.spell_specs, self.monster_specs = items or {}, spells or {}, monsters or {}
        self.hidden_in_party, self.bestiary = hidden_in_party, bestiary or self.MONSTERS
        self.effects, self.kind_of_list, self.learned_rows = effects or {}, lists or {}, learned or {}
        super().__init__(mod_data, name, vanilla_data, *args, **kw)
        self.pristine = M4.load()                # vanilla's own ties (self.idm becomes the mod's)
        self.job_bits()
        self.exceptions = self.mod.layout.exceptions()
        self.es = self.mod.img.read("attackElementStatus")
        self.spell_records = self.mod.spells()
        self.item_records = self.mod.items()
        self.learned_ids = {}                    # (kind, attack slot) -> ability row
        self.cast_ids = {}                       # weapon id -> ability row
        self.stop_of = FX.stops([r["power"] for r in self._records() if r["effect"] == 17])

    def _records(self):
        """The records in use: the attacks and consumables of the mod's tables."""
        return ([self.spell_records[s].props for s in self.spell_specs]
                + [self.item_records[i].use for i in self.item_specs if self.item_records[i].use])

    def use_of(self, slot=None, item=None):
        rec = self.spell_records[slot].props if item is None else self.item_records[item].use
        return FX.use(rec, self.es, slot=slot, item=item, exceptions=self.exceptions, extra=self.effects, stops=self.stop_of)

    # --- groups ---------------------------------------------------------------------------------
    def _groups(self, table):
        cache = self.__dict__.setdefault("_group_tables", {})
        if table not in cache:
            cache[table] = SM.GroupTable(self.mm.table(table))
        return cache[table]

    def condition_group(self, conditions, rate=0):
        """The condition_group holding exactly these conditions (the PR reads their rates nowhere we saw: any will do)."""
        want = {str(c) for c in conditions}
        if not want:
            return 0
        gt = self._groups("condition_group")
        at = gt.cols.index("condition_id")
        for g in sorted(gt.groups):
            if {m[at] for m in gt.groups[g]} == want and len(gt.groups[g]) == len(want) and all(m[gt.cols.index("type_id")] == "1" for m in gt.groups[g]):
                return g
        return gt._group({tuple({"condition_id": c, "type_id": "1", "invocation_rate": str(rate)}[k] for k in gt.cols) for c in want})

    def attribute_group(self, *members):
        """The attribute_group of these (attribute, type) members; a weakness names its message, as the PR's do."""
        gt = self._groups("attribute_group")
        mes = {}
        for ms in gt.groups.values():
            for a, t, m in ms:
                if m != "None":
                    mes[a, t] = m
        return gt._group({(str(a), str(t), mes.get((str(a), str(t)), "None") if t in (1, 401) else "None") for a, t in members})

    def function_group(self, functions):
        """The function_group row that does exactly this (ff4_effects.Use.functions)."""
        t = self.mm.table("function_group")
        want = []
        for f, a, b, c in functions:
            want.append((f, self.condition_group(a) if isinstance(a, frozenset) else a, b, c))
        want += [(0, 0, 0, 0)] * (3 - len(want))
        flat = [str(x) for f in want for x in f]
        if not hasattr(self, "_fgroups"):
            self._fgroups = {tuple(r[c] for c in t.columns[1:]): i for i, r in reversed(t.rows.items())}
        if tuple(flat) not in self._fgroups:
            self._fgroups[tuple(flat)] = t.add(dict(zip(t.columns[1:], flat)))
        return self._fgroups[tuple(flat)]

    def job_rows(self, jobs):
        """The job_group row accepting exactly these jobs."""
        jg = self.mm.table("job_group")
        cols = [c for c in jg.columns if c.startswith("job")]
        for i, r in jg.rows.items():
            if {c for c in cols if r[c] == "1"} == {f"job{j}_accept" for j in jobs}:
                return i
        return jg.add({c: int(c in {f"job{j}_accept" for j in jobs}) for c in cols})

    def class_jobs(self):
        """{SNES class: PR job}: the class number is the bit of the equipment masks (job_bits, learned from vanilla before the
        id map becomes the mod's); 15 is Golbez's, whom vanilla never lets in."""
        return {**self._job_bits, 15: 15}

    # --- texts ----------------------------------------------------------------------------------
    def content_text(self, cid):
        return self.gd.messages("system").get(self.gd.table("content")[cid]["mes_id_name"], "")

    # --- spells ---------------------------------------------------------------------------------
    KINDS = {"white": (1, 1, "<IC_WMGC>"), "black": (2, 2, "<IC_BMGC>"), "summon": (3, 9, "<IC_SMGC>"), "ninja": (4, 10, ""),
             "tools": (2, 2, "")}                # ability_group_id, type_id, the name's icon

    def list_kinds(self):
        """{spell list: kind}: from the class table (white, black, summon), with the mod's own word where it has one."""
        out = {}
        for lists in self.mod.class_spell_lists().values():
            for kind, k in zip(("white", "black", "summon"), lists):
                if k is not None:
                    out[k] = self.kind_of_list.get(k, kind)
        return out

    def kind_jobs(self, kind):
        """The jobs with a list of this kind."""
        kinds, jobs = self.list_kinds(), self.class_jobs()
        return {jobs[c] for c, lists in self.mod.class_spell_lists().items() if c in jobs and any(kinds.get(k) == kind for k in lists if k is not None)}

    def taught(self):
        """{(kind, attack)} that a list has from the start or learns, and what the events and scrolls teach."""
        kinds = self.list_kinds()
        out = set()
        for k, v in self.mod.spell_lists().items():
            if k in kinds:
                out |= {(kinds[k], s) for s in v["initial"] if s not in (0, 255)} | {(kinds[k], s) for _, s in v["learned"]}
        out |= {(kinds[k], s) for k, s in self.event_spells() if k in kinds}
        return out | {("summon", x.teaches) for x in self.item_specs.values() if x.new and x.teaches is not None}

    def event_spells(self):
        """{(list, attack)} the mod's events teach."""
        import ff4_events as EV
        rom = EV.Rom(self.mod.img.data, self.van.img.data)
        op = next(k for k, v in EV.OPS.items() if v[0] == "spell_learn")
        return ({(rom.code[pos + 1], rom.code[pos + 2]) for pos, o, _ in EV.FE.each_command(rom.code, rom.events, rom.dl) if o == op} |
                {(k, s) for k, spells in rom.scene_lists().values() for s in spells})

    def kind_of_row(self, row):
        """The magic list a PR ability row belongs to, None for an enemy's."""
        r = self.mm.table("ability")[row]
        return next((k for k, (g, t, _) in self.KINDS.items() if (int(r["ability_group_id"]), int(r["type_id"])) == (g, t)), None)

    def _write_use(self, row, u, enemy=False):
        """What an ability row does, as ff4_effects has it."""
        t = self.mm.table("ability")
        active = sorted(u.elements)
        vals = {**u.columns(enemy), "attribute_id": active[0] if active else 0,
                "attribute_group_id": self.attribute_group(*((a, 0) for a in active)) if active else 0, "use_value": u.mp,
                "ability_wait": u.wait, "invalid_boss": int(u.boss), "process_prog": u.prog, "data_a": u.data,
                "battle_function_group_id": self.function_group(u.functions), "adding_hit_rate": 0, "valid_hit_rate": 0,
                "weak_hit_rate": 0, "attack_count": 0, "resistance_attribute": 0}
        for k, v in vals.items():
            t.set(row, k, v)

    def _new_ability(self, row, look, name, text="", battle=None, **vals):
        """An ability row and its content row, copied from the row `look`. battle: the name shown when a summon strikes ("": its
        own name; None: the look's)."""
        t, content = self.mm.table("ability"), self.mm.table("content")
        like = self.idm.content(("ability", look))
        t.add({"sort_id": row, **vals}, copy_of=look, id=row)
        cid = CONTENT + row
        vals = {"type_id": 4, "type_value": row, "mes_id_name": self.say(self.key("SPELL_NAME", row), name) if name else "None",
                "mes_id_description": self.say(self.key("SPELL_INF", row), text) if text else "None"}
        if battle is not None:
            vals["mes_id_battle"] = self.say(self.key("SPELL_CALL", row), battle) if battle else "None"
        content.add(vals, copy_of=like, id=cid)
        self.idm.contents[("ability", row)] = cid
        return row

    def spell_name(self, slot):
        """An attack's name without its icon."""
        x = self.spell_specs[slot]
        cid = None if x.name else self.pristine.content(("ability", x.row))
        return x.name or pr_plain(self.content_text(cid))

    def port_spells(self):
        """Each attack's own row: the PR's (Is) or a new one (Like), then all of it from the ROM's record. The spells the field
        menu casts keep the menu side of vanilla's row of that slot."""
        t, content = self.mm.table("ability"), self.mm.table("content")
        new = 0
        self.idm.spells.clear()
        for slot, x in sorted(self.spell_specs.items()):
            u = self.use_of(slot)
            row = x.row
            if x.new:
                row = self._new_ability(FIRST + slot, x.row, self._icon_of(x) + x.name, x.text, x.battle)
                self.added_spells[slot] = row
                new += 1
            elif x.name or x.text:
                cid = self.idm.content(("ability", row))
                if x.name:
                    content.set(cid, "mes_id_name", self.say(self.key("SPELL_NAME", row), self._icon_of(x) + x.name))
                if x.text:
                    content.set(cid, "mes_id_description", self.say(self.key("SPELL_INF", row), x.text))
            self._write_use(row, u, enemy=slot >= ENEMY)
            if t[row]["type_id"] == "9":        # a creature's attack is free: its spell (port_spell_copies) has the price
                t.set(row, "use_value", 0)
                t.set(row, "ability_wait", 0)
            old = self.pristine.spell(slot) if slot in MENU_SLOTS else None
            menu = self.gd.table("ability")[old]["menu_function_group_id"] if old else 0
            t.set(row, "menu_function_group_id", menu)
            self.idm.spells[slot] = row
        for power, c in self.stop_of.items():
            self.mm.table("condition").set(c, "until_value", FX.STOP_TIME * power)
        self.report["tables"]["spells"] = {"slots": len(self.spell_specs), "new rows": new}
        self.log(f"ability: {len(self.spell_specs)} attacks written whole, {new} on new rows; Stop lengths {self.stop_of}")

    def _icon_of(self, x):
        """The icon a name starts with: the PR row's."""
        m = re.match(r"<IC_[A-Z0-9_]+>", self.content_text(self.pristine.content(("ability", x.row))) or "")
        return m.group(0) if m else ""

    def port_spell_copies(self):
        """The rows made from an attack's own, after its look is known (port_looks): one per magic list that teaches it but
        isn't its kind, and one per weapon that casts it."""
        t = self.mm.table("ability")
        content = self.mm.table("content")
        for kind, slot in sorted(self.taught()):
            row = self.idm.spells.get(slot)
            if row is None:
                raise F4.LayoutError(f"a {kind} list teaches attack {slot} {self.spell_records[slot].name!r}, which the mod's table doesn't tell")
            group, type_id, icon = self.KINDS[kind]
            jobs = self.job_rows(self.kind_jobs(kind))
            x, u = self.spell_specs[slot], self.use_of(slot)
            name = icon + self.spell_name(slot)
            if (kind, slot) in self.learned_rows:              # the PR has a row for the spell itself: the summon spells
                mine = self.learned_rows[kind, slot]
                cid = self.idm.content(("ability", mine))
                if x.name:
                    content.set(cid, "mes_id_name", self.say(self.key("SPELL_NAME", mine), name))
                if x.text:
                    content.set(cid, "mes_id_description", self.say(self.key("SPELL_INF", mine), x.text))
            elif kind == self.kind_of_row(row) and kind not in ("summon", "tools"):
                mine = row
            else:
                like = self.pristine.content(("ability", x.row))
                text = x.text or self.gd.messages("system").get((self.gd.table("content").rows.get(like) or {}).get("mes_id_description"), "")
                mine = self._new_ability(LEARNED[kind] + slot, row, name, text)
            if self.mm.table("content")[self.idm.content(("ability", mine))]["mes_id_description"] == "None":
                self.skip(f"attack {slot} {self.spell_name(slot)}: a spell the player learns has no description")
            keep = t[mine]["battle_function_group_id"] if (kind, slot) in self.learned_rows and self.effect_groups(mine) else None
            self._write_use(mine, u)
            if keep:                                           # Asura: her spell picks one of her attacks
                t.set(mine, "battle_function_group_id", keep)
            own = t[row]["type_id"]                            # its school decides the stat it uses; a monster's attack has none
            for k, v in {"ability_group_id": group, "type_id": type_id if own == "13" or (kind, slot) in self.learned_rows else own, "use_job_group_id": jobs, "condition_group_id":
                         t[mine]["condition_group_id"] if self.kind_of_row(row) == kind else 93, "reaction_type": t[mine]["reaction_type"],
                         "battle_effect_asset_id": t[row]["battle_effect_asset_id"]}.items():
                t.set(mine, k, v)
            self.learned_ids[kind, slot] = mine
        for it in self.item_records:
            slot = it.equip.get("spellCast") if it.kind == "weapon" and it.id in self.item_specs else 0
            if not slot:
                continue
            row = self.idm.spells.get(slot)
            if row is None:
                raise F4.LayoutError(f"weapon {it.id} {it.name!r} casts attack {slot}, which the mod's table doesn't tell")
            u = self.use_of(slot)
            mine = self._new_ability(CASTS + it.id, row, self._icon_of(self.spell_specs[slot]) + self.spell_name(slot))
            self._write_use(mine, u)
            for k, v in {"standard_value": self.cast_power(u, it.spell_power), "use_value": 0, "ability_wait": 0, "ability_group_id": 0,
                         "type_id": 1 if slot < SPIRIT else 2, "use_job_group_id": EVERYONE, "condition_group_id": 0,
                         "menu_function_group_id": 0}.items():
                t.set(mine, k, v)
            self.cast_ids[it.id] = mine
        n = {k: sum(kind == k for kind, _ in self.learned_ids) for k in self.KINDS}
        self.report["tables"]["learned spells"] = n
        self.log(f"ability: learned {n}, {len(self.cast_ids)} weapon casts")

    def effect_groups(self, row):
        """Whether a row's function picks another ability (function 46, a random one of a group)."""
        r = self.gd.table("function_group").rows.get(int(self.gd.table("ability")[row]["battle_function_group_id"]))
        return bool(r) and r["function1_id"] == "46"

    @staticmethod
    def cast_power(u, hits):
        """The power of a weapon's cast: the SNES hits `hits` times with it, the PR once."""
        return u.power * hits if u.functions and u.functions[0][0] in (1, 3) and hits else u.power

    # --- items ----------------------------------------------------------------------------------
    def add_items(self):
        """Every item's PR row and content row, before their values: the port's id map then names the mod's items."""
        missing = [i.id for i in self.item_records if i.id not in self.item_specs and i.id not in self.mod.layout.nothing
                   and i.id != 255 and i.name.strip("\\x ")]
        if missing:
            raise F4.LayoutError(f"items the mod's table doesn't tell: {missing}")
        content = self.mm.table("content")
        self.idm.items.clear()
        n = 0
        for kind in ("weapon", "armor", "item"):
            t = self.mm.table(kind)
            for i, r in list(t.rows.items()):
                t.set(i, "sort_id", int(r["sort_id"]) * SORT_STEP)
        after = {}
        for i, x in sorted(self.item_specs.items()):
            kind = self.item_records[i].kind
            row, t = x.row, self.mm.table(kind)
            like = self.pristine.contents[kind, x.row]
            icon = re.match(r"<IC_[A-Z0-9_]+>", self.content_text(like))
            icon = f"<{x.icon}>" if x.new and x.icon else icon.group(0) if icon else ""
            if x.new:
                after[kind, x.row] = after.get((kind, x.row), 0) + 1
                row = t.add({"sort_id": int(t[x.row]["sort_id"]) + after[kind, x.row]}, copy_of=x.row, id=FIRST + i)
                content.add({"type_value": row}, copy_of=like, id=ITEM_CONTENT + i)
                like = ITEM_CONTENT + i
                self.added_items[i] = x.row
                n += 1
            if x.name:
                content.set(like, "mes_id_name", self.say(self.key("ITEM_NAME", i), icon + x.name))
            self.idm.items[i] = (kind, row)
            self.idm.contents[kind, row] = like
        rows = [r for r in self.idm.items.values()]
        twice = {r for r in rows if rows.count(r) > 1}
        if twice:
            raise ValueError(f"two items on one PR row: {sorted(twice)}")
        self.report["tables"]["new items"] = n
        self.log(f"items: {len(self.item_specs)} tied, {n} on new rows")

    def stats_of(self, it):
        return {k: it.stats.get(k, 0) for k in F4.STAT_BITS}

    def prices(self, i):
        """buy, sell and whether a shop takes it: half the price but for what the shop code itself names."""
        rules, price = self.mod.layout.sell_rules(), self.item_records[i].price
        return {"buy": price, "sell": 1 if i in rules["one_gil"] else price // 2, "sales_not_possible": int(i in rules["never"])}

    def equip_jobs(self, mask):
        jobs = self.class_jobs()
        return self.job_rows({jobs[b] for b in jobs if mask >> b & 1})

    def weapon_row(self, i):
        it = self.item_records[i]
        e, es = it.equip, it.element_status
        elem, status = es.get("element", 0), es.get("status", 0)
        active = sorted(FX.elements(elem) - {AIR})              # the PR's air only counts against who is weak to it
        cast = e.get("spellCast")
        return {"attack": e["attack"], "accuracy_rate": e["attackPct"], "evasion_rate": 0, "critical_rate": 0,
                "attribute_id": active[0] if active else 0,
                "attribute_group_id": self.attribute_group(*((a, 0) for a in active)) if active else 0,
                "weak_attribute": self.attribute_group(*((a, 5) for a in FX.elements(elem))) if FX.elements(elem) else 0,
                "wear_function_group_id": DRAINING if elem & FX.DRAINS else 0, "wear_condition_group_id": self.item_specs[i].wears,
                "additional_condition_group_id": self.condition_group(FX.conditions(status), rate=30),
                "effective_species": self.species_mask(e["creatureType"]), "magnetic_force": int(e["metallic"]),
                "throw_flag": int(bool(e["flags"] & 0x40)), "back_flag": int(bool(e["flags"] & 0x20)),
                "two_handed_flag": e["weaponType"] & 1, "trigger_ability_id": self.cast_ids.get(i, 0),
                "invalid_reflection": int(bool(cast) and self.spell_records[cast].props["noReflect"]),
                "equip_job_group_id": self.equip_jobs(it.equip_mask), "magic": 0, **self.stats_of(it), **self.prices(i)}

    def armor_row(self, i):
        it = self.item_records[i]
        e, es = it.equip, it.element_status
        elem, status = es.get("element", 0), es.get("status", 0)
        kind = 402 if elem & FX.VERY else 2
        return {"defense": e["attack"], "evasion_rate": e["attackPct"], "ability_defense": e["magicDefense"],
                "ability_evasion_rate": e["magicDefensePct"], "magnetic_force": int(e["metallic"]),
                "resistance_attribute": self.attribute_group(*((a, kind) for a in FX.elements(elem))) if FX.elements(elem) else 0,
                "resistance_condition": self.condition_group(FX.conditions(status, forms=True)),
                "resistance_species": self.species_mask(e["creatureType"]), "wear_condition_group_id": self.item_specs[i].wears or (ABSORBING if elem & FX.DRAINS else 0),
                "parts_group_id": PARTS[it.part], "equip_job_group_id": self.equip_jobs(it.equip_mask), "magic": 0,
                **self.stats_of(it), **self.prices(i)}

    def item_row(self, i):
        it, x = self.item_records[i], self.item_specs[i]
        t = self.mm.table("item")[self.idm.item(i)[1]]
        vals = self.prices(i)
        if it.use:
            u = self.use_of(item=i)
            fn = self.function_group(u.functions)
            vals.update(u.columns(), attribute_id=min(u.elements, default=0), battle_function_group_id=fn,
                        system_id=u.system)
            field = x.field if x.field is not None else t["menu_function_group_id"] != "0"
            vals["menu_function_group_id"] = fn if field else 0
        elif x.new:
            vals.update(battle_function_group_id=0, menu_function_group_id=0)
            if x.teaches is not None:
                old = self.mm.table("function_group")[int(t["menu_function_group_id"])]      # the PR scroll's: (47, 4, spell, 22)
                vals["menu_function_group_id"] = self.function_group([(int(old["function1_id"]), int(old["function1_value1"]),
                                                                       self.learned_ids["summon", x.teaches], int(old["function1_value3"]))])
        if x.key is not None:
            vals["type_id"] = 2 if x.key else 1
        return vals

    def species_mask(self, mask):
        return self.species_group([FX.SPECIES[b] for b in FX.SPECIES if mask & b]) if mask else 0

    def port_items(self):
        content = self.mm.table("content")
        for i, (kind, row) in sorted(self.idm.items.items()):
            t = self.mm.table(kind)
            for k, v in {"weapon": self.weapon_row, "armor": self.armor_row, "item": self.item_row}[kind](i).items():
                t.set(row, k, v)
        for kind, stat in (("weapon", "attack"), ("armor", "defense")):
            table = self.mm.table(kind)
            for row, key in equipment_order(table.rows, stat):
                table.set(row, "sort_id", key)
        for i, (kind, row) in sorted(self.idm.items.items()):
            x = self.item_specs[i]
            if x.text:
                facts = self.facts(i)
                content.set(self.idm.item_content(i), "mes_id_description",
                            self.say(self.key("ITEM_INF", i), x.text + ("\n" + facts if facts else "")))
            elif x.new:
                self.skip(f"item {i} {x.name}: no description")
        self.log("; ".join(f"{k}: {len(self.mm.table(k).changed)} rows" for k in ("weapon", "armor", "item")))

    HELP_LINE = 100                 # letters: the longest line of the PR's own help texts

    def facts(self, i):
        """The second line of a piece of equipment's description: what its record does, in the remaster's phrases, or in fewer
        words when that is longer than a line of the help window."""
        for short in (False, True):
            text = self.facts_said(i, short)
            if len(text) <= self.HELP_LINE:
                break
        return text

    def facts_said(self, i, short):
        it = self.item_records[i]
        e, es = it.equip, it.element_status
        if not e:
            return ""
        elem, status, sp = es.get("element", 0), es.get("status", 0), e["creatureType"]
        names = [ELEMENT_NAMES[a] for a in sorted(FX.elements(elem))]
        say = slashed if short else listed
        some = "ailments" if short else "various status ailments"
        out = []
        if it.kind == "weapon":
            if names:
                out.append(f"{say(names)}{'' if short else ' elemental'}")
            if elem & FX.DRAINS:
                out.append("absorbs HP")
            if status:
                out.append(f"{'causes' if short else 'may cause'} {ailments(status, some, say)}")
            if sp:
                out.append(f"{'bane of' if short else 'effective against'} {kinds(sp, True, say)}")
            if e.get("spellCast"):
                out.append(f"casts {self.spell_name(e['spellCast'])}{'' if short else ' when used in battle'}")
        else:
            if names:
                out.append(f"{'nullifies' if elem & FX.VERY else 'halves'} {say(names)}{'' if short else ' damage'}")
            if elem & FX.DRAINS:
                out.append("absorbs elements")
            if sp:
                out.append(f"{'resists' if short else 'resistant to'} {kinds(sp, False, say)}{'' if short else ' attacks'}")
            if status:
                out.append(f"prevents {ailments(status, some, say)}")
        text = "; ".join(out)
        return text[:1].upper() + text[1:] + "." if text else ""

    # --- characters -----------------------------------------------------------------------------
    STATS = (("level", "lv"), ("hp", "hp"), ("mp", "mp"), ("strength", "strength"), ("stamina", "vitality"), ("agility", "agility"),
             ("intellect", "intelligence"), ("spirit", "spirit"), ("experience", "exp"), ("critBonus", "luck"))
    HELD = (("rightHand", 1), ("leftHand", 2), ("armor", 3), ("helmet", 4), ("shield", 5))      # ("shield": the arms)
    BARE = {1: 224, 2: 224, 3: 225, 4: 226, 5: 227}     # the PR's "nothing" of each place; a 0 there stops a battle's first command
    FIST = 127                                          # and of a hand that strikes bare
    START_SPELLS = 100                                  # + the character row: the ability_random_group of what it knows at first

    TWO_WEAPONS = 210                                   # the trait of who holds a weapon in each hand

    def port_characters(self):
        """Each character record whole: level, HP, MP, stats, EXP, what it holds (an empty place holds the PR's "nothing") and
        the spells it knows from the start (a group of ability_random_group, as the PR keeps them)."""
        t, group, ability = self.mm.table("character_status"), self.mm.table("ability_random_group"), self.gd.table("ability")
        lists, jobs = self.mod.class_spell_lists(), self.class_jobs()
        kinds, spells = self.list_kinds(), self.mod.spell_lists()
        known = {}
        for r in self.gd.table("ability_random_group"):
            known.setdefault(int(r["group_id"]), []).append(int(r["ability_id"]))
        for slot, c in enumerate(self.mod.characters()):
            row, p, e = self.idm.character(slot), c["props"], c["equip"]
            for k, col in self.STATS:
                t.set(row, col, p[k])
            t.set(row, "job_id", jobs[p["class"]])
            hands = {k: e.get(f, 0) not in self.mod.layout.nothing for f, k in self.HELD}
            for f, k in self.HELD:
                if hands[k]:
                    cid = self.idm.item_content(e[f])
                    if cid is None:
                        raise F4.LayoutError(f"character {slot} starts with item {e[f]}, which the mod's table doesn't tell")
                elif k <= 2 and (int(t[row][f"content_id{k}"]) == self.FIST or k == 1 and not hands[2]):
                    cid = self.FIST
                else:
                    cid = self.BARE[k]
                t.set(row, f"content_id{k}", cid)
            # what the PR gives a character besides spells (its command's helper) stays
            mine = [a for a in known.get(int(t[row]["ability_random_group_id"]), ()) if ability[a]["ability_group_id"] == "0" and a != self.TWO_WEAPONS]
            # a hand that may not hold what the record puts there is left out of the character's gear for good, and every
            # screen that adds the hands up stops with an error: who fights with both needs the arm and the trait
            t.set(row, "dominant_arm", p["rightHanded"] + 2 * p["leftHanded"])
            if p["rightHanded"] and p["leftHanded"]:
                mine.append(self.TWO_WEAPONS)
            for k in lists[p["class"]]:
                if k is not None:
                    mine += [self.learned_ids[kinds[k], s] for s in spells[k]["initial"] if s not in (0, 255)]
            gid = self.START_SPELLS + row if mine else 0
            for a in mine:
                group.add({"group_id": gid, "ability_id": a, "invocation_rate": 0, "condition_group_id": 0})
            t.set(row, "ability_random_group_id", gid)
        self.log(f"character_status: {len(t.changed)} rows")

    def port_learning(self):
        """What each class learns by level: all of the learning table is the ROM's lists."""
        t = self.mm.table("learning")
        jobs, kinds, spells = self.class_jobs(), self.list_kinds(), self.mod.spell_lists()
        want = {}
        for c, lists in self.mod.class_spell_lists().items():
            if c not in jobs or c == 14:                # (14: a second number for class 13's job)
                continue
            for k in lists:
                if k is not None:
                    want.setdefault(jobs[c], []).extend((lv, self.learned_ids[kinds[k], s]) for lv, s in spells[k]["learned"])
        flat = [(job, lv, a) for job, xs in sorted(want.items()) for lv, a in sorted(xs)]
        rows = sorted(t.rows)
        for n, (job, lv, a) in enumerate(flat):
            vals = {"type_id": 1, "value1": lv, "value2": 0, "job_id": job, "content_id": self.idm.content(("ability", a))}
            if n < len(rows):
                for k, v in vals.items():
                    t.set(rows[n], k, v)
            else:
                t.add(vals)
        for rid in rows[len(flat):]:                    # a row for nobody
            t.set(rid, "job_id", 0)
        self.report["tables"]["learning"] = len(flat)
        self.log(f"learning: {len(flat)} spells by level for {len(want)} jobs")

    TOP_LEVEL = 149                                     # New Game+ raises the cap to this

    def port_levels(self):
        """Each actor's level table whole, onto the growth and EXP groups of its character: a SNES row `level` (from it to the
        next) is the PR's row level + 1, rows from the level the character starts at up to TOP_LEVEL. A character without a table
        of its own on the PR (Golbez shares Cecil's) gets one. From level 70 on both pick one of 8 gains at random: the
        PR's (insert_type_2 = 2) are the parameter_set rows of the group."""
        gc, ex = self.mm.table("growth_curve"), self.mm.table("exp_table")
        inter, status, sets = self.mm.table("intermediate_growth_curve"), self.mm.table("character_status"), self.mm.table("parameter_set")
        gidx = {(int(r["group_id"]), int(r["lv"])): int(r["id"]) for r in gc.rows.values()}
        eidx = {(int(r["group_id"]), int(r["lv"])): int(r["id"]) for r in ex.rows.values()}
        slots = {}
        for slot, actor in enumerate(self.mod.actor_ids()):
            slots.setdefault(actor, slot)
        used, late = {}, {}
        for actor, m in self.mod.levels().items():
            row = self.idm.character(slots[actor])
            g = int(status[row]["growth_curve_group_id"])
            if not m["rows"]:
                raise F4.LayoutError(f"level table of actor {actor}: {m.get('problem')}")
            if g in used:                               # another actor's: a group of its own
                g = max(int(r["group_id"]) for r in gc.rows.values()) + 1
                status.set(row, "growth_curve_group_id", g)
                inter.add({"character_id": row, "job_id": status[row]["job_id"], "growth_curve_group_id": g, "exp_table_group_id": g})
            used[g] = actor
            p = self.mod.characters()[slots[actor]]["props"]
            total, start = p["expLastLevel"], m["start"]
            for lv in range(start, self.TOP_LEVEL + 1):
                if (g, lv) not in eidx:
                    eidx[g, lv] = ex.add({"type_id": 1, "group_id": g, "lv": lv, "total_exp": 0})
                ex.set(eidx[g, lv], "total_exp", min(total, p["experience"]) if lv == start else total)
                if lv == self.TOP_LEVEL:
                    break
                e = m["rows"][min(lv, F4.LAST_ROW + 1)]
                total += e["exp"]
                late_row = isinstance(e["gains"], list)
                if (g, lv + 1) not in gidx:
                    like = gidx.get((g, 99)) or gidx[1, 99]
                    gidx[g, lv + 1] = gc.add({"group_id": g, "lv": lv + 1}, copy_of=like)
                rid = gidx[g, lv + 1]
                vals = {"insert_type_1": 2, "hp_value1": e["hp"], "hp_value2": e["hp"] + e["hp"] // 8, "mp_value1": e["mp"],
                        "mp_value2": e["mp"] + e["mp"] // 8, "insert_type_2": 2 if late_row else 1, "insert_type_3": 1, "magic": 0, "luck": 0,
                        **{k: 0 if late_row else e["gains"].get(k, 0) for k in F4.STAT_BITS}}
                for k, v in vals.items():
                    gc.set(rid, k, v)
            late[row] = m["rows"][F4.LAST_ROW + 1]["gains"]
            old = [i for i, r in sets.rows.items() if int(r["growth_curve_group_id"]) == g]
            for k, gains in enumerate(late[row]):
                vals = {"growth_curve_group_id": g, "magic": 0, "luck": 0, **{s: gains.get(s, 0) for s in F4.STAT_BITS}}
                if k >= len(old):
                    sets.add(vals)
                    continue
                for c, v in vals.items():
                    sets.set(old[k], c, v)
        self.late_gains = late
        self.report["tables"]["levels"] = {"groups": {g: a for g, a in used.items()}}
        self.log(f"levels: {len(used)} tables to level {self.TOP_LEVEL} (growth_curve {len(gc.changed)} rows, exp_table {len(ex.changed)} rows)")

    # --- names ----------------------------------------------------------------------------------
    def port_names(self):
        """Items, attacks and monsters are named where their rows are written; the PR's own characters keep the PR's names."""
        names, van = self.mod.img.texts("characterNames"), self.van.img.texts("characterNames")
        for slot, (a, b) in enumerate(zip(names, van)):
            if a.lower() != b.lower():
                self.skip(f"character name {slot}: {b} is {a} in the mod")

    # --- monsters -------------------------------------------------------------------------------
    MONSTERS = range(224)
    LIBRA, UNDEAD, FLOATS = 1, 2, 21                    # monster_flag ids: a scan fails, healing hurts, drawn in the air
    COMES_IN = {"side": 2, "air": 4, "boss": 6}         # in_type_id
    DROP_RATES = {0: 0, 1: 5, 2: 25, 3: 100}            # of 100, by the record's two bits (battle/win.asm)
    BOSS_DEATH, PLAIN_DEATH = 2, 1                      # disappear_type_id
    EGG = 103                                           # initial_condition: in its egg

    def monster_weak(self, m):
        """[(attribute, type)] of a monster's elements: weak, very weak, half, immune, absorbs; one weak to air is up in the air
        (its record's bit makes it float), where earth can't reach it."""
        weak, strong = m.props["weakElements"], m.props["strongElements"]
        out = [(a, 401 if weak & FX.VERY else 1) for a in FX.elements(weak)]
        kind = 4 if strong & FX.DRAINS else 402 if strong & FX.VERY else 2
        out += [(a, kind) for a in FX.elements(strong)]
        if AIR in FX.elements(weak):
            out.append((EARTH, 3))
        # the ROM asks "weak" first for a blow, "strong" first for a spell: the PR has one answer, the spell's
        strong = {a for a, t in out if t not in (1, 401)}
        return [(a, t) for a, t in out if t not in (1, 401) or a not in strong]

    def always_fail_on_bosses(self):
        """The ailments no attack gives a boss: each one's attacks all have the record's boss bit (or the mod has none)."""
        got = set()
        for s in range(len(self.spell_records)):
            r = self.spell_records[s].props
            if s in self.spell_specs and not r["boss"]:
                got |= FX.conditions(self.es[r["element"]]["status"], forms=True)
        return frozenset(c for c in FX.conditions(0xFFFF, forms=True) if c not in got)

    def flying(self):
        """The monsters drawn in the air: those of fights whose only kind is flagged so."""
        votes = {}
        for f in self.mod.formations():
            if len(f["monsters"]) == 1:
                votes.setdefault(f["monsters"][0][0], []).append(bool(f["raw"]["flags2"] & 0x40))
        return {m for m, v in votes.items() if sum(v) * 2 > len(v)}

    def port_monsters(self):
        """Every monster record whole onto its PR row; one without a row gets FIRST + its slot. The look (monster_asset) is
        ff4_art's, the script ff4_ai's."""
        t, base, msg = self.mm.table("monster"), self.gd.table("monster"), self.gd.messages("system")
        flags = {}
        for r in self.gd.table("monster_flag_group"):
            flags.setdefault(int(r["group_id"]), set()).add(int(r["monster_flag_id"]))
        bosses, flying, evades = self.always_fail_on_bosses(), self.flying(), FB.rates_loaded(self.mod.data)
        lives = FB.spared(self.mod.data)[0]     # (nothing kills these kinds outright; the ones that only spells spare are in the spells' rules)
        scan = [s for s in self.spell_specs if self.spell_records[s].props["effect"] == SCAN]
        shy = bool(scan) and all(self.spell_records[s].props["boss"] for s in scan)
        names = 0
        van = self.van.monsters()
        for m in self.mod.monsters()[:len(self.MONSTERS)]:
            x, row = self.monster_specs.get(m.id), self.pristine.monster(m.id)
            if m.id not in self.monster_specs and (row is None or m.name != van[m.id].name):
                raise F4.LayoutError(f"monster {m.id} {m.name!r} (was {van[m.id].name!r}): the mod's table doesn't tell who it is")
            if row is None:
                if not isinstance(x, Like):
                    raise F4.LayoutError(f"monster {m.id} {m.name!r}: no PR row and no row to copy")
                row = t.add({"script_id": 0}, copy_of=x.row, id=FIRST + m.id)
                self.added_monsters[m.id] = row
            name = x.name if isinstance(x, Like) else x
            if name:
                t.set(row, "mes_id_name", self.say(self.key("MON_NAME", m.id), name))
                names += 1
            boss, p = bool(m.props["boss"]), m.props
            old = flags.get(int(base[row]["monster_flag_group_id"]), set()) if row in base.rows else set()
            look = (old - {self.LIBRA, self.UNDEAD} - ({self.FLOATS} if name else set())) if not name else set()
            want = look | ({self.LIBRA} if boss and shy else set()) | ({self.UNDEAD} if p["creatureType"] & 0x80 else set()) | (
                {self.FLOATS} if name and m.id in flying else set())
            immune = FX.conditions(p["statusImmunity"], forms=True) | (bosses if boss else frozenset()) | (
                {FX.KO} if p["creatureType"] & lives else set())
            drops = [self.content_of_item(i) for i in m.drops]
            if None in drops:
                raise F4.LayoutError(f"monster {m.id} {m.name!r} drops {m.drops}: an item the mod's table doesn't tell")
            vals = {"lv": p["level"], "hp": p["hp"], "mp": p["hp"] >> 4, "exp": m.exp, "gill": m.gp, "boss": int(boss),
                    "attack_count": m.attack[0], "accuracy_rate": m.attack[1], "attack": m.attack[2],
                    "dodge_times": m.defense[0], "evasion_rate": m.defense[1] * evades[0], "defense": m.defense[2],
                    "ability_defense_rate": m.magic_defense[0], "magic_evasion_rate": m.magic_defense[1] * evades[1],
                    "ability_defense": m.magic_defense[2],
                    "agility": m.speed[0], **dict.fromkeys(("magic", "intelligence", "spirit"), p["magicAttack"]),
                    "species": self.species_mask(p["creatureType"]), "drop_rate": self.DROP_RATES[m.drop_rate],
                    "resistance_attribute": self.attribute_group(*self.monster_weak(m)) if self.monster_weak(m) else 0,
                    "resistance_condition": self.condition_group(immune), "monster_flag_group_id": self.flag_group(want), "initial_condition": 0
                    if name else t[row]["initial_condition"]}
            if name:
                vals["in_type_id"] = self.COMES_IN["boss" if boss else "air" if m.id in flying else "side"]
                vals["disappear_type_id"] = self.BOSS_DEATH if boss else self.PLAIN_DEATH
            for k, c in enumerate(drops, 1):
                vals[f"drop_content_id{k}"], vals[f"drop_content_id{k}_value"] = c, int(bool(c))
            for k in range(1, 5):
                vals[f"steal_content_id{k}"] = drops[0] if k == 1 else 0
            for k, v in vals.items():
                t.set(row, k, v)
        self.report["tables"]["monster"] = {"rows": len(self.MONSTERS), "new rows": len(self.added_monsters), "names": names}
        self.log(f"monster: {len(self.MONSTERS)} written whole, {len(self.added_monsters)} on new rows, {names} named")

    def flag_group(self, flags):
        from ff4_ai import flag_group
        return flag_group(self.mm.table("monster_flag_group"), flags)

    # --- battles --------------------------------------------------------------------------------
    # Where the PR stands a monster's feet, in pixels of the SNES monster field (its 16x16 cells of 8): a party slot's own point
    # and what a unit of monsterN_x/y_position adds. Fitted on vanilla's 1088 monsters (rms 9.5 across, 8.1 down: the PR's
    # hand-tuning), feet = the bottom centre of the SNES picture.
    CELL_FEET = {1: (89.7, 65.7), 2: (86.7, 101.7), 3: (80.9, 136.2), 4: (60.6, 68.1), 5: (56.3, 100.5), 6: (50.5, 133.4),
                 7: (27.9, 65.7), 8: (24.3, 101.7), 9: (17.0, 131.6)}
    OFFSET_PX = (0.764, -0.955)
    PATTERNS = {"any": "110011", "no surprise": "100000", "from behind": "010000"}      # battle_pattern1-6
    SONGS = (7, 12, 27, 0)                              # battle_bgm_asset_id of a battle's song number; 3: what plays goes on
    LOSE_ON, NO_RESULT, NO_FANFARE, BY_HAND = 1, 3, 4, 19       # battle flags; BY_HAND: the auto-battle button is off
    # the PR's background of a SNES one (its number, the other palette): what vanilla's parties have, else the same picture
    BACKGROUNDS = {(0, 0): 1, (0, 1): 1, (1, 0): 5, (2, 0): 6, (3, 0): 17, (4, 0): 2, (4, 1): 2, (5, 0): 13, (6, 0): 16, (7, 0): 4,
                   (7, 1): 4, (8, 0): 7, (8, 1): 9, (9, 0): 3, (10, 0): 21, (11, 0): 10, (11, 1): 11, (12, 0): 19, (12, 1): 20,
                   (13, 0): 12, (13, 1): 12, (14, 0): 14, (15, 0): 8}

    def members(self, f):
        """[{n, slot, type, egg, hidden}] of a formation's monsters in the ROM's order (battle/init.asm)."""
        raw, out, egg = f["raw"], [], {}
        for t in range(3):
            slot, count = raw[f"monster{t + 1}"], raw[f"monster{t + 1}Count"]
            if slot != 0xFF:
                egg.setdefault(slot, raw[f"monster{t + 1}Egg"])         # a monster named twice is one kind, the first
                out += [{"slot": slot, "type": t, "egg": egg[slot]} for _ in range(count)]
        hide = raw["hiddenMonsters"]
        for n, m in enumerate(out):
            m["n"] = n
            m["hidden"] = {0: False, 1: m["type"] == 1 and not any(x["type"] == 1 for x in out[:n]), 2: m["type"] > 0, 3: m["type"] == 2}[hide]
        return out[:8]

    FLOOR = 148                     # the lowest the PR lets a monster stand (its Demon Wall); below that is the window

    def feet(self, f, m):
        """The bottom centre of a member's picture, in pixels of the monster field; None: the ROM has no place for it (15, 15).
        The SNES draws a tall boss on down behind its window; the PR stands it on the floor (Zemus: 184 there, 130 here)."""
        import ff4_art
        if not hasattr(self, "_pictures"):
            self._pictures = ff4_art.Pictures(self.mod.img.data)
            self._places = self.mod.img.read("monsterPosition")
        at, p = self._places[f["raw"]["monsterPosition"]][m["n"]], self._pictures.picture(m["slot"])
        if (at["x"], at["y"]) == (15, 15):
            return None
        w, h = (32, 32) if m["egg"] or p is None else (p.w, p.h)
        return 8 * at["x"] + w / 2, min(8 * at["y"] + h, self.FLOOR)

    def layout_of(self, f, members):
        """{PR slot: (member, x, y)}: each member in the free slot nearest its feet, moved to stand on them; one without a place
        on a free slot's own point."""
        free, out = set(self.CELL_FEET), {}
        for m in sorted(members, key=lambda m: (self.feet(f, m) is None, m["n"])):
            fx, fy = self.feet(f, m) or self.CELL_FEET[5]
            k = min(sorted(free), key=lambda c: (self.CELL_FEET[c][0] - fx) ** 2 + (self.CELL_FEET[c][1] - fy) ** 2)
            free.discard(k)
            if self.feet(f, m) is None:
                fx, fy = self.CELL_FEET[k]
            out[k] = m, round((fx - self.CELL_FEET[k][0]) / self.OFFSET_PX[0]), round((fy - self.CELL_FEET[k][1]) / self.OFFSET_PX[1])
        return out

    def egg_row(self, slot):
        """The row of a monster in its egg: the monster's own, with the egg's condition."""
        t, row = self.mm.table("monster"), self.monster_row(slot)
        if slot not in self.eggs:
            name = self.gd.table("monster").rows.get(row, {}).get("mes_id_name")
            like = next((i for i, r in self.gd.table("monster").rows.items() if r["initial_condition"] == str(self.EGG) and r["mes_id_name"] == name), None)
            if like is None:
                like = t.add({}, copy_of=row, id=EGGS + slot)
            for k, v in t[row].items():
                if k != "id":
                    t.set(like, k, v)
            t.set(like, "initial_condition", self.EGG)
            self.eggs[slot] = like
        return self.eggs[slot]

    def battle_maps(self):
        """{battle: {map: times}} of the random battles, over the maps whose steps bring one."""
        groups, group_of = self.mod.battle_groups(), self.mod.battle_groups()["map_group"]
        rates, out = self.mod.layout.encounter_rates()["map"], {}
        for m in range(F4_MAPS):
            if rates[m]:
                g = groups["map"][group_of[m]]
                for k in range(1, 9):
                    c = out.setdefault(g[f"battle{k}"] + (m >> 8 << 8), {})
                    c[m] = c.get(m, 0) + 1
        return out

    def map_background(self, m):
        """The PR's background of a map's battles; the byte also says whether the map is magnetic."""
        if not hasattr(self, "_grounds"):
            self._grounds = [(p["battleBackground"], int(p["battleBackgroundPalette"])) for p in self.mod.img.read("mapProperties")]
        return self.BACKGROUNDS.get(self._grounds[m])

    def port_formations(self):
        """Every formation whole onto the party of its number (SNES + 1): who, where, song, flags. A party that is vanilla's to
        the last monster and place keeps the PR's own places. What the PR has no column for (who hides, the fights that play
        themselves, a map's background) goes to snes_battles.json (write_battles)."""
        t, base = self.mm.table("monster_party"), self.gd.table("monster_party")
        L = self.mod.layout
        lists, autos, moon, maps = L.battle_lists(), L.auto_battles(), L.moon_maps(), self.battle_maps()
        if L.battle_songs() != self.van.layout.battle_songs():
            raise F4.LayoutError("the battles' songs are others than vanilla's: they need PR songs")
        van, mod = self.van.formations(), self.mod.formations()
        places, monsters = self.van.img.read("monsterPosition"), self.mod.monsters()
        mine = self.mod.img.read("monsterPosition")
        self.eggs, self.battles, moved, new = {}, {}, 0, 0
        for i, f in enumerate(mod):
            members, raw, pid = self.members(f), f["raw"], i + 1
            if not members:
                continue
            if any(self.monster_row(m["slot"]) is None for m in members):
                raise F4.LayoutError(f"formation {i}: a monster without a PR row")
            if pid not in t.rows:
                near = min(base.rows, key=lambda r: (int(base[r]["script_name"]) != 0, abs(r - pid), r))
                t.add({}, copy_of=near, id=pid)
                self.added_parties.add(pid)
                new += 1
            row_of = lambda m: self.egg_row(m["slot"]) if m["egg"] else self.monster_row(m["slot"])  # noqa: E731
            seen = [m for m in members if not m["hidden"] or self.hidden_in_party]
            old = base.rows.get(pid)
            same = old is not None and self.members(van[i]) == members and places[van[i]["raw"]["monsterPosition"]] == mine[raw["monsterPosition"]] \
                and not any(m["slot"] in self.monster_specs and self.monster_specs[m["slot"]] for m in members)
            slots = [k for k in range(1, 10) if old and int(old[f"monster{k}"])]
            if same and sorted(int(old[f"monster{k}"]) for k in slots) == sorted(row_of(m) for m in seen):
                layout, left = {}, list(seen)
                for k in slots:
                    who = [m for m in left if row_of(m) == int(old[f"monster{k}"])]
                    x, y = int(old[f"monster{k}_x_position"]), int(old[f"monster{k}_y_position"])
                    at = self.CELL_FEET[k][0] + self.OFFSET_PX[0] * x, self.CELL_FEET[k][1] + self.OFFSET_PX[1] * y
                    m = min(who, key=lambda m: sum((a - b) ** 2 for a, b in zip(self.feet(f, m) or at, at)))
                    left.remove(m)
                    layout[k] = m, x, y
            else:
                layout = self.layout_of(f, seen)
                moved += 1
            for k in range(1, 10):
                m, x, y = layout.get(k, (None, 0, 0))
                for col, v in {"": row_of(m) if m else 0, "_x_position": x, "_y_position": y, "_group": 1}.items():
                    t.set(pid, f"monster{k}{col}", v)
            a, b, song = raw["flags1"], raw["flags2"], raw["song"]
            boss = any(monsters[m["slot"]].props["boss"] for m in members)
            on_moon = i in maps and all(m in moon for m in maps[i])
            pattern = "from behind" if a & 1 else "no surprise" if b & 1 or boss or on_moon else "any"
            flags = set()
            if b & 2:
                flags.add(self.LOSE_ON)
            if i in lists["no_rewards"]:
                flags.add(self.NO_RESULT)
            elif song == 3 and i not in lists["fanfare"]:
                flags.add(self.NO_FANFARE)
            if b & 1 and song:
                flags.add(self.BY_HAND)
            vals = {"battle_bgm_asset_id": self.SONGS[song], "not_escape": b & 1, "battle_flag_group_id": self.battle_flag_group(flags),
                    "script_name": 0, "appearance_production": 1, "get_value": 0, "get_ap": 0,
                    **{f"battle_pattern{k}": v for k, v in enumerate(self.PATTERNS[pattern], 1)}}
            grounds = {}
            for m, n in maps.get(i, {}).items():
                g = self.map_background(m)
                if g is None:
                    raise F4.LayoutError(f"map {m}: a battle background the PR has none for")
                grounds[g] = grounds.get(g, 0) + n
            if grounds:
                vals["battle_background_asset_id"] = max(sorted(grounds), key=grounds.get)
            for k, v in vals.items():
                t.set(pid, k, v)
            at = {m["n"]: k for k, (m, _, _) in layout.items()}
            rec = {"monsters": [{"snes": m["slot"], "row": row_of(m), "type": m["type"], "slot": at.get(m["n"], 0)} for m in members], "song": song}
            for m, r in zip(members, rec["monsters"]):
                if m["egg"]:
                    r["egg"] = True
                if m["hidden"]:
                    r["hidden"] = True
                    if not r["slot"]:                   # where it will stand; without a place, where the first one did
                        who = m if self.feet(f, m) else members[0]
                        k, (_, x, y) = next((k, v) for k, v in self.layout_of(f, members).items() if v[0] is who)
                        r["place"] = [k, x, y]
            for name, on in (("boss_death", a & 2), ("lose_on", b & 2), ("characters", b & 0x10), ("transparent", b & 0x80),
                             ("moon", on_moon), ("still", i in lists["still"]), ("no_rewards", i in lists["no_rewards"])):
                if on:
                    rec[name] = True
            if b & 0x20 and i in autos:
                rec["auto"] = autos[i].hex()
            self.battles[pid] = rec
        self.report["tables"]["monster_party"] = {"battles": len(self.battles), "new": new, "placed": moved, "eggs": self.eggs}
        self.log(f"monster_party: {len(self.battles)} battles written whole, {new} new, {moved} placed by the ROM's cells; eggs {self.eggs}")

    def battle_flag_group(self, flags):
        """The battle_flag_group of exactly these flags."""
        t = self.mm.table("battle_flag_group")
        have = {}
        for r in t.rows.values():
            have.setdefault(int(r["group_id"]), set()).add(int(r["battle_flag_id"]))
        for g, fs in sorted(have.items()):
            if fs == set(flags):
                return g
        if not flags:
            return 0
        g = max(have) + 1
        for f in sorted(flags):
            t.add({"group_id": g, "battle_flag_id": f})
        return g

    # --- random battles -------------------------------------------------------------------------
    MAP_SETS, STEP = 1000, 5                            # monster_set rows: + the group, + 100 for maps 256 up; what a step counts

    def battle_set(self, sid, group, high):
        """A monster_set row holding a battle group (high: its battles are 256 up)."""
        t, odds = self.mm.table("monster_set"), self.mod.layout.group_odds()
        vals = {}
        for k in range(1, 17):
            vals[f"monster_set{k}"] = group[f"battle{k}"] + 256 * high + 1 if k <= 8 else 0
            vals[f"monster_set{k}_rate"] = round(odds[k - 1] * 1000 / 256) if k <= 8 else 0
        gone = [v for k, v in vals.items() if not k.endswith("rate") and v and v not in self.mm.table("monster_party").rows]
        if gone:
            raise F4.LayoutError(f"battle set {sid}: battles {[g - 1 for g in gone]} have no monsters")
        if sid not in t.rows:
            t.add({}, copy_of=1, id=sid)
        for k, v in vals.items():
            t.set(sid, k, v)
        return sid

    def steps_of(self, rate):
        """map.csv's step columns for a rate of `rate` in 256 a step: a battle comes after any number of steps from 1 on, as
        often as on the SNES on the whole (256 / rate steps between two)."""
        if not rate:
            return {"required_steps_min": 0, "required_steps_max": 0, "subtract_steps": 0}
        return {"required_steps_min": self.STEP, "required_steps_max": max(self.STEP, round(2 * self.STEP * 256 / rate) - self.STEP), "subtract_steps": self.STEP}

    def map_battles(self, m):
        """The map.csv columns of a SNES map's random battles, for whoever writes its PR row (its own or a new room's)."""
        return {"monster_set_id": self.map_sets.get(m, 0), **self.steps_of(self.mod.layout.encounter_rates()["map"][m] if m in self.map_sets else 0)}

    def port_encounters(self):
        """The random battles of every world square and map: monster_set rows with the ROM's groups, the PR's squares and the PR
        rooms tied to the maps pointed at them."""
        import ff4_events as EV
        L, G = self.mod.layout, self.mod.battle_groups()
        squares = self.mod.world_squares()
        area, sets = self.mm.table("encount_area"), self.mm.table("monster_set")
        grid = {int(r["encount_area_grid_number"]): i for i, r in area.rows.items()}
        for k in range(80):                             # 8x8 over the ground, 4x4 under it: the PR has a set for each
            row = area[grid[100 + k if k < 64 else 200 + k - 64]]
            self.battle_set(int(row["foot01_monster_set"]), G["world"][squares[k]], k >= 64)
        moon = area[grid[300]]
        if len(set(squares[80:])) > 1:
            self.skip(f"the moon's four squares have groups {list(squares[80:])}: the PR's moon is one square and got the first")
        self.battle_set(int(moon["foot01_monster_set"]), G["world"][squares[80]], True)
        rates, van = L.encounter_rates(), self.van.layout.encounter_rates()
        if any(rates[k] != van[k] for k in ("overworld", "underground", "moon")):
            self.skip("the worlds' encounter rates are others than vanilla's: the PR's step count of the worlds is still vanilla's")
        self.map_sets = {}
        for m in range(F4_MAPS):
            if rates["map"][m]:
                g = G["map_group"][m]
                sid = self.MAP_SETS + g + 100 * (m >> 8)
                self.map_sets[m] = sid if sid in sets.rows else self.battle_set(sid, G["map"][g], m >> 8)
        # the PR rooms of these maps
        t, used, clash = self.mm.table("map"), {}, []
        for m, rooms in sorted(EV.alignment().items()):
            for pid, *_ in rooms if m < F4_MAPS else ():
                if pid in t.rows:
                    used.setdefault(pid, []).append(m)
        for pid, ms in used.items():
            m = next((m for m in ms if m in self.map_sets), ms[0])
            if len({tuple(self.map_battles(x).items()) for x in ms if x in self.map_sets}) > 1:
                clash.append((pid, ms))
            if m in self.map_sets or int(t[pid]["monster_set_id"]):
                for k, v in self.map_battles(m).items():
                    t.set(pid, k, v)
        without = sorted(set(self.map_sets) - {m for ms in used.values() for m in ms})
        if clash:
            self.skip(f"PR rooms that stand for several maps with other battles (each map's own room needs map_battles): {clash}")
        if without:
            self.skip(f"maps with random battles and no PR room yet: {without}")
        self.report["tables"]["monster_set"] = {"worlds": 81, "maps": len(self.map_sets), "sets": len(set(self.map_sets.values()))}
        self.log(f"monster_set: 81 world squares, {len(set(self.map_sets.values()))} sets for {len(self.map_sets)} maps")

    # --- shops ----------------------------------------------------------------------------------
    def port_shops(self):
        """Every shop's whole list on a product group: the PR's own of that shop, else SHOPS + its number."""
        self.shop_groups = self.shop_ids()
        groups, t = self.mm.table("product_group"), self.mm.table("product")
        used = {}
        for i, r in t.rows.items():
            used.setdefault(int(r["group_id"]), []).append(i)
        for k, stock in enumerate(self.mod.shops()):
            contents = [self.content_of_item(i) for i in stock]
            if None in contents:
                raise F4.LayoutError(f"shop {k}: an item the mod's table doesn't tell ({stock})")
            g = self.shop_groups[k]
            if g not in groups.rows:
                groups.add({}, copy_of=min(groups.rows), id=g)
            rows = used.get(g, [])
            for n, c in enumerate(contents):
                vals = {"content_id": c, "group_id": g, "coefficient": 0, "purchase_limit": 0}
                if n < len(rows):
                    for col, v in vals.items():
                        t.set(rows[n], col, v)
                else:
                    t.add(vals)
            for i in rows[len(contents):]:              # a row of no shop
                t.set(i, "group_id", 0)
            groups.set(g, "mes_id_name", self.shop_title(contents, groups.rows[g]["mes_id_name"]))
        self.report["tables"]["product"] = len(self.shop_groups)
        self.log(f"product: {len(self.shop_groups)} shops written whole ({sum(g >= SHOPS for g in self.shop_groups.values())} on new groups)")

    def shop_title(self, contents, title):
        """What a shop's window is headed with, by what it sells: weapons, armor, both, or items; a shop of the remaster's that
        still sells such things keeps its own (the pubs)."""
        table = self.mm.table("content").rows
        types = tuple(sorted({int(table[c]["type_id"]) for c in contents if c}))
        return SHOP_TITLES.get(types) or (PUB if title == PUB else ITEM_SHOP)

    # --- the bestiary ---------------------------------------------------------------------------
    NOWHERE = 9007                                      # a habitat group without points, as some of the PR's own
    HOMES = 1000                                        # + a monster's slot: its habitat groups

    def port_bestiary(self):
        """One entry a monster the mod's own bestiary lists (`bestiary`, all without it) that is in one of its battles, in the
        ROM's order. An entry is a picture_book row on a line (group) of picture_book_group. A defeated monster with an entry on
        no line stops the battle's end (PictureBookUtility.GetGroupCounts), and Magicite can't take rows out: the PR's entries
        left over go to the monsters in their eggs, counted with their own kind (one beaten in the shell too: PrKit's EggCount),
        then to a second row of an entry there is (only its first is read)."""
        t, groups = self.mm.table("picture_book"), self.mm.table("picture_book_group")
        met = {m["snes"] for b in self.battles.values() for m in b["monsters"]}
        slots = [s for s in self.bestiary if s in met]
        ids, line = sorted(t.rows), {int(r["picture_book_id"]): i for i, r in groups.rows.items()}
        eggs = [s for s in sorted(self.eggs) if s in slots]
        rows = [(s, n, self.monster_row(s), 2 if s in eggs else 1) for n, s in enumerate(slots, 1)]
        rows += [(s, slots.index(s) + 1, self.eggs[s], 2) for s in eggs]
        rows += [rows[k % len(slots)] for k in range(len(ids) - len(rows))]
        homes = self.home_groups(slots)
        for n, (slot, at, mon, kind) in enumerate(rows):
            i = ids[n] if n < len(ids) else t.add({}, copy_of=ids[0])
            for k, v in {"monster_id": mon, "scenario_number": 0, "overwrite_asset_id": 0, "status_display": 1,
                         "habitat_point_group_id": homes.get(slot, self.NOWHERE),
                         "battle_backgroud_id": self.ground_of(slot)}.items():
                t.set(i, k, v)
            g = line.get(i) or groups.add({"picture_book_id": i}, copy_of=min(groups.rows))
            for k, v in {"group": at, "group_type": kind}.items():
                groups.set(g, k, v)
        self.report["tables"]["picture_book"] = len(slots)
        self.log(f"picture_book: {len(slots)} monsters")

    def home_groups(self, slots):
        """{slot: its habitat_point_group}: a row a world with the points where it is met (ff4_habitats)."""
        import ff4_habitats as HB
        t, groups, out = self.mm.table("habitat_point"), self.mm.table("habitat_point_group"), {}
        for slot, worlds in HB.habitats(self, slots).items():
            for world, points in worlds.items():
                gid = out[slot] = self.HOMES + slot
                rows = [t.add({"area_id": a, "group_id": gid, "pos_x": x, "pos_y": y}) for a, x, y in points]
                groups.add({"group_id": gid, "point_max": len(rows), "base_id": rows[0], "asset_group_id": world})
        return out

    def ground_of(self, slot):
        """The background of the first battle a monster is in."""
        t = self.mm.table("monster_party")
        return next((int(t[pid]["battle_background_asset_id"]) for pid, b in self.battles.items() if any(m["snes"] == slot for m in b["monsters"])), 1)

    def write_battles(self):
        """snes_battles.json: what the PR's battle tables have no column for. battles: {party: {monsters: [{snes, row, type (the
        formation's 1st, 2nd, 3rd kind), slot (monsterN of the party; 0: not in it), egg, hidden, place [N, x, y] of a hidden one}],
        song, boss_death, lose_on, characters, transparent, moon (no side strikes first), still, no_rewards, auto (the script of a
        fight that plays itself)}}; maps: {SNES map: background, magnetic, and the map.csv columns of its random battles}."""
        doc = {"battles": self.battles, "maps": {}}
        for m, raw in enumerate(self.mod.img.records("mapProperties")):
            rec = {"background": self.map_background(m)}
            if raw[0] & 0x80:                           # field/rand_battle.asm GetBattleBG; as long as switch $E1 is on
                rec["magnetic"] = True
            if m in self.map_sets:
                rec.update(self.map_battles(m))
            doc["maps"][m] = rec
        doc["shops"] = self.shop_groups
        with open(os.path.join(self.out, "snes_battles.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, separators=(",", ":"))

    # --- ties -----------------------------------------------------------------------------------
    def spell_row(self, slot):
        return self.idm.spells.get(slot)

    def learned_ability(self, spell_list, snes_id):
        return self.learned_ids.get((self.list_kinds().get(spell_list), snes_id))

    def shop_ids(self):
        return {k: self.pristine.shops.get(k) or SHOPS + k for k in range(len(self.mod.shops()))}

    def ability_of_spell(self, snes_id, min_score=0):
        return self.idm.spells.get(snes_id)

    def ids(self):
        """The ties a mod's plugin or events need, SNES ids to PR rows."""
        return {"items": {i: {"content": self.idm.item_content(i), "table": k, "row": r} for i, (k, r) in sorted(self.idm.items.items())},
                "attacks": dict(sorted(self.idm.spells.items())),
                "learned": {kind: {s: {"ability": a, "content": self.idm.content(("ability", a))} for (k, s), a in sorted(self.learned_ids.items()) if k == kind}
                            for kind in self.KINDS},
                "lists": {k: v for k, v in sorted(self.list_kinds().items())}, "casts": dict(sorted(self.cast_ids.items())),
                "copies": dict(sorted(getattr(self, "copies", {}).items())),
                "late_gains": getattr(self, "late_gains", {}),
                "messages": {n: self.key("BMSG", n) for n in sorted(self.messages)},
                "monsters": {m: self.monster_row(m) for m in range(224) if self.monster_row(m)},
                "jobs": self.class_jobs()}

    def write_ids(self):
        with open(os.path.join(self.out, "snes_ids.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(self.ids(), f, indent=1)


DRAINING, ABSORBING = 186, 104                  # function_group: a weapon that drains; condition_group: gear that absorbs elements
PARTS = {"shield": 2, "body": 3, "helmet": 4, "arms": 5}
