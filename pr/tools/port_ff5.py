"""Blind porter for FINAL FANTASY V SNES mods: a mod's ROM -> a Magicite mod for FINAL FANTASY V PR
(the FF V side of the porter; the game-free parts are snes_port, snes_rip, snes_pr_map, prkit).

    .venv/Scripts/python tools/port_ff5.py MOD.sfc --name MyMod [--out DIR] [--vanilla ROM]
    .venv/Scripts/python tools/kit.py port --game ff5 MOD.sfc --name MyMod

Reads the mod and the vanilla ROM (Japanese 1.0 + RPGe 1.1, build/ff5/ffv_rpge.sfc: the base the FF V
mods are built on) through the disassembly's asset list (ff5snes), diffs every record, and writes
the records the mod changed onto the PR rows they belong to (data/ff5_idmap.json): weapons, armor
and items (stats, prices), spells (MP), monsters (stats, EXP, gil, steals, drops, names),
formations, shops, and item, spell and monster names.

A field's SNES value becomes the PR column's through the conversion vanilla shows
(snes_pr_map.fit); a field the mod left alone keeps the PR's own value. What it can't place is
listed in the report (build/port_checks/<Name>_ff5_port.json). The monsters' own scripts go beside
the port's data for the kit's SNES AI host (ff5_ai), which runs them under the SNES battle rules.

Output: pr/mods/<Name>/ (a Magicite folder). Nothing of the ROM is copied except the mod's own data
and text.
"""
import dataclasses
import glob
import hashlib
from collections import Counter, defaultdict
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff5_battle_forms as BF  # noqa: E402
import ff5_idmap as M5  # noqa: E402
import ff5snes as F5  # noqa: E402
import pr_chests as PC  # noqa: E402
import pr_script  # noqa: E402
import snes_pr_map as SM  # noqa: E402
from prkit import gdcache  # noqa: E402
from snes_basedata import fact  # noqa: E402
from snes_port import PR_ROOT, SnesPort, a_an, clean, pr_plain, readable, with_icon  # noqa: E402

SPELL_TRUST = 6.0       # spells past the offset run need this id-map score to be ported
SPELL_PRICES = 0xA0     # the spells a magic shop can sell: every kind the menu lists, blue magic ($82-$9F) last
LEARN = "KIT:learn"       # the kit's SysCall that teaches abilities by content (PrKit/LearnAbility.cs)
BITS = "KIT:snesev_bits"  # the kit's SysCall that sets event VM bits (PrKit/Events/SnesEventRunner.cs)
GET = "KIT:get"           # the kit's SysCall that gives a chain's first content the party lacks (PrKit/GiveFirst.cs)
PICKED = "PRKIT_LEARN_PICKED"   # the message key KIT:learn and KIT:get write the given content's name to

with open(os.path.join(PR_ROOT, "data", "ff5_names.json"), encoding="utf-8") as _f:
    NAMES = json.load(_f)     # RPGe words in the PR's terms (legible weapon names)

# A monster's bytes of flags, a bit at a time, as the PR's groups have them (vanilla's 364 monsters agree; a bit that
# is empty here has no member of its own there).
# elements (attribute_group: attribute, type 1 weak, 3 no effect, 4 absorbed, the word the PR shows): the SNES's order
ELEMENTS = {b: (str(a), f"MSG_SYSTEM_{m:03d}") for b, (a, m) in enumerate(
    ((1, 40), (2, 39), (3, 38), (6, 37), (7, 36), (4, 35), (8, 34), (5, 33)))}
ELEMENT_BITS = {**{b: {(a, "1", word)} for b, (a, word) in ELEMENTS.items()},
                **{b + 8: {(a, "3", "None")} for b, (a, _w) in ELEMENTS.items()},
                **{b + 16: {(a, "4", "None")} for b, (a, _w) in ELEMENTS.items()}}
# statuses a monster is safe from (condition_group), the SNES's three bytes: Darkness, Zombie, Poison, Float, Mini, Toad,
# Petrify, KO; Blink twice, Silence, Berserk, Confuse, Paralyze, Sleep, Old; Regen, -, Slow, -, Stop, -, Reflect twice
IMMUNE_BITS = {b: {(str(c), "1", "0") for c in cs} for b, cs in enumerate(
    ((9,), (38,), (10,), (19,), (13,), (14,), (11,), (5,),
     (21,), (21,), (6, 99, 100, 112), (20,), (12,), (8, 101), (7,), (37,),
     (22,), (), (27,), (), (28, 104, 105), (), (26, 106), (26, 106)))}
# statuses it starts with, of the SNES's third byte: Regen, Haste, Shell, Protect, Reflect (Slow, Stop: no monster has)
START_BITS = {b: {(str(c), "1", "0")} for b, c in ((0, 22), (3, 23), (5, 24), (6, 25), (7, 68))}
# a monster stuck in a wall (the Phoenix Tower's four): on the SNES its battle's way in, in the PR its own row: how it
# comes in, and a status that draws the half of it that sticks out
WALL_INTRO, WALL_IN, BOSS_IN = 0x15, "9", "6"      # battle_prop's first byte; monster.in_type_id
WALL_STATUS = {(str(c), "1", "0") for c in (115, 116, 117, 118)}
KIND_BITS = {b: {(str(k),)} if k else set() for b, k in enumerate((6, 0, 2, 3, 5, 0, 4, 1))}   # creature_type (0x20: heavy)
NEW_KINDS = {b: NAMES["creatures"][str(b)][2] for b in (0x02, 0x20)}      # toads and the heavy: a species the PR lacks (port_new_kinds)
# a weapon's command in place of its blow, where the PR's isn't the ability of that number: X-Fight, Wind Slash, Earthquake
COMMAND_ABILITIES = {23: 1089, 83: 284, 86: 283}
# what a monster is, in the PR's columns: a row alike in all of them is the PR's copy of it, for a later stage of its
# fight (not evasion: Necrophobe's later forms never dodge)
MONSTER_SAME = ("lv", "hp", "mp", "exp", "gill", "attack_count", "attack", "defense", "ability_defense", "agility", "magic",
                "resistance_attribute", "resistance_condition", "species",
                "drop_content_id1", "drop_content_id2", "steal_content_id1", "steal_content_id2")


def _key(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _short_key(text):
    s = _key(text)
    return s[:-1] if len(s) > 1 and s.endswith("1") else s


def abbreviates(short, full):
    """short is an abbreviation of full: its letters in order, the same first letter ("StmcAcid" of
    "Stomach Acid", "EShock" of "Electric Shock"); a trailing 1 is dropped ("Fire1")."""
    s, f = _short_key(short), _key(full)
    if not s or not f or s[0] != f[0]:
        return False
    it = iter(f)
    return all(ch in it for ch in s)


KILLERS = (0x72, 0x73)   # creature bows and spears: param1 = creature-type bits
MAGIC_SWORDS = 1         # weapon_group.group_id of the weapons that take a Magic Sword
# what of a weapon's record (F5.weapon_fields) the PR goes by the item for, whatever its row says (kit PrKit/Ff5/WeaponRules):
# the blocks of the Guardian, the Hardened Dagger and the Defender, Double Lance, the Masamune, the Wonder Rod
BY_ITEM = {0x07: "blocks", 0x0C: "blocks", 0x14: "blocks", 0x1E: "command", 0x2F: "first turn", 0x60: "cycles"}
SURE_HIT = 100           # weapon.accuracy_rate of a weapon whose attack type has no hit rate


def creatures(bits):
    """[(name word, description phrase, PR species or 0)] for a creature-type byte."""
    return [tuple(NAMES["creatures"][b]) for b in sorted(NAMES["creatures"], key=int) if bits & int(b)]


def unpadded(name):
    """A name without the zeros that can fill up its field's end (a mod's own monsters: "Force" and five of them)."""
    return re.sub(r"(\\x00)+$", "", name or "")


def expand_words(name):
    """RPGe abbreviations in a name swapped for the PR's words, whole words only."""
    words = {**NAMES["words"], **NAMES["nouns"]}
    return " ".join(words.get(w, w) for w in name.split(" "))


# FF V's RPGe key item names -> the PR's (both normalised)
KEY_ITEM_NAMES = {"elderbranch": "guardianbranch", "bracelet": "galufsbangle", "1sttablet": "firsttablet",
                  "2ndtablet": "secondtablet", "3rdtablet": "thirdtablet", "4thtablet": "fourthtablet"}


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def script_op(name, i=(), s=(), comment="", r=()):
    """One PR script command (a Mnemonics row)."""
    return pr_script.op(name, i, s, r, comment=comment)



class Port(SnesPort):
    # FF V ports default to the PR's combat (user, 2026-12-11); under the SNES rules the mod's monster scripts run
    # (port_ai)
    combat_rules = "pr"
    # and FF V's SNES ATB on it, on by default (user, 2026-12-11: a seed option, on; kit PrKit/Ff5/OriginalAtb)
    snes_atb = "snes"
    # {weapon: how many escapes it counts} (F5.escapes_counted) of a mod whose image comes without its code; None: read there
    escapes = None

    def __init__(self, mod_data, name, vanilla_data=None, gd=None, idmap=None, out=None, combat=None, atb=None,
                 declared=(), others=None):
        """declared: [{"id", "data"}] catalogue patches the caller says the mod has, for an image that was not
        assembled with them (a seed's options decide them, the shipped base has the defaults).
        others: {a reward's address: what its line calls it} for rewards that are no reward of this game's (an item
        for another player's game): taking one gives nothing here, and is told and recorded like any other."""
        super().__init__(name, "ff5", gd, idmap or M5.load(), out, combat, atb)
        self.van = F5.Game(vanilla_data if vanilla_data is not None else open(F5.vanilla_rom_path(), "rb").read())
        self.mod = F5.Game(mod_data, self.van.rl)
        self.others = {int(at) & 0x3FFFFF: text for at, text in (others or {}).items()}
        self.key_items = {}       # a mod's key items (its reward data's): {id: {"name", "bit", "ram"}}
        # the known code patches the mod carries (patch_catalog: the kit's data/snes_patches.json and the mod's own
        # registered catalogue, base "ff5") and what they give the port:
        # a chest hook's reward codes, a reward table's slots
        found = self.known_patches()
        have = {p["id"] for p in found}
        self.patches = found + [p for p in declared if p["id"] not in have]
        self.chest_codes = {int(k, 16): v for p in self.patches for k, v in p.get("data", {}).get("chest_codes", {}).items()}
        # a mod's progressive rewards: an ability or spell reward id is a slot in a table of chains ({kind: (offset,
        # entry size)}; the patch's data)
        import patch_catalog as PCat
        self.progression = {k: (PCat.offset(at), n) for p in self.patches
                            for k, (at, n) in p.get("data", {}).get("progression", {}).items()}

    # --- ids ----------------------------------------------------------------------------------
    def content_of_item(self, snes_id):
        if snes_id in (0, ARMOR_NONE):
            return 0
        own = self.__dict__.get("item_event_contents", {}).get(snes_id) or self.__dict__.get("gear_contents", {}).get(snes_id)
        return own if own is not None else self.idm.item_content(snes_id)

    def ability_of_spell(self, snes_id):
        pid = self.idm.spell(snes_id)
        if pid is None:
            return None
        off = self.idm.doc.get("spell_offset")
        if off is not None and snes_id < F5.SPELL_NAMES and pid == snes_id + off:
            return pid
        if snes_id in self.idm.doc.get("spell_runs", ()):     # placed by its run's vote
            return pid
        return pid if self.idm.doc.get("score", {}).get(f"spells:{snes_id}", 0) >= SPELL_TRUST else None

    def content_of_spell(self, snes_id):
        pid = self.ability_of_spell(snes_id)
        return self.idm.content(("ability", pid)) if pid is not None else None

    def known_patches(self):
        """[{id, data}] of the catalogue's FF V patches present in the mod (patch_catalog.scan)."""
        return known_patches(self.mod.data, self.van.data)

    def job_syscall(self, job):
        """The PR's SysCall that opens a job (its own name: "ジョブ開放：<the job's Japanese name>"), or None (Freelancer)."""
        if not hasattr(self, "_ja"):
            self._ja = self.gd_text("system_ja")
        pid = self.idm.job(job)
        if pid is None:
            return None
        name = self._ja.get(self.gd.table("job").rows[pid]["mes_id_name"])
        if not name or job == 21:
            return None
        # the game's own calls (its crystal scripts) spell a name or two their own way (風水師 for the job's 風水士): one
        # character apart, same length
        if not hasattr(self, "_job_calls"):
            def build():
                calls = set()
                for f in glob.glob(os.path.join(self.gd.root, "map_*", "**", "*.json"), recursive=True):
                    with open(f, encoding="utf-8") as fh:
                        text = fh.read()
                    if "ジョブ開放" in text:
                        calls.update(re.findall(r'"ジョブ開放：([^"]+)"', text))
                return sorted(calls)
            # every map file read: kept per game data folder (the game's own calls, the same every seed)
            self._job_calls = set(gdcache.memo(self.gd.root, "ff5_job_calls", build, version=1))
        if name in self._job_calls or not self._job_calls:
            return f"ジョブ開放：{name}"
        near = [c for c in self._job_calls if len(c) == len(name) and sum(a != b for a, b in zip(c, name)) == 1]
        return f"ジョブ開放：{near[0]}" if len(near) == 1 else None

    def gd_text(self, file):
        path = os.path.join(self.gd.root, "message", "Assets", "GameAssets", "Serial", "Data", "Message", file + ".txt")
        out = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                k, _, v = line.rstrip(chr(10)).partition(chr(9))
                out[k] = v
        return out

    def chain_of(self, kind, value):
        """A mod's reward id -> what it may give: a progressive reward's chain (its slot's entries up to $FF: learned
        indices, spell ids), else [value]."""
        if kind not in self.progression:
            return [value]
        at, n = self.progression[kind]
        out = []
        for b in self.mod.data[at + n * value: at + n * value + n]:
            if b == 0xFF:
                break
            out.append(b)
        return out

    def reward_contents(self, kind, value):
        """A mod's ability or spell reward -> the PR contents of its chain (those the PR has), in order."""
        f = self.content_of_ability if kind == "ability" else self.content_of_spell
        return [c for c in (f(v) for v in self.chain_of(kind, value)) if c]

    COMMAND_CONTENT = "7"       # content.csv type_id: a battle command

    def content_of_ability(self, index):
        """A learned-abilities index (the menu's ability list) -> the PR content its job learns (learning.csv), or
        None: the SNES job lists and the PR's learning rows agree job by job, in order."""
        if not hasattr(self, "_learned"):
            rows = {}
            for r in self.gd.table("learning").rows.values():
                rows.setdefault(int(r["job_id"]), []).append((int(r["value1"]), int(r["content_id"])))
            self._learned = {}
            for j, job in enumerate(self.van.jobs()[:21]):
                pr = [c for _, c in sorted(rows.get(self.idm.job(j), []))]
                if len(pr) == len(job["abilities"]):
                    for (_, a), c in zip(job["abilities"], pr):
                        self._learned[F5.learned_index(a)] = c
            # a job's own command that none learns (the Monk's Kick): the command's content, by its name's number
            named = {r["mes_id_name"]: int(i) for i, r in self.gd.table("content").rows.items() if r["type_id"] == self.COMMAND_CONTENT}
            for own in {F5.learned_index(a) for job in self.van.jobs()[:21] for a in job["commands"]} - {None}:
                if own not in self._learned and f"MSG_CMD_NAME_{own:02d}" in named:
                    self._learned[own] = named[f"MSG_CMD_NAME_{own:02d}"]
        return self._learned.get(index)

    def starting_job_slots(self):
        """Where a known patch says the starting jobs are, one (job, spell) pair per party member (the patch's data
        "starting_jobs"), or None: the addresses the mod's own command reads."""
        import patch_catalog as PCat
        return next(([PCat.offset(at) for at in p["data"]["starting_jobs"]] for p in self.patches
                     if p.get("data", {}).get("starting_jobs")), None)

    # --- stages -------------------------------------------------------------------------------
    def name_text(self, raw):
        """A character's name as the ROM holds it (letters, $FF past the end) -> text."""
        return clean(self.van.rl.codec("magic_name").decode(raw.rstrip(b"\xff")))

    def port_character_names(self):
        """The names the game gives Lenna, Galuf, Faris and Krile (Bartz's is the player's), when the mod has others."""
        names = character_names(self.mod.data)
        same = character_name_marks(self.van.data)
        msg, n = self.mm.text("system_en"), 0
        for key, raw, mark in zip(CHARACTER_KEYS, names, same):
            if name_mark(raw) == mark:
                continue
            name = self.name_text(raw)
            if name and readable(name):
                msg[key] = name
                n += 1
            elif name:
                self.skip(f"character name {key}: {name!r} has codes no table gives")
        self.report["text"]["character_names"] = n

    def port_levels(self):
        """The EXP each level needs, where the mod changed it."""
        van, mod = level_exp(self.van.data), level_exp(self.mod.data)
        if van == mod:
            return
        t = self.mm.table("exp_table")
        n = 0
        for i, r in t.rows.items():
            if (r["type_id"], r["group_id"]) != CHARACTER_EXP:
                continue
            lv = int(r["lv"]) - 1
            if lv < len(mod) and mod[lv] != van[lv]:
                t.set(i, "total_exp", mod[lv])
                n += 1
        self.report["tables"]["exp_table"] = n

    def items_given(self):
        """The item ids the mod hands out: its shops, chests, event rewards and monsters."""
        out = {i for kind, stock in self.mod.shops() if kind & 7 for i in stock}
        out |= {c.value for c in self.mod.chests(self.chest_codes) if c.kind == "item"}
        for s in self.mod_rewards()["slots"]:
            kind, value = self.slot_reward(s)
            if kind == "item":
                out.add(value)
        return out | {i for m in self.mod.monsters() for i in m.items if i}

    def add_gear(self, van, mod):
        """FF V keeps gear it never gives (the Mythril Staff, the Cursed Shield) and the PR has no row for it. Where the
        mod hands one out: a new PR row, a copy of its nearest kin's (the same equip type, the closest strength) under
        the mod's name (one the mod left alone: the data's, NAMES "unused_gear"; a ROM-free base has no text there)
        -> {"weapon" | "armor": [(kin, the mod's record, new row)]}, whose stats port_rows then sets (a weapon's blow: port_weapon_effects)."""
        given, out = self.items_given(), {"weapon": [], "armor": []}
        ours, old = {int(k, 16): v for k, v in NAMES["unused_gear"].items()}, {v.id: v.name for v in van}
        self.gear_contents, report = {}, {}
        for m in mod:
            if m.kind not in out or m.id not in given or self.content_of_item(m.id) is not None:
                continue
            of = lambda it: self.idm.item(it.id)      # noqa: E731
            kin = [v for v in van if v.kind == m.kind and of(v) and of(v)[0] == m.kind and
                   v.props["equip_type"] == m.props["equip_type"]]
            name = ours.get(m.id) if m.name == old.get(m.id) else clean(m.name)
            if not name or not kin:
                continue
            kin = min(kin, key=lambda v: (abs(v.props["power"] - m.props["power"]), v.id))
            table, row = self.mm.table(m.kind), of(kin)[1]
            new = table.add({"sort_id": max(int(r["sort_id"]) for r in table.rows.values()) + 1}, copy_of=row)
            if m.kind == "armor":
                self.armor_gifts(table, new, name, m, van)
            content = self.mm.table("content")
            like = content.rows[self.idm.item_content(kin.id)]
            key, msg = f"MSG_ITEM_NAME_PRKIT_{m.id:02X}", self.mm.text("system_en")
            icon = re.match(r"(<[^>]*>)?", msg.get(like["mes_id_name"], "")).group(0)
            msg[key] = icon + name
            report[name] = new
            self.gear_contents[m.id] = content.add({"mes_id_name": key, "type_value": new}, copy_of=int(like["id"]))
            out[m.kind].append((kin, m, new))
        if self.gear_contents:
            self.report["new_gear"] = report
        return out

    def armor_gifts(self, table, new, name, m, van):
        """What a new row of armor (add_gear) gives beside its numbers, the mod's instead of its kin's: the stat bonus, and
        the elements and statuses it keeps off, as a piece of the game's that keeps off the same has them."""
        gives = m.props["element_stats"]
        if gives and not gives & 0x80:
            self.skip(f"{name}: it makes elements stronger ({gives:#x}): not ported")
        cols = dict(F5.gear_stats(gives if gives & 0x80 else 0))
        for k, col in (("element_def", "resistance_attribute"), ("status_def", "resistance_condition")):
            like = [self.idm.item(v.id)[1] for v in van if v.kind == "armor" and v.props[k] == m.props[k] and self.idm.item(v.id)]
            if m.props[k] and not like:
                self.skip(f"{name}: {k} {m.props[k]:#x} is no armor's of the game")
            cols[col] = table[like[0]][col] if m.props[k] and like else 0
        for col, value in cols.items():
            table.set(new, col, value)

    def port_items(self):
        van, mod = self.van.items(), self.mod.items()
        idm = self.idm
        added = self.add_gear(van, mod)

        def rows_of(kind):
            return [(v, m) for v, m in zip(van, mod) if idm.item(v.id) and idm.item(v.id)[0] == kind]

        price = ("price", lambda it: it.price, "buy", "identity")
        for kind, specs in (
                ("weapon", [("attack", lambda it: it.props["power"], "attack", "identity"), price]),
                ("armor", [("defense", lambda it: it.props["defense"], "defense", "identity"),
                           ("evade", lambda it: it.props["evade"], "evasion_rate", "identity"),
                           ("mdef", lambda it: it.props["mdefense"], "ability_defense", "identity"),
                           ("mevade", lambda it: it.props["mevade"], "ability_evasion_rate", "identity"), price]),
                ("item", [price])):
            pairs = rows_of(kind)
            touched = self.port_rows(kind, kind, [p[0] for p in pairs], [p[1] for p in pairs],
                                     lambda it: idm.item(it.id)[1], specs, extra=added.get(kind, ()))
            self.resell(kind, touched)
            self.log(f"{kind}: {len(self.mm.table(kind).changed)} rows")
        unmapped = [v.id for v, m in zip(van, mod) if v.kind and m.props != v.props and self.content_of_item(v.id) is None]
        if unmapped:
            self.skip(f"items changed with no PR row: {len(unmapped)} (SNES {[hex(i) for i in unmapped[:12]]})")

    SPELL_FIELDS = (("mp", "mp_cost", "use_value", "identity"),)

    def port_spells(self):
        self.port_spell_rows()
        self.port_spell_prices()

    def mod_price(self, table, i):
        """Entry i of a price table of the mod's own (ff5_mod_code), in gil."""
        at = (table & 0x3FFFFF) + 2 * i
        return F5.price(self.mod.data[at] | self.mod.data[at + 1] << 8)

    def port_spell_prices(self):
        """What a magic shop asks for each spell, when the mod has a price table of its own (ff5_mod_code.spell_prices)."""
        import ff5_mod_code as MC
        table, t, n = MC.spell_prices(self.mod.data, self.van.data), self.mm.table("ability"), 0
        if table is None:
            return
        for s in self.mod.spells()[:SPELL_PRICES]:
            pid, price = self.ability_of_spell(s.id), self.mod_price(table, s.id)
            if pid in t.rows and int(t[pid]["buy"]) != price:
                t.set(pid, "buy", price)
                n += 1
        self.report["spell_prices"] = n
        self.log(f"spell prices: {n} of the mod's own")

    def port_monsters(self):
        van, mod = self.van.monsters(), self.mod.monsters()
        P = lambda k: (lambda m: m.props[k])  # noqa: E731
        specs = [("level", P("level"), "lv", "identity"), ("hp", P("hp"), "hp", "identity"),
                 ("mp", P("mp"), "mp", "identity"), ("exp", P("exp"), "exp", "identity"),
                 ("gil", P("gil"), "gill", "identity"), ("attack", P("attack"), "attack", "identity"),
                 ("attack multiplier", P("attack_mult"), "attack_count", "identity"),
                 ("speed", P("speed"), "agility", "identity"), ("defense", P("defense"), "defense", "identity"),
                 ("evade", P("evade"), "evasion_rate", "identity"), ("magic", P("magic"), "magic", "identity"),
                 ("mdef", P("mdefense"), "ability_defense", "identity"),
                 ("mevade", P("mevade"), "magic_evasion_rate", "identity")]
        pid = lambda m: self.idm.monster(m.id)  # noqa: E731
        self.port_rows("monster", "monster", van, mod, pid, specs)
        self.port_masks("monster", "monster", van, mod, pid, [
            ("elements", lambda m: m.props["element_weak"] | m.props["element_immune"] << 8 | m.props["element_absorb"] << 16,
             "resistance_attribute", "attribute_group", ELEMENT_BITS),
            ("immune", lambda m: m.props["status_immune1"] | m.props["status_immune2"] << 8 | m.props["status_immune3"] << 16,
             "resistance_condition", "condition_group", IMMUNE_BITS),
            ("starts with", lambda m: m.props["status3"], "initial_condition", "condition_group", START_BITS),
            ("kind", lambda m: m.props["creature_type"], "species", "species_group", KIND_BITS)])
        self.port_new_kinds(mod, pid)
        self.port_pictures(van, mod, pid)
        self.free_from_walls()
        t = self.mm.table("monster")
        # steals and drops: rare steal, common steal, common drop, rare drop -> steal 2, steal 1, drop 1, drop 2
        slots = (("steal_content_id2", None), ("steal_content_id1", None),
                 ("drop_content_id1", "drop_content_id1_value"), ("drop_content_id2", "drop_content_id2_value"))
        for v, m in zip(van, mod):
            p = pid(v)
            if p not in t.rows or m.items == v.items:
                continue
            for k, (col, val) in enumerate(slots):
                if m.items[k] == v.items[k]:
                    continue
                c = self.content_of_item(m.items[k])
                if c is None:
                    self.skip(f"monster {v.id} {col}: item {m.items[k]:#x} has no PR row")
                    continue
                t.set(p, col, c)
                if val:
                    t.set(p, val, 1 if c else 0)
        self.report["text"]["monster names"] = self._names(
            self.own_name_keys(t, [(v, m, pid(v)) for v, m in zip(van, mod) if pid(v) in t.rows]), "monster")
        copies = self.carry_to_copies("monster", {pid(v) for v in van}, MONSTER_SAME, but=("script_id",))
        self.report["tables"]["monster copies"] = {str(c): o for c, o in copies.items()}
        self.log(f"monster: {len(t.changed)} rows")

    def port_new_kinds(self, mod, pid):
        """A creature type the PR has no species for (NEW_KINDS), where a weapon of the mod's is made against it: the PR's
        monsters of that type get a species of its own, which the weapon's row then names."""
        aimed = 0
        for it in self.mod.items():
            if it.kind == "weapon":
                aimed |= F5.weapon_fields(it.props).get("kind", 0)
        t, n = self.mm.table("monster"), 0
        groups = SM.GroupTable(self.mm.table("species_group")).groups
        new = {bit: species for bit, species in NEW_KINDS.items() if aimed & bit}
        for m in mod:
            kinds, p = {s for bit, s in new.items() if m.props["creature_type"] & bit}, pid(m)
            if kinds and p in t.rows:
                had = {int(k) for (k,) in groups.get(int(t[p]["species"]), ())}
                t.set(p, "species", self.species_group(had | kinds))
                n += 1
        if new:
            self.report["monsters of a kind the PR lacks"] = n

    def port_pictures(self, van, mod, pid):
        """A monster the mod draws with another one's picture (a boss put in an old one's slot) takes that one's PR
        picture. Its own SNES colors have no place in the PR."""
        t, base = self.mm.table("monster"), self.gd.table("monster")
        done = self.report.setdefault("monster pictures", {})
        for v, m in zip(van, mod):
            if m.gfx[:2] == v.gfx[:2] or pid(v) not in t.rows:
                continue
            like = self.idm.drawn_as(m.gfx)
            if like is None:
                self.skip(f"monster {v.id}: a picture no vanilla monster has")
                continue
            t.set(pid(v), "monster_asset_id", base[like]["monster_asset_id"])
            done[str(pid(v))] = like

    def free_from_walls(self):
        """A monster of a wall that the mod puts in a battle without one (a boss in an old one's slot) comes in as a
        boss does and stands there whole."""
        t = self.mm.table("monster")
        walls = {x for f in self.van.formations() if f.props["intro"] == WALL_INTRO for x in f.monsters if x is not None}
        free = {x for f in self.mod.formations() if f.props["intro"] != WALL_INTRO for x in f.monsters if x is not None}
        statuses = SM.GroupTable(self.mm.table("condition_group")).know({0: WALL_STATUS})
        out = [p for p in map(self.idm.monster, sorted(walls & free)) if p in t.rows and t[p]["in_type_id"] == WALL_IN]
        for p in out:
            t.set(p, "in_type_id", BOSS_IN)
            t.set(p, "initial_condition", statuses.change(1, 0, int(t[p]["initial_condition"])))
        self.report["monsters out of their walls"] = out

    def own_name_keys(self, t, rows):
        """[(vanilla monster, the mod's, its PR name's text key)]. PR monsters share a name line (the four Gilgameshes,
        a boss and an unused copy of it): one the mod names on its own gets a line of its own, or every monster of
        that line would carry its name. The line stays with those the mod left alone, else with the first name."""
        msg, vmsg, n = self.mm.text("system_en"), self.gd.messages("system"), 0
        named = {p: self.snes_name(m) if self.snes_name(m) != self.snes_name(v) else "" for v, m, p in rows}
        lines = defaultdict(list)
        for p in sorted(t.rows):
            lines[t[p]["mes_id_name"]].append(p)
        for key, ps in lines.items():
            names = list(dict.fromkeys(named.get(p, "") for p in ps))
            keeps = "" if "" in names else names[0]
            for name in names:
                if name == keeps or key not in vmsg:
                    continue
                own = f"MSG_MON_NAME_PRKIT_{min(p for p in ps if named.get(p) == name)}"
                msg[own], n = expand_words(name), n + 1
                for p in ps:
                    if named.get(p) == name:
                        t.set(p, "mes_id_name", own)
        self.report["text"]["monster names on a line of their own"] = n
        return [(v, m, t[p]["mes_id_name"]) for v, m, p in rows]

    @staticmethod
    def snes_name(m):
        """A SNES monster's name, "" when it can't be read."""
        name = unpadded(m.name)
        return clean(name) if readable(name) else ""

    def port_formations(self):
        """SNES battles -> their PR monster_party rows (the id map's party). A PR row holds the monsters a battle starts
        with, as every vanilla one does; the members a SNES battle hides come in as hidden_forms says."""
        van, mod = self.van.formations(), self.mod.formations()
        t = self.mm.table("monster_party")
        party = self.idm.party
        pid_of = lambda f: party(f.id) if party(f.id) in t.rows else None  # noqa: E731
        self.hidden_forms(van, mod)
        # a boss that changes form pays once (combat.json, kit PrKit/Ff5/FormRewards)
        self.combat_settings = {**(self.combat_settings or {}), "next_forms": {str(k): v for k, v in BF.NEXT_FORMS.items()}}
        # flee ($80 = can't run), AP, music: each through the conversion vanilla's pairs show
        self.port_rows("monster_party props", "monster_party", van, mod, pid_of,
                       [("can't run", lambda f: int(bool(f.props["flee"] & 0x80)), "not_escape", None),
                        ("ap", lambda f: f.props["ap"], "get_ap", "identity"),
                        ("music", lambda f: f.props["music"], "battle_bgm_asset_id", None)])
        n = self.port_parties([(f"formation {v.id}", party(v.id), m.shown) for v, m in zip(van, mod) if v.shown != m.shown])
        for v, m in zip(van, mod):
            if len(m.shown) > len(v.shown) and pid_of(v):
                self.place_monsters(pid_of(v), m)
        self.log(f"monster_party: {n} formations")

    def place_monsters(self, pid, formation):
        """A battle the mod gives more monsters than the PR's party has places for: they stand as in the vanilla battle
        whose monsters stand most like them on the SNES."""
        t, base = self.mm.table("monster_party"), self.gd.table("monster_party")
        ids = [self.idm.monster(x) for x in formation.shown]
        like = self.idm.stand_like(self.mod.standing(formation))
        if like is None or None in ids:
            return
        party, slots = like
        for k in range(1, 10):
            t.set(pid, f"monster{k}", ids[slots.index(k)] if k in slots else 0)
            for part in ("x_position", "y_position", "group"):
                t.set(pid, f"monster{k}_{part}", base[party][f"monster{k}_{part}"])
        self.report.setdefault("battles placed like another", {})[str(pid)] = party

    BATTLE_SCRIPT_DIR = "Assets/GameAssets/Serial/Res/Battle/BattleScript"

    def hidden_forms(self, van, mod):
        """The mod's battles whose hidden members come in when a monster falls (ff5_battle_forms). One that hides what a
        vanilla battle with a PR battle script hides (the last fight's Neo Exdeath) takes that party's row, script and
        all. Another gets a party for each form and a script that brings them in one after another."""
        t, monsters = self.mm.table("monster_party"), self.mm.table("monster")
        staged = {tuple(v.hidden): v for v in van if v.hidden and int(t[self.idm.party(v.id)]["script_name"])}
        done = self.report.setdefault("battle_forms", {})
        for v, m in zip(van, mod):
            pid = self.idm.party(v.id)
            if not m.hidden or (v.shown, v.hidden) == (m.shown, m.hidden) or pid not in t.rows:
                continue
            forms = BF.chain(self.mod, m)
            if len(forms) < 2:
                continue            # they come in by a turn's script or not at all: the PR's own AI does without
            ids = [[self.idm.monster(x) for x in f] for f in forms]
            if any(None in f for f in ids):
                self.skip(f"formation {m.id}: a later form has no PR row")
                continue
            like = staged.get(tuple(m.hidden))
            if like is not None:
                for col, value in t[self.idm.party(like.id)].items():
                    if col != "id":
                        t.set(pid, col, value)
                holding, done[str(m.id)] = ids[:1], {"party": pid, "as": self.idm.party(like.id)}
            elif any(len(f) != 1 for f in ids):
                self.skip(f"formation {m.id}: a form of several monsters")
                continue
            else:
                holding, done[str(m.id)] = ids[:-1], {"party": pid, "then": self.form_parties(pid, ids)}
            for x in {x for f in holding for x in f}:
                monsters.set(x, "monster_flag_group_id", BF.HOLDS_ON)

    def form_parties(self, pid, forms):
        """One PR party a form (one monster each, in the slot the HP check looks at) and the battle script that swaps
        them. Returns the later forms' parties."""
        t = self.mm.table("monster_party")
        at = next(k for k in range(1, 10) if int(t[pid][f"monster{k}"]))
        for part in ("", "_x_position", "_y_position", "_group"):
            here, there = f"monster{at}{part}", f"monster{BF.FORM_SLOT}{part}"
            a, b = t[pid][here], t[pid][there]
            t.set(pid, here, b)
            t.set(pid, there, a)
        t.set(pid, f"monster{BF.FORM_SLOT}", forms[0][0])
        later = [t.add({f"monster{BF.FORM_SLOT}": f[0]}, copy_of=pid) for f in forms[1:]]
        doc = BF.script(f"sc_b_{self.name.lower()}_forms_{pid}", later, script_op)
        self.mm.asset("battle_script", f"{self.BATTLE_SCRIPT_DIR}/{doc['Name']}.json", doc)
        t.set(pid, "script_name", self.mm.table("script").add({"script_name": doc["Name"]}))
        return later

    def port_shops(self):
        changed = []
        sells = self.ability_shops()
        self.shop_redeems = {}
        for k, ((vt, vi), (mt, mi)) in enumerate(zip(self.van.shops(), self.mod.shops())):
            if (vt, vi) != (mt, mi):
                if sells and (mt & 7) in sells["types"]:
                    # a shop that sells abilities and jobs: stand-in items the kit trades after the shop closes
                    got = [self.shop_reward(i, sells) for i in mi]
                    self.shop_redeems[k] = [g[1] for g in got if g]
                    changed.append((k, lambda got=got: [g[0] if g else None for g in got], mi))
                    continue
                of = self.content_of_spell if (mt & 7) == 0 else self.content_of_item      # a magic shop sells spells
                changed.append((k, lambda of=of, mi=mi: [of(i) for i in mi], mi))
        # The SNES prices belong to the new stock. PR adjustments belong to the original stock.
        self.port_shop_lists(changed, reset_price_adjustments=True)
        self.clear_repriced_shop_adjustments()
        if self.shop_redeems:
            n = sum(len(v) for v in self.shop_redeems.values())
            self.report["ability_shops"] = {"shops": len(self.shop_redeems), "rewards": n}
            self.log(f"ability shops: {len(self.shop_redeems)} shops, {n} abilities and jobs as stand-in items")

    def clear_repriced_shop_adjustments(self):
        """Use the seed's buy price for unchanged stock when the seed reprices the underlying item."""
        products = self.mm.table("product")
        contents = self.gd.table("content").rows
        kinds = {"1": "item", "2": "weapon", "3": "armor", "4": "ability"}
        for pid, product in products.rows.items():
            if product["group_id"] == "0" or product["coefficient"] == "0":
                continue
            stock = contents.get(int(product["content_id"]))
            kind = kinds.get(stock["type_id"]) if stock else None
            if kind is None:
                continue
            item_id = int(stock["type_value"])
            old_item = self.gd.table(kind).rows[item_id]
            if self.mm.table(kind).rows[item_id]["buy"] != old_item["buy"]:
                products.set(pid, "coefficient", 0)

    def ability_shops(self):
        """The mod's shops that sell abilities and jobs (ff5_mod_code.ability_shops), or {}."""
        if not hasattr(self, "_ability_shops"):
            import ff5_mod_code as MC
            self._ability_shops = MC.ability_shops(self.mod.data, self.van.data)
        return self._ability_shops

    STAND_IN_OF = 1         # the PR item a shop's stand-in copies (a potion's row, its uses taken away)

    def shop_reward(self, sid, sells):
        """An ability shop's id -> (the stand-in item's content, the kit's KIT:redeem line after the shop) or None:
        ids below jobs_from are abilities (the menu's ability list), the rest jobs (id - jobs_from). The stand-in is a
        new PR item with the reward's name and the mod's price, sold once, unusable, unsellable."""
        cache = self.__dict__.setdefault("_shop_rewards", {})
        if sid in cache:
            return cache[sid]
        jf = sells.get("jobs_from") or 0x100
        out = None
        content = self.gd.table("content").rows
        if sid < jf:
            c = self.content_of_ability(sid)
            if c and c in content:
                reward = content[c]
                original_name = reward["mes_id_name"]
                desc_key = reward["mes_id_description"]
                if reward["type_id"] == "7":
                    # Active commands keep their help text in command.csv, outside the content row.
                    command = self.gd.table("command").rows[int(reward["type_value"])]
                    desc_key = command["mes_id_description"]
                name_key = f"MSG_ITEM_NAME_PRKIT_ABILITY_{sid:02X}"
                self.mm.text("system_en")[name_key] = "!" + self.gd.messages("system")[original_name]
                line = ("learn", c)
            else:
                c = None
        else:
            job = sid - jf
            pid = self.idm.job(job)
            c = pid
            if pid is not None and job != 21:
                jname = re.sub(r"<[^>]*>", "", self.gd.messages("system").get(self.gd.table("job").rows[pid]["mes_id_name"], ""))
                name_key, desc_key = f"MSG_ITEM_NAME_PRKIT_JOB_{job:02d}", f"MSG_ITEM_INF_PRKIT_JOB_{job:02d}"
                msg = self.mm.text("system_en")
                msg[name_key] = f"{jname} Crystal"
                msg[desc_key] = f"Releases the {jname} job."
                line = ("job", pid)
            else:
                c = None
        if c is not None:
            price = self.mod_price(sells["prices"], sid) if sells.get("prices") is not None else 0
            items, ct = self.mm.table("item"), self.mm.table("content")
            iid = items.add({"buy": price, "sell": 0, "sales_not_possible": 1, "menu_function_group_id": 0,
                             "battle_function_group_id": 0, "drink_flag": 0, "throw_flag": 0}, copy_of=self.STAND_IN_OF)
            cid = ct.add({"mes_id_name": name_key, "mes_id_battle": "None", "mes_id_description": desc_key, "icon_id": 0,
                          "type_id": 1, "type_value": iid})
            out = (cid, script_op("SysCall", s=[f"KIT:redeem {cid} {line[0]} {line[1]}"],
                                  comment=f"SNES shop reward {sid:#x}"))
        else:
            self.skip(f"ability shop id {sid:#x}: no PR ability or job")
        cache[sid] = out
        return out

    def port_names(self):
        """Item and spell names through content.csv (the PR's message keys)."""
        content = {int(r["id"]): r for r in self.gd.table("content")}
        van_i, mod_i = self.van.items(), self.mod.items()
        work = []
        descs = 0
        msg, vmsg = self.mm.text("system_en"), self.gd.messages("system")
        for v, m in zip(van_i, mod_i):
            c = self.content_of_item(v.id)
            if c and c in content:
                name = None
                if m.kind == "weapon":
                    name, desc = self.legible_weapon(v, m)
                    dkey = content[c]["mes_id_description"]
                    if desc and dkey in vmsg and desc != vmsg[dkey]:
                        msg[dkey] = desc
                        descs += 1
                work.append((v, m, content[c]["mes_id_name"], name))
        n = self._names(work, "item")
        self.report["text"]["descriptions"] = descs
        work = []
        for v, m in zip(self.van.spells(), self.mod.spells()):
            c = self.content_of_spell(v.id)
            if c and c in content:
                work.append((v, m, content[c]["mes_id_name"], None))
        n += self._names(work, "spell")
        self.report["text"]["names"] = n

    def _names(self, work, label):
        msg = self.mm.text("system_en")
        vmsg = self.gd.messages("system")
        n = 0
        for v, m, key, *legible in work:
            vn, mn = clean(v.name), clean(m.name)
            if mn == vn or not mn or key not in vmsg:
                continue
            if not readable(unpadded(m.name)):
                self.skip(f"{label} {v.id} name: {m.name!r} has codes no table gives")
                continue
            msg[key] = with_icon(vmsg[key], (legible[0] if legible and legible[0] else None) or expand_words(mn))
            n += 1
        return n

    # --- legible weapons ---------------------------------------------------------------------
    def spell_names(self, sid):
        """(the PR's name for SNES spell sid, the mod's own names for it: long and short; none where a ROM-free port
        has vanilla's, which spell_name_marks knows)."""
        if not hasattr(self, "_shorts"):
            self._spells = {s.id: s for s in self.mod.spells()}
            magic, attacks = self.mod.texts("magic_name"), self.mod.texts("attack_name")
            self._shorts = {i: clean(magic[i] if i < F5.SPELL_NAMES else
                                     (attacks[i - F5.SPELL_NAMES] if i - F5.SPELL_NAMES < len(attacks) else ""))
                            for i in range(len(self._spells))}
            self._van_spells = {s.id: clean(s.name) for s in self.van.spells()}
        s = self._spells.get(sid)
        if s is None:
            return None, set()
        own = {clean(s.name), self._shorts.get(sid, "")} - {""}
        pr = None
        c = self.content_of_spell(sid)
        if c is not None and clean(s.name) == self._van_spells.get(sid):     # a spell the mod renamed keeps its name
            row = next((r for r in self.gd.table("content") if int(r["id"]) == c), None)
            pr = pr_plain(self.gd.messages("system").get(row["mes_id_name"], "")) if row else None
        return pr or expand_words(clean(s.name)), own

    def legible_weapon(self, v, m):
        """(name, description) in the PR's words for a weapon the mod changed; None for either keeps the usual.
        A weapon named after the spell it casts takes the PR's name for that spell ("Cure2 Knife" -> "Cura Knife");
        creature killers spell out the type; every proc weapon says what it casts and how often. One that kept its name
        keeps the PR's, and is "a weapon" in its description (a ROM-free port has no vanilla name to read)."""
        same = m.name == v.name
        if m.props == v.props and same:
            return None, None
        words = ["", "Weapon"] if same else clean(m.name).split(" ")
        if len(words) < 2:
            return None, None
        noun = NAMES["nouns"].get(words[-1], words[-1])
        prefix = " ".join(words[:-1])
        p = m.props
        at, f = p.get("atk_type"), F5.weapon_fields(p)
        pct, sid = f.get("chance"), f.get("spell")
        if pct and sid:
            marks = spell_name_marks(self.van.data)      # asked for either way, so a build with a ROM records it
            pr, own = self.spell_names(sid)
            if not pr or self.ability_of_spell(sid) is None:     # no PR spell to cast: no proc is ported
                return None, None
            named = not same and (any(abbreviates(prefix, x) for x in own | {pr}) or
                                  not own and name_mark(_short_key(prefix)) in marks[sid])
            name = f"{pr} {noun}" if named else None
            how = "on every hit" if pct >= 100 else f"on about {pct}% of its hits"
            return name, f"{a_an(noun.lower()).capitalize()} that casts {pr} {how}."
        if at in KILLERS:
            kinds = creatures(p.get("param1", 0))
            word = "Omni" if len(kinds) == len(NAMES["creatures"]) else "/".join(k[0] for k in kinds)
            known = [k[1] for k in kinds if k[2]]     # kinds the PR has a species for: the only ones it can hit harder
            if not kinds:
                return None, None
            what = ("every kind of monster" if word == "Omni" else
                    ", ".join(known[:-1]) + (" and " if len(known) > 1 else "") + known[-1] if known else None)
            # a kind the PR has no species for (toads, heavy monsters): no edge in the PR, so a plain description
            return (None if same else f"{word} Killer {noun}",
                    f"{a_an(noun.lower()).capitalize()} that is effective against {what}." if what
                    else f"{a_an(noun.lower()).capitalize()}.")
        return None, None

    # --- weapon effects (battle_extra_data) ------------------------------------------------------
    def port_weapon_effects(self):
        """A weapon the mod changed (its SNES record: F5.weapon_fields): its numbers (port_weapon_numbers), and when its attack
        is another one, the PR row loses the PR weapon's own proc, swapped act and added status, takes the attack routine of the
        mod's attack type, casts the mod's proc spell (a proc copy of the PR spell, at the record's %), gives way to the mod's
        command and is effective against the mod's creature types. Weapons the mod left alone keep the PR's effects; one with a
        row of its own (add_gear) has none yet, and gets them all."""
        ex = self.battle_extra()
        known, used = {}, {}   # PR spell -> vanilla's copy of it (vanilla weapons whose proc, or item magic, the PR lists)
        listed = {e["weapon_id"]: e["ability_id"] for e in ex["add_ability_weapon"]}
        weapons, own = self.mm.table("weapon"), self.gd.table("weapon")
        for v in self.van.items():
            mi = self.idm.item(v.id)
            if v.kind != "weapon" or not mi or mi[0] != "weapon" or mi[1] not in own.rows:
                continue
            f, use = F5.weapon_fields(v.props), int(own[mi[1]]["trigger_ability_id"])
            if mi[1] in listed and f.get("chance") and self.ability_of_spell(f.get("spell")) is not None:
                known.setdefault(self.ability_of_spell(f["spell"]), listed[mi[1]])
            if use and f["use"] != F5.NO_USE and self.ability_of_spell(f["use"] & ~F5.BREAKS) is not None:
                used.setdefault(self.ability_of_spell(f["use"] & ~F5.BREAKS), use)
        self.sync_proc_copies(known, NAMES["proc_copy"])
        self.sync_proc_copies(used, NAMES["use_copy"])
        for v, m in zip(self.van.items(), self.mod.items()):
            if m.kind != "weapon" or v.kind != "weapon":
                continue
            was, now, added = F5.weapon_fields(v.props), F5.weapon_fields(m.props), self.__dict__.get("gear_contents", {}).get(v.id)
            if added:
                was = dict.fromkeys(was)
            attack = [{k: x for k, x in f.items() if k not in ("power", "use", "stats", "raises", *F5.WEAPON_SPECIALS)} for f in (was, now)]
            if was == now:
                continue
            mi, name = self.idm.item(v.id), f"weapon {v.id} {clean(m.name)}"
            if added:
                mi = "weapon", int(self.mm.table("content")[added]["type_value"])
            if not mi or mi[0] != "weapon" or mi[1] not in weapons.rows:
                self.skip(f"{name}: effects: no PR weapon row")
                continue
            wid, cid = mi[1], added or self.idm.content(tuple(mi))
            if attack[0] != attack[1]:
                self.port_weapon_attack(name, wid, cid, was, now, known)
            self.port_weapon_numbers(name, wid, cid, was, now, used)
            if was["magic sword"] != now["magic sword"]:
                self.set_group_member("weapon_group", MAGIC_SWORDS, "weapon_id", wid, now["magic sword"])
        self.spell_copies = {copy: spell for casts in (known, used) for spell, copy in casts.items()}
        self.port_weapon_rules()

    def port_weapon_rules(self):
        """What the PR does for a weapon by its item (BY_ITEM), and how many escapes two weapons count, where the mod has it
        otherwise: combat.json's "weapon_rules", for the kit's plugin."""
        plain = []
        for v, m in zip(self.van.items(), self.mod.items()):
            if v.kind != "weapon" or m.kind != "weapon":
                continue
            was, now = F5.weapon_fields(v.props), F5.weapon_fields(m.props)
            own = BY_ITEM.get(v.id)
            if own and was[own] != now[own]:
                plain.append(self.idm.item_content(v.id))
            for k in ("blocks", "first turn", "cycles"):
                if now[k] and not was[k]:
                    self.skip(f"weapon {v.id} {clean(m.name)}: {k}: the PR has that for other items only")
        escapes = dict(F5.escapes_counted(self.mod.data) if self.escapes is None else self.escapes)
        for weapon in [w for w, n in escapes.items() if n == "?"]:
            self.skip(f"{weapon}: the mod counts escapes in a way of its own")
            del escapes[weapon]
        rules = {**({"plain": plain} if plain else {}), **({"escapes": escapes} if escapes else {})}
        if rules:
            self.combat_settings = {**(self.combat_settings or {}), "weapon_rules": rules}

    def port_weapon_attack(self, name, wid, cid, was, now, known):
        """What a weapon's blow does (port_weapon_effects), in the PR's battle data and its row."""
        weapons, at = self.mm.table("weapon"), now["type"]
        self.clear_weapon_specials(wid, cid)
        prog = NAMES["progs"].get(str(at))
        if prog and not self.set_weapon_prog(wid, prog):
            self.skip(f"{name}: no attack routine {prog} to copy")
        elif not prog and at != was["type"]:
            self.skip(f"{name}: attack type {at:#x} has no PR routine; kept the PR's")
        elif prog:
            self.set_weapon_data(wid, data_a=now.get("hit", 0), **{k: now[f] for k, f in (("data_b", "strength"), ("data_c", "cost")) if f in now})
        kinds = [k[2] for k in creatures(now.get("kind", 0))]
        species = self.species_group(kinds) if kinds else 0
        self.set_weapon(wid, effective_species=species, accuracy_rate=now.get("hit", SURE_HIT), critical_rate=now.get("crit", 0))
        if was.get("element", 0) != now.get("element", 0):
            self.set_weapon(wid, **self.weapon_element(now.get("element", 0)))
        if now.get("status"):
            self.skip(f"{name}: a status on its hits ({now['status chance']:#x}, {now['status']:#x}) isn't ported")
        if now["command"]:
            percent, command = now["command"]
            ability = COMMAND_ABILITIES.get(command, command)
            if ability not in self.gd.table("ability").rows:
                self.skip(f"{name}: command {command} has no PR ability")
            else:
                self.set_weapon_command(cid, ability, percent)
        elif now.get("chance") and now.get("spell"):
            spell = self.ability_of_spell(now["spell"])
            if spell is None:
                self.skip(f"{name}: proc spell {now['spell']:#x} has no PR ability")
            else:
                self.set_weapon_proc(wid, self.proc_copy(spell, NAMES["proc_copy"], known), now["chance"])

    def port_weapon_numbers(self, name, wid, cid, was, now, used):
        """What a weapon gives whoever holds it: its stat bonuses or the elements it makes stronger (one byte is either), and
        the spell it casts when used in battle, breaking or not. used: {PR spell: the copy of it a use casts}"""
        if (was["stats"], was["raises"]) != (now["stats"], now["raises"]):
            self.set_weapon(wid, **F5.gear_stats(now["stats"]))
            self.set_raised_elements(cid, [int(ELEMENTS[b][0]) for b in sorted(ELEMENTS) if now["raises"] >> b & 1])
        if was["use"] == now["use"]:
            return
        spell = None if now["use"] == F5.NO_USE else self.ability_of_spell(now["use"] & ~F5.BREAKS)
        if spell is None and now["use"] != F5.NO_USE:
            self.skip(f"{name}: item magic {now['use']:#x} has no PR ability")
            return
        self.set_weapon(wid, trigger_ability_id=0 if spell is None else self.proc_copy(spell, NAMES["use_copy"], used))
        self.set_weapon_breaks(cid, spell is not None and bool(now["use"] & F5.BREAKS))

    def set_weapon(self, wid, **columns):
        """Those columns of a weapon's row that aren't so already."""
        t = self.mm.table("weapon")
        for col, value in columns.items():
            if t[wid][col] != str(value):
                t.set(wid, col, value)

    def weapon_element(self, bits):
        """The columns of a weapon's SNES elements: the first of them, and the group of them all."""
        ids = [ELEMENTS[b][0] for b in sorted(ELEMENTS) if bits >> b & 1]
        group = SM.GroupTable(self.mm.table("attribute_group"))._group({(a, "0", "None") for a in ids})
        return {"attribute_id": ids[0] if ids else 0, "attribute_group_id": group}

    # --- chests -------------------------------------------------------------------------------------
    def chest_key(self, c):
        """A SNES chest's contents (a monster-in-a-box: its reward) as pr_chests keys them, or None."""
        if c.kind == "gil":
            return ("gil", c.value)
        cid = self.content_of_item(c.value) if c.kind == "item" else self.content_of_spell(c.value)
        return ("content", cid) if cid else None

    @staticmethod
    def box_pair(game, battle):
        """A monster-in-a-box's two SNES battles (EventBattleGrp: the first 3 times in 4, else the second)."""
        import ff5_events as EV
        return EV.battle_groups(game.data)[battle]

    def port_chests(self):
        """Chest contents (and a monster-in-a-box's reward and battles) onto the PR's map chests. The PR renumbers
        chests, so they're matched by layout (kit pr_chests.align: each SNES map's offset against each PR map
        folder, voted by chests with the same contents; a box lands only on a box: the PR's scripted chests).
        A box's reward is its entity's content as for any chest; its battles are its script's Encount (the mod's
        battles as port_formations ports them: the id map's party)."""
        van = {c.index: c for c in self.van.chests()}
        mod = {c.index: c for c in self.mod.chests(self.chest_codes)}
        for i, c in mod.items():
            at = self.chest_address(i)
            if at in self.others:
                mod[i] = dataclasses.replace(c, kind="other", value=at)
        ents = PC.scan(self.gd.root)
        snes = {i: {"map": c.map, "x": c.x, "y": c.y, "chest": c} for i, c in van.items()}
        st = PC.align(snes, ents, lambda s: self.chest_key(s["chest"]),
                      fits=lambda s, e: (s["chest"].battle is not None) == bool(e["script"]))
        # FF V's PR numbers chest flags in the SNES order: that repairs what layout can't tell (swapped chests with
        # the same contents, a room the PR re-laid out)
        self.chest_moves = PC.flag_order(st, snes, ents, lambda s: self.chest_key(s["chest"]) if s["chest"].battle is None else None)
        found = self.chest_entities = PC.copies(st, ents)
        scripts = {int(k): r["script_name"] for k, r in self.gd.table("script").rows.items()}
        edits, encounts, new_boxes, reward_chests, n = {}, {}, [], [], 0
        # the scripts of the monster-in-a-box chests this port gives other battles: (SNES map, asset group, path) of each
        self.boxes = []
        # The PR gives two of its chests one flag (125: Map_30241_3 and Map_30261_1), so opening one opens both. A mod's
        # chests hold their own rewards: the later SNES chest gets a flag no PR chest has.
        self.chest_flags, holder = {}, {}
        free_flag = max(e["flag"] for e in ents if e["flag"] is not None) + 1
        for i in sorted(found):
            flag = found[i][0]["flag"] if found[i] else None
            if flag is not None and holder.setdefault(flag, i) != i:
                flag, free_flag = free_flag, free_flag + 1
                for e in found[i]:
                    edits.setdefault(e["file"], {})[e["obj"]] = {"flag_id": flag}
            self.chest_flags[i] = flag
        for i, m in sorted(mod.items()):
            v = van.get(i)
            vpair = self.box_pair(self.van, v.battle) if v and v.battle is not None else None
            mpair = self.box_pair(self.mod, m.battle) if m.battle is not None else None
            if v and (v.kind, v.value, v.battle) == (m.kind, m.value, m.battle) and vpair == mpair                     and m.kind not in self.progression:
                continue
            name = f"chest {i} (map {m.map} {m.x},{m.y})"
            if i not in found:
                self.skip(f"{name}: no PR chest matched")
                continue
            pre, k, post = None, None, ()     # pre/post: PR commands the chest's script runs before/after it opens
            if m.kind == "job":
                # a mod's own reward type: the chest's script releases the job (the PR's own crystal SysCall), opens
                # the chest, which holds nothing (no line of its own), then says its own line: "The chest
                # contained <job>!"
                release, line = self.job_command(m.value), self.reward_name_key("job", m.value)
                if not release or not line:
                    self.skip(f"{name}: job {m.value} has no PR job")
                    continue
                pre, k = [release], ("content", 0)
                post = [script_op("Tag", s=["ITEM_N", line]), script_op("Msg", s=[self.CHEST_LINE])]
            elif m.kind == "ability" or (m.kind == "spell" and "spell" in self.progression):
                # an ability (or a progressive spell): the chest's script teaches it (KIT:learn; a spell KIT:get), the
                # chain's first the party lacks when the reward is progressive, opens the chest (nothing in it, no line of
                # its own), then names what it gave: "The chest contained <the kit's pick>!"
                got = self.reward_command(m.kind, m.value)
                if not got:
                    self.skip(f"{name}: {m.kind} {m.value} has no PR content")
                    continue
                pre, k = [got], ("content", 0)
                post = [script_op("Tag", s=["ITEM_N", PICKED]), script_op("Msg", s=[self.CHEST_LINE])]
            elif m.kind == "key":
                # the mod's key item: the chest holds its PR item, and its script first sets the VM bits the mod's
                # own routine does (KIT:snesev_bits), which the mod's locks read
                got = self.key_item_reward(m.value)
                if not got:
                    self.skip(f"{name}: key item {m.value} has no PR item")
                    continue
                pre = [self.bits_command(got["bits"])]
                k = ("content", got["ops"][0]["operands"]["iValues"][0])
            elif m.kind == "other":
                # not this game's: the chest opens on nothing, and its script says whose it was
                pre, k = [], ("content", 0)
                post = [script_op("Tag", s=["ITEM_N", self.other_key(m.value)]), script_op("Msg", s=[self.CHEST_LINE])]
            k = k or self.chest_key(m)
            if k is None:
                self.skip(f"{name}: {m.kind} {m.value} has no PR content")
                continue
            want = {"content_id": 1, "content_num": k[1]} if k[0] == "gil" else {"content_id": k[1], "content_num": 1}
            if k == ("content", 0):
                # nothing of its own: 0 gil. With no content at all the game fails as the chest opens, before it sets the
                # chest's flag: the chest could be opened again, and nothing that counts chests saw it
                want = {"content_id": 1, "content_num": 0, "message_key": ""}
            parties = None if mpair is None else [self.idm.party(mpair[0]), 0 if mpair[1] == mpair[0] else self.idm.party(mpair[1])]
            for e in found[i]:
                if e["key"] != k or k == ("content", 0):
                    edits.setdefault(e["file"], {}).setdefault(e["obj"], {}).update(want)
                if pre is not None and m.battle is None:
                    reward_chests.append((e, pre, post))
                elif pre is not None:
                    new_boxes.append((e, m.map, parties, pre, post))
                elif m.battle is None and e["script"]:
                    # a box the mod made a plain chest: no battle script (its after-battle script goes unused)
                    edits.setdefault(e["file"], {}).setdefault(e["obj"], {})["script_id"] = 0
                elif m.battle is not None and not e["script"]:
                    new_boxes.append((e, m.map, parties, None, ()))
                elif mpair != vpair and e["script"] in scripts:
                    path = os.path.join(os.path.dirname(e["file"]), scripts[e["script"]] + ".json")
                    encounts[path] = parties
                    self.boxes.append((m.map, *self._group_path(path)))
            n += 1
        for e in PC.dummies(self.gd.root):      # no chest on the SNES either: nobody can open it
            edits.setdefault(e["file"], {}).setdefault(e["obj"], {})["accept_action_direction"] = 0
        fresh = {}      # a room's next unused entity_id
        for e, place, parties, pre, post in new_boxes:
            sid, entity = self.new_box(e, parties, scripts, fresh, pre, post)
            group, rel = self._group_path(e["file"])
            self.boxes.append((place, group, f"{os.path.dirname(rel)}/{scripts[sid]}.json"))
            edits.setdefault(e["file"], {}).setdefault(e["obj"], {}).update(script_id=sid, entity_id=entity)
        for e, pre, post in reward_chests:
            sid, entity = self.new_reward_chest(e, pre, scripts, fresh, post)
            edits.setdefault(e["file"], {}).setdefault(e["obj"], {}).update(script_id=sid, entity_id=entity)
        for f, objs in edits.items():
            with open(f, encoding="utf-8") as fh:
                doc = json.load(fh)
            for obj, want in objs.items():     # gil <-> anything else: the "obtained" line follows
                if "content_id" in want and "message_key" not in want:
                    msg = PC.entity_props(doc, obj, PC.is_chest).get("message_key")
                    if PC.message_key(msg, want["content_id"] == 1) != msg:
                        want["message_key"] = PC.message_key(msg, want["content_id"] == 1)
            PC.set_props(doc, objs, PC.is_chest)
            self.mm.asset(*self._group_path(f), doc)
        for f, parties in encounts.items():
            with open(f, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.box_battle(doc, parties)
            self.mm.asset(*self._group_path(f), doc)
        self.report["tables"]["chests"] = {"matched": len(found), "of": len(van), "changed": n, "map files": len(edits),
                                           "box battles": len(encounts), "new boxes": len(new_boxes),
                                           "reward chests": len(reward_chests),
                                           "placed by flag order": len(self.chest_moves)}
        self.log(f"chests: {len(found)} of {len(van)} matched to PR chests; {n} changed "
                 f"({sum(len(o) for o in edits.values())} PR chests in {len(edits)} map files, {len(encounts)} box battles, "
                 f"{len(new_boxes)} new boxes; {len(self.chest_moves)} placed by flag order)")

    BOX_TEMPLATE = "sc_t_20071_1_1"      # a vanilla box: Msg, Encount (its after-battle script), Exit

    CHEST_LINE = "T0001_01_01"         # "The chest contained (ITEM_N)!"

    def new_box(self, e, parties, scripts, fresh, pre=None, post=()):
        """A box script for PR chest entity e (a chest the mod made a monster-in-a-box): copies of a vanilla box's
        script and its after-battle one (which opens the chest by its entity_id), fighting parties, listed in
        script.csv and the room's package. Returns the new script id and the chest's entity_id (a plain chest
        may have none, 0: it gets the room's next free one, fresh {room: next})."""
        tpl = os.path.join(self.gd.root, "map_20071", "Assets", "GameAssets", "Serial", "Res", "Map", "Map_20071",
                           "Map_20071_1", self.BOX_TEMPLATE)
        with open(tpl + ".json", encoding="utf-8") as fh:
            main = json.load(fh)
        with open(tpl + "_after.json", encoding="utf-8") as fh:
            after = json.load(fh)
        if pre or post:   # a reward's own commands (an ability taught, key item bits): after the battle, before it opens
            at = next(i for i, mn in enumerate(after["Mnemonics"]) if mn["mnemonic"] == "TreasureBox")
            after["Mnemonics"][at + 1:at + 1] = list(post)
            after["Mnemonics"][at:at] = pre or []
        name = f"sc_prkit_box_{os.path.basename(os.path.dirname(e['file']))[4:].lower()}_{e['obj']}"
        main["Name"], after["Name"] = name, name + "_after"
        for mn in main["Mnemonics"]:
            if mn["mnemonic"].startswith("Encount"):
                mn["operands"]["iValues"][:2] = parties
                mn["operands"]["sValues"][0] = after["Name"]
        return self.chest_scripts(e, [main, after], scripts, fresh, own_line=bool(post))

    def new_reward_chest(self, e, commands, scripts, fresh, post=()):
        """A chest that runs commands before it opens (a reward no chest content gives: an ability's KIT:learn):
        its own script, the commands, then TreasureBox (the chest opens and gives its content, with its line), then
        post (a line of the reward's own).
        Returns the script id and the chest's entity_id, as new_box."""
        tpl = os.path.join(self.gd.root, "map_20071", "Assets", "GameAssets", "Serial", "Res", "Map", "Map_20071",
                           "Map_20071_1", self.BOX_TEMPLATE)
        with open(tpl + "_after.json", encoding="utf-8") as fh:
            doc = json.load(fh)
        ops = doc["Mnemonics"]
        nop, box = ops[0], next(mn for mn in ops if mn["mnemonic"] == "TreasureBox")
        end = next(mn for mn in ops if mn["mnemonic"] == "Exit")
        doc["Mnemonics"] = [nop, *commands, box, *post, end]
        doc["Name"] = f"sc_prkit_chest_{os.path.basename(os.path.dirname(e['file']))[4:].lower()}_{e['obj']}"
        return self.chest_scripts(e, [doc], scripts, fresh, own_line=bool(post))

    def get_command(self, contents):
        """The kit's SysCall that gives a progressive reward's first content the party lacks (KIT:get a>b>c)."""
        return script_op("SysCall", s=[f"{GET} {'>'.join(map(str, contents))}"])

    def bits_command(self, bits):
        """The kit's SysCall that sets (or clears) the event VM's bits from a PR script ([[bit, 1|0], ...])."""
        return script_op("SysCall", s=[" ".join([BITS] + [f"{b:X}={v}" for b, v in bits])])

    def learn_command(self, content):
        """The kit's SysCall that teaches every owned character an ability (by its content id; a list: a progressive
        reward's chain, of which the kit teaches the first the party lacks)."""
        content = ">".join(map(str, content)) if isinstance(content, (list, tuple)) else content
        return script_op("SysCall", s=[f"{LEARN} {content}"])

    def time_up_scenes(self, pkg):
        """A room's own script that ends one of the package's timers (EV.TIME_UP) ends as the SNES event does, with a game
        over: the remaster lets the party that ran out of time on Odin go on."""
        import ff5_events as EV
        names = {o["operands"]["sValues"][0] for row in pkg["pr_ops"].values() for o in row["ops"] if o["mnemonic"] == "SetTimer"}
        for room in sorted({r["name"] for m in pkg["owned"] for r in pkg["maps"].get(str(m), {}).get("rooms", [])}):
            for name in sorted(names):
                f = os.path.join(EV.FE.room_dir(room), name + ".json")
                if not os.path.exists(f):
                    continue
                doc = json.load(open(f, encoding="utf-8"))
                if not any(EV.GAME_OVER in m["operands"]["sValues"] for m in doc["Mnemonics"]):
                    end = next(i for i, m in enumerate(doc["Mnemonics"]) if m["mnemonic"] == "Exit")
                    pr_script.hook(doc, end, "GameOver", EV.game_over_ops(script_op))
                    self.mm.asset(*self._group_path(f), doc)
                    self.log(f"events: {name} ({room}) ends with a game over")

    def chest_scripts(self, e, docs, scripts, fresh, own_line=False):
        """New room scripts for PR chest entity e (docs[0] the one the chest runs): their TreasureBox opens it by its
        entity_id (a plain chest may have none, 0: it gets the room's next free one, fresh {room: next}); written
        beside the room, listed in its package and in script.csv. own_line: the chest holds nothing of its own and the
        script says what it gave, so TreasureBox opens it without the game's line (operand 2).
        Returns docs[0]'s script id and the entity_id."""
        with open(e["file"], encoding="utf-8") as fh:
            entity = PC.entity_props(json.load(fh), e["obj"], PC.is_chest).get("entity_id", 0)
        room = os.path.dirname(e["file"])
        if not entity:
            if room not in fresh:
                fresh[room] = PC.max_entity_id(room) + 1
            entity, fresh[room] = fresh[room], fresh[room] + 1
        sub = os.path.basename(room)
        for d in docs:
            for mn in d["Mnemonics"]:
                if mn["mnemonic"] == "TreasureBox":
                    mn["operands"]["iValues"][0] = entity
                    if own_line:
                        mn["operands"]["iValues"][2] = 1
        group, rel = self._group_path(e["file"])
        folder = os.path.dirname(rel)
        for d in docs:
            self.mm.asset(group, f"{folder}/{d['Name']}.json", d)
        # the room's package lists its scripts (a port's earlier edit of it first)
        pkg_rel = f"{os.path.dirname(folder)}/package.json"
        pkg = self.mm.assets.get((group, pkg_rel))
        doc = json.loads(pkg[1]) if pkg else json.load(open(os.path.join(self.gd.root, group, *pkg_rel.split("/")), encoding="utf-8"))
        entry = next(x for x in doc["map"] if x["name"] == sub)
        pr_script.register_room_assets(entry, scripts=[d["Name"] for d in docs])
        self.mm.asset(group, pkg_rel, doc)
        t = self.mm.table("script")
        sid = None
        # every new script gets its own row, as vanilla's boxes' after-battle scripts have (502 and 503): a room
        # script the table doesn't list stalls the room's load (warps into the room never ended, 2026-12-11)
        for d in docs:
            i = t.add({"script_name": d["Name"]})
            scripts[i] = d["Name"]
            sid = i if sid is None else sid
        return sid, entity

    def reward_of(self, t, v):
        """A reward pair (type, id) as a mod's reward table holds it -> (kind, id)."""
        if t in self.chest_codes:
            return self.chest_codes[t], v
        if t < 8:
            return "gil", v * F5.POW10[t]
        return None, v

    def slot_reward(self, slot):
        """What a reward slot (mod_rewards) gives in this ROM -> (kind, id): its (type, id) pair at its address."""
        at = slot["address"] & 0x3FFFFF
        if at in self.others:
            return "other", at
        return self.reward_of(self.mod.data[at], self.mod.data[at + 1])

    def chest_address(self, index):
        """Where a SNES chest's reward pair (type, id) is in the ROM."""
        return self.mod.span("treasure_prop")[0] + 4 * index + 2

    def other_key(self, at):
        """The system-text key that names another game's reward (others)."""
        key = f"PRKIT_OTHER_{at:06X}"
        self.mm.text("system_en")[key] = self.others[at]
        return key

    def seed_report(self):
        """What the audits read of a port that ran (kit tools/audit: port_report.json beside it): the report, each reward
        slot's address, events and reward, each key item's flags."""
        import ff5_events as EV
        rw, slots = self.mod_rewards(), []
        for s in rw["slots"]:
            at = s["address"] & 0x3FFFFF
            kind, value = self.slot_reward(s)
            slots.append({"n": s["n"], "address": s["address"], "events": s.get("events", []),
                          "original": s.get("original"), "type": self.mod.data[at], "id": self.mod.data[at + 1],
                          "kind": kind, "value": value,
                          "chain": self.chain_of(kind, value) if kind in self.progression else None})
        keys = {str(k): {"name": d.get("name"), "bits": EV.ram_bits(*d["bit"]) if d.get("bit") else []}
                for k, d in rw["key_items"].items()}
        return {"report": self.report, "slots": slots, "key_items": keys}

    def key_item_content(self, k):
        """The PR content for a mod's key item k (its data's name): the PR's own key item of that name (RPGe names
        through KEY_ITEM_NAMES), else a new one (an item.csv key row, its content row, name and description)."""
        cache = self.__dict__.setdefault("_key_content", {})
        if k in cache:
            return cache[k]
        name = self.key_items.get(k, {}).get("name")
        if not name:
            return None
        sys_msg = self.gd.messages("system")
        want = KEY_ITEM_NAMES.get(_norm(name), _norm(name))
        found = None
        for r in self.gd.table("content"):
            if r["mes_id_name"].startswith("MSG_KEY_NAME") and _norm(re.sub(r"<[^>]*>", "", sys_msg.get(r["mes_id_name"], ""))) == want:
                found = int(r["id"])
                break
        if found is None:
            items, content = self.mm.table("item"), self.mm.table("content")
            keys = [i for i, r in items.rows.items() if r["type_id"] == "2"]
            sort = max(int(items.rows[i]["sort_id"]) for i in keys) + 1
            iid = items.add({"sort_id": sort}, copy_of=max(keys))
            nk, dk = f"MSG_KEY_NAME_PRKIT_{k:02d}", f"MSG_KEY_INF_PRKIT_{k:02d}"
            found = content.add({"mes_id_name": nk, "mes_id_battle": "None", "mes_id_description": dk, "icon_id": 0,
                                 "type_id": 1, "type_value": iid})
            msg = self.mm.text("system_en")
            msg[nk] = "<IC_IOBJ>" + name
            msg[dk] = name
        cache[k] = found
        return found

    TENT = 0xF0             # FF V's tent: its PR item is the field menu's script item a new usable item copies

    def item_events(self):
        """The mod's field items that run an event (ff5_mod_code.item_events: read from its hooks on the menu's item
        use), {} when it adds none."""
        import ff5_mod_code as MC
        return {e["item"]: e for e in MC.item_events(self.mod.data, self.van.data)}

    def port_item_events(self):
        """Each such item as a new PR item the field item menu uses like its tent (SnesPort.item_event_item): the
        mod's name, its description where a known patch says where the mod keeps it (data "item_text"); every later
        stage (chests, rewards, the event package's items) gives that item."""
        self.item_event_contents = {}
        evs = self.item_events()
        if not evs:
            return
        import ff5_mod_code as MC
        texts = {int(k, 16): v for p in self.patches for k, v in p.get("data", {}).get("item_text", {}).items()}
        import patch_catalog as PCat
        like = self.idm.item(self.TENT)[1]
        for it in sorted(evs):
            m, v = self.mod.items()[it], self.van.items()[it]
            # the name the mod changed: the long one (RPGe's), else the short one (the menu's 9 letters)
            name = clean(m.name if m.name != v.name or m.short_name == v.short_name else m.short_name)
            desc = None
            if it in texts:
                at = PCat.offset(texts[it])
                end = self.mod.data.find(b"\0", at, at + 256)       # the text ends at its 00
                raw = MC.decode_name(self.mod.data, self.van.data, 0xC00000 | at, size=(end if end > at else at + 96) - at)
                desc = ". ".join(w for w in re.split(r"\s{2,}", raw) if w) or None
            c = self.item_event_item(like, name, desc, f"{it:02X}")
            self.item_event_contents[it] = c
            self.log(f"item events: SNES item {it:#x} {name!r} -> PR content {c} (trigger list {evs[it]['trigger']}, "
                     f"refused on {len(evs[it]['deny_maps'])} maps)")
        self.report["item_events"] = {f"{it:#x}": self.item_event_contents[it] for it in evs}

    # own maps (SnesPort.own_map): the PR map id of a room, the PR bgm of an SNES map's song
    def host_room_id(self, room):
        import ff5_events as EV
        return EV.room_id(room)

    def snes_map_bgm(self, pkg, m):
        return pkg.get("songs", {}).get(str(pkg["maps"].get(str(m), {}).get("song")))

    def mod_rewards(self):
        """The mod's reward command, its slots and key items, read from the mod's code (tools/ff5_mod_code.py: the
        handler's table read, each slot's vanilla reward from the vanilla event the mod's took the place of, the key
        item dispatcher's routines and the name hook): {"code", "slots", "key_items"}; empty without one."""
        if not hasattr(self, "_mod_rewards"):
            import ff5_mod_code as MC
            mod, van = self.mod.data, self.van.data
            code = reward_code(mod, van)
            out = {"code": code["code"], "slots": [], "key_items": {}}
            if code["code"] is not None:
                # which events give which slot is the mod's event data (a seed may change it); the rest its code
                out["slots"] = MC.reward_slots(mod, van, MC.own_commands(mod, van, sizes=MC.vanilla_sizes()))
                # the slots' rewards are the seed's data; what each key item does is the mod's code
                pairs = [(mod[s["address"] & 0x3FFFFF], mod[(s["address"] & 0x3FFFFF) + 1]) for s in out["slots"]]
                t = code["key_type"]
                ids = set(code["key_dispatch"]) | {v for k, v in pairs if k == t}
                out["key_items"] = {k: e for k, e in code["key_table"].items() if k in ids}
            self._mod_rewards = out
        return self._mod_rewards

    def port_key_items(self):
        """A mod's key items (read from its code: mod_rewards) as PR items, before the tables are written: the event
        package's rewards (written after them) give them by content."""
        self.key_items = dict(self.mod_rewards()["key_items"])
        got = {k: self.key_item_content(k) for k in self.key_items}
        if got:
            self.report["key_items"] = {self.key_items[k]["name"]: c for k, c in got.items()}
            self.log(f"key items: {len(got)} ({sum(c >= 1000 for c in got.values() if c)} new PR items)")

    def key_item_reward(self, k):
        """A mod's key item reward -> {"ops": [GetItem], "bits": [...]}: the PR item, and the VM bits the mod's own
        routine sets (the key item's bit, and its RAM writes on event and NPC flags), or None."""
        import ff5_events as EV
        d = self.key_items.get(k)
        cid = self.key_item_content(k) if d else None
        if not cid:
            return None
        bits = [[b, 1] for b in EV.ram_bits(*d["bit"])]
        for op, addr, mask in d.get("ram", []):
            bits += [[b, int(op == "set")] for b in EV.ram_bits(addr, mask)]
        return {"ops": [script_op("GetItem", i=[cid, 1])], "bits": bits}

    FREELANCER = 21
    GIL_CONTENT = 1         # content.csv: gil, an amount of which a chest holds or a script gives

    def job_command(self, job):
        """The PR command that opens a job, or None. Every PR party has the Freelancer from the start and no command
        opens it, so a mod's reward of it does nothing but say its line."""
        if job == self.FREELANCER:
            return script_op("Nop", comment="reward: the Freelancer, which the party always has")
        sc = self.job_syscall(job)
        return script_op("SysCall", s=[sc], comment=f"reward: job {job}") if sc else None

    def reward_command(self, kind, value, count=1, progressive=True):
        """The PR script command that gives a reward, or None (not portable yet). progressive: the id is the mod's
        reward id (a chain slot when the mod's rewards are progressive); False: a vanilla command's own spell id."""
        mn = script_op
        if kind == "job":
            return self.job_command(value)
        if kind == "other":
            return mn("Nop", comment="reward: another game's")
        if kind == "gil":
            return mn("GetItem", i=[self.GIL_CONTENT, value]) if value else None       # as the PR's own scripts give it
        if kind == "ability":
            # no PR command teaches an ability: the kit's (PrKit/LearnAbility.cs), every owned character
            cs = self.reward_contents("ability", value)
            return self.learn_command(cs) if cs else None
        if kind == "spell" and progressive and "spell" in self.progression:
            cs = self.reward_contents("spell", value)
            return self.get_command(cs) if cs else None
        cid = self.content_of_item(value) if kind == "item" else self.content_of_spell(value) if kind == "spell" else None
        return mn("GetItem", i=[cid, count]) if cid else None

    # the PR's own "obtained" lines (story_mes): an item-like reward by name, gil by amount
    FOUND_LINE, FOUND_GIL_LINE = "T0003_01_01", "T0003_03_01"

    def reward_name_key(self, kind, value):
        """The system-text key of a reward's name (its content row's, a job's), or None."""
        if kind == "job":
            pid = self.idm.job(value)
            return self.gd.table("job").rows[pid]["mes_id_name"] if pid is not None else None
        if kind == "other":
            return self.other_key(value)
        if kind == "ability" or kind in self.progression:
            return PICKED       # the kit's call before the line writes what it gave there
        cid = (self.content_of_item(value) if kind == "item" else self.content_of_spell(value) if kind == "spell"
               else self.key_item_content(value) if kind == "key" else None)
        row = self.mm.table("content").rows.get(cid) if cid else None
        return row["mes_id_name"] if row else None

    def reward_line(self, kind, value):
        """A reward's "obtained" line (a mod's line command after its reward command) as the PR shows its own: Tag
        ITEM_N with the reward's name, then the PR's "Found (ITEM_N)!"; gil as "Found (NUM) gil." with the amount
        written in (a new story key per amount). None when the reward has no name the PR knows."""
        if kind == "gil":
            return [script_op("Msg", s=[self.gil_line(value)], comment=f"reward: {value} gil")]
        name = self.reward_name_key(kind, value)
        if not name:
            return None
        return [script_op("Tag", s=["ITEM_N", name], comment=f"reward: {kind} {value}"),
                script_op("Msg", s=[self.FOUND_LINE])]

    def gil_line(self, amount):
        """The story key of "Found <amount> gil." (the PR's line with the amount in; English only)."""
        key = f"PRKIT_FOUND_GIL_{amount}"
        if not hasattr(self, "_found_gil"):
            self._found_gil = self.gd_text("story_mes_en").get(self.FOUND_GIL_LINE, "Found (NUM) gil.")
        text = self._found_gil
        self.mm.text("story_mes_en")[key] = text.replace("(NUM)", str(amount))
        return key

    def port_inn_offers(self):
        """{inn command operand: the package's offer} (tools/ff5_events.py inn_offer): what the port's inns charge, the
        group that puts the price in the line's (KINGAKU) tag, and the lines a mod's own code gives an inn (new ids past
        the dialogue's). Before the tables are written, for the price groups."""
        import prdata
        import ff5_events as EV
        import ff5_line_map as LM
        import ff5_mod_code as MC
        self.inn_offers, self.inn_lines = {}, {}
        products, groups = self.mm.table("product"), self.mm.table("product_group")
        line = max(self._texts()[0]) + 1
        rom = EV.Rom(self.mod.data, self.van.data)
        own = {o["arg"]: o for o in MC.inn_offers(self.mod.data, self.van.data)}
        used = {body[p + 1] for body in (EV.event_bytes(rom, e) for e in range(1, len(rom.events)))
                for p, op, n in EV.walk(body, 0, rom.dl) if op == EV.INN and n == 2}
        for k in sorted(used):
            offer = {"price": EV.inn_price(rom, k), **EV.INN_LINES}
            if k in own:
                offer.update(price=own[k]["price"], free=own[k]["free"])
                for which in ("ask", "paid"):
                    self.inn_lines[line] = LM.text_at(self.mod.data, own[k][which])
                    offer[which] = line
                    line += 1
            group, pid = prdata.gil_group(products.rows, groups.rows, offer["price"])
            if pid is not None:
                products.touch(pid)
                groups.touch(group)
            self.inn_offers[k] = {"ops": [script_op("SetGilTag", i=[group], comment=f"SNES inn {k}")], "offer": offer}

    def port_reward_lines(self):
        """The gil lines and other games' item names a mod's reward slots can show, written before the tables are (the
        event package, which shows them, is written after)."""
        for r in self.mod_rewards()["slots"]:
            kind, value = self.slot_reward(r)
            if kind == "gil" and value:
                self.gil_line(value)
            elif kind == "other":
                self.other_key(value)

    def reward_key(self, kind, value, count=None):
        """How a vanilla PR script gives that reward: ("sys", name) or ("get", content[, count])."""
        if kind == "job":
            sc = self.job_syscall(value)
            return ("sys", sc) if sc else None
        cid = self.content_of_item(value) if kind == "item" else self.content_of_spell(value) if kind == "spell" else None
        return ("get", cid) if cid else None

    def port_rewards(self):
        """A mod's reward table (its events give rewards from (type, id) slots, read from its code: mod_rewards): each
        slot whose vanilla reward a PR script gives (a crystal's SysCall that opens a job, a GetItem) gets the seed's
        reward in that command's place. A slot vanilla has no reward for (a boss's key item) waits for the mod's
        events."""
        slots = self.mod_rewards()["slots"]
        self.slot_chests = {}      # a slot whose reward the PR keeps in a chest -> its treasure flags
        if not slots:
            return
        # every reward command in the PR's event scripts
        import glob
        cmds = {}
        files = [f for pat in ("sc_e_*.json", "sc_npc_*.json", "sc_t_*.json")
                 for f in glob.glob(os.path.join(self.gd.root, "map_*", "**", pat), recursive=True)]
        for f in files:
            with open(f, encoding="utf-8") as fh:
                ms = json.load(fh).get("Mnemonics") or []
            for i, m in enumerate(ms):
                o = m.get("operands", {})
                if m.get("mnemonic") == "SysCall" and o.get("sValues", [""])[0].startswith("ジョブ開放"):
                    cmds.setdefault(("sys", o["sValues"][0]), []).append((f, i, 1))
                elif m.get("mnemonic") == "GetItem":
                    cmds.setdefault(("get", o["iValues"][0]), []).append((f, i, o["iValues"][1]))
        want = {}
        for s in slots:
            o = s.get("original")
            if not o or "kind" not in o:
                continue
            k = self.reward_key(o["kind"], o["id"])
            cands = [c for c in cmds.get(k, []) if "count" not in o or c[2] == o["count"]]
            want[s["n"]] = (s, k, cands)
        # a reward vanilla gives in several places (Cabins, potions): the place whose script holds the slot's
        # companions (slots the same vanilla event gave)
        place = {}
        for idx, (s, k, cands) in want.items():          # the only command for it, which no other slot could take
            if len(cands) == 1 and sum(1 for x in want.values() if cands[0] in x[2]) == 1:
                place[idx] = cands[0]
        for idx, (s, k, cands) in want.items():
            if idx in place or not cands:
                continue
            mates = {place[j][0] for j, (t, _, _) in want.items() if j in place and set(t["events"]) & set(s["events"])}
            taken = set(place.values())
            near = [c for c in cands if c[0] in mates and c not in taken]
            if len(near) == 1:
                place[idx] = near[0]
        # a reward the PR keeps as a chest no SNES chest claimed (Bal Castle's moat: a map chest): its content
        claimed = {(e["file"], e["obj"]) for es in getattr(self, "chest_entities", {}).values() for e in es}
        free = {}
        for e in PC.scan(self.gd.root):
            if (e["file"], e["obj"]) not in claimed and e["key"][0] == "content":
                free.setdefault(e["key"][1], []).append(e)
        for idx, (s, k, cands) in want.items():
            if idx not in place and not cands and k and k[0] == "get" and len({e["flag"] for e in free.get(k[1], [])}) == 1:
                place[idx] = ("chest", free[k[1]])
        edits, chests, n, skipped = {}, {}, 0, []
        for s in slots:
            o = s.get("original")
            kind, value = self.slot_reward(s)
            if o and "kind" in o and (kind, value) == (o["kind"], o["id"]) and kind not in self.progression:
                continue                                   # the vanilla reward
            what = f"reward slot {s['n']} (event {s['events'][0]}): {kind} {value}"
            if s["n"] not in place:
                skipped.append(what)
                self.skip(f"{what}: {'the mod gives it in its own events' if not o else 'no PR command gives the vanilla reward'}")
                continue
            if place[s["n"]][0] == "chest":
                cid = (self.content_of_item(value) if kind == "item" else self.content_of_spell(value)
                       if kind == "spell" and kind not in self.progression else None)
                self.slot_chests[s["n"]] = sorted({e["flag"] for e in place[s["n"]][1]})
                want_c = {"content_id": 1, "content_num": value} if kind == "gil" else {"content_id": cid, "content_num": 1}
                if kind != "gil" and not cid:
                    self.skip(f"{what}: no PR content for a {kind} reward in a chest yet")
                    continue
                for e in place[s["n"]][1]:
                    chests.setdefault(e["file"], {})[e["obj"]] = dict(want_c)
                n += 1
                continue
            new = self.reward_command(kind, value, o.get("count", 1) if kind == "item" and o.get("kind") == "item" else 1)
            if new is None:
                self.skip(f"{what}: no PR command for a {kind} reward yet")
                continue
            f, i, _ = place[s["n"]]
            edits.setdefault(f, {})[i] = new
            n += 1
        for f, by in edits.items():
            with open(f, encoding="utf-8") as fh:
                doc = json.load(fh)
            for i, new in by.items():
                new["label"] = doc["Mnemonics"][i].get("label", "")
                doc["Mnemonics"][i] = new
            self.mm.asset(*self._group_path(f), doc)
        for f, objs in chests.items():
            key = self._group_path(f)
            doc = json.loads(self.mm.assets[key][1]) if key in self.mm.assets else json.load(open(f, encoding="utf-8"))
            for obj, want_c in objs.items():
                msg = PC.entity_props(doc, obj, PC.is_chest).get("message_key")
                if PC.message_key(msg, want_c["content_id"] == 1) != msg:
                    want_c["message_key"] = PC.message_key(msg, want_c["content_id"] == 1)
            PC.set_props(doc, objs, PC.is_chest)
            self.mm.asset(*key, doc)
        self.report["tables"]["rewards"] = {"slots": len(slots), "placed": len(place), "changed": n, "scripts": len(edits)}
        self.log(f"rewards: {len(place)} of {len(slots)} reward slots found in PR scripts; {n} changed in {len(edits)} scripts")

    def port_events(self):
        """The mod's events for the kit's event VM (tools/ff5_events.py): event_vm.json beside the port, with FF V's
        dialect (the mod's own commands included) as event_dialect.json; SnesEventHost loads both from the installed
        port, players need no ROM. The VM runs the triggers and NPCs of the SNES maps the mod changed. Commands the
        host has no primitive for become the PR's own: a job (C6) its SysCall, a spell (AC) and a reward slot (a
        mod's reward command, read from its code: mod_rewards) the reward's command."""
        import ff5_events as EV
        mod, van = self.mod.data, self.van.data
        parties = set(self.mm.table("monster_party").rows)
        items = {}
        for i in range(1, 256):
            try:
                c = self.content_of_item(i)
            except (KeyError, IndexError, TypeError):
                c = None
            if c:
                items[i] = c
        # the reward command's operand n reads the slot at its table + 2n (the handler's own read: mod_rewards)
        rw = self.mod_rewards()
        slots = {s["n"]: s for s in rw["slots"]}
        reward_code = rw["code"]
        self.key_items = self.key_items or dict(rw["key_items"])
        missing = Counter()
        last = {}       # the reward the last reward command gave (its line command names it)
        from ff5_mod_code import own_commands, vanilla_sizes
        commands = own_commands(mod, van, sizes=vanilla_sizes())

        audio = self.audio()

        def pr_ops(rom, op, b):
            new = None
            kind_of = rom.ext.get(op)
            if op == 0xB7:
                got = EV.party_ops(b, script_op)
                if not got:
                    missing["party"] += 1
                return got
            if op == EV.INN and b:
                return self.inn_offers.get(b[0])
            got = EV.command_ops(op, b, script_op)
            if got:
                return got
            if kind_of == "name_check":
                d = commands[op]
                at = EV.hirom(d["text"])
                return {"ops": [], "name": [(d["ram"] - EV.NAME_RAM) // d["letters"] + 1,
                                            self.name_text(bytes(mod[at:at + d["letters"]]))],
                        "bits": [[x, 1] for at, mask in d["bits"] for x in EV.ram_bits(at, mask)]}
            if kind_of == "vehicle_if" and len(b) == 4:
                got = EV.vehicle_ops(0xD2, b, script_op)
                tests = [EV.ram_bits(at, mask) for v, at, mask in commands[op]["when"] if v == b[3]]
                if not got or not tests or not tests[0]:
                    missing["vehicle"] += 1
                    return None
                return {"ops": got, "when": [[x, 1] for x in tests[0]]}
            if op == 0xD0:
                got = EV.spc_ops(b, script_op, audio["sounds"])
                if got is None:
                    missing["sound_driver"] += 1
                return got
            if kind_of == "starting_jobs":
                jobs, spells = [], []
                for offset in self.starting_job_slots() or map(EV.hirom, commands[op]["jobs"]):
                    job = self.idm.job(mod[offset])
                    if not job:
                        missing["starting_job"] += 1
                        return None
                    jobs.append(job)
                    if mod[offset + 1] != 0xFF:
                        spell = self.reward_command("spell", mod[offset + 1], progressive=False)
                        if spell is not None:
                            spells.append(spell)
                return {"ops": spells, "starting_jobs": jobs}
            if kind_of == "reward_line":
                got = self.reward_line(*last["reward"]) if last.get("reward") else None
                if last.get("reward") == NO_REWARD:
                    return {"ops": []}
                if not got:
                    missing["reward_line"] += 1
                return got
            if op == 0xA1 and b:
                # a shop: the kit's KIT:shop opens the PR product group the idmap gave that SNES shop (its stock is
                # the port's, port_shops)
                gid = self.idm.shops.get(b[0])
                new = script_op("SysCall", s=[f"KIT:shop {gid}"], comment=f"SNES shop {b[0]}") if gid else None
                if new is None:
                    missing["shop"] += 1
                elif getattr(self, "shop_redeems", {}).get(b[0]):
                    # an ability shop: what was bought becomes its ability or job once the shop closes
                    return [new] + self.shop_redeems[b[0]]
            elif op in (0xD2, 0xC2):
                got = EV.vehicle_ops(op, b, script_op)
                if not got:
                    missing["vehicle"] += 1
                return got
            elif op == 0xC6 and b:
                new = self.reward_command("job", EV.job_of_bit(b[0]))
            elif op == 0xAC and b:
                new = self.reward_command("spell", b[0], progressive=False)
            elif op == reward_code and b and b[0] in slots:
                kind, value = self.slot_reward(slots[b[0]])
                last["reward"] = (kind, value)
                if (kind, value) == NO_REWARD or kind == "other":
                    return {"ops": []}         # an empty slot, or another game's: the command gives nothing
                if kind == "key":
                    got = self.key_item_reward(value)
                    if got is None:
                        missing["key"] += 1
                    return got
                new = self.reward_command(kind, value) if kind else None
                if new is None:
                    missing[kind or "unknown"] += 1
            return [new] if new else None

        # host rooms for the SNES maps no PR room stands for: a known patch's own (data "room_hosts"), the game's
        rom = EV.Rom(mod, van)
        mine = {int(m): h for p in self.patches for m, h in p.get("data", {}).get("room_hosts", {}).items()}
        hosts = EV.room_hosts(rom, mine)
        dialog = {**{str(i): r for i, r in self.dialog_rows().items()},
                  **{str(i): {"text": t} for i, t in self.inn_lines.items()}}
        hints = self.hints(dialog)
        pkg = EV.package(mod, self.name, vanilla=van, own="changed", items=items, parties=parties,
                         battle_groups=EV.battle_groups(mod), pr_ops=pr_ops, hosts=hosts, dialog=dialog,
                         must_hear=[n for h in hints for n in h["lines"]],
                         monsters=self.idm.monsters, party_of=self.idm.party, **audio)
        if not pkg["owned"]:
            self.report["events"] = {"owned_maps": 0}
            self.log("events: the mod changes no event (nothing for the VM)")
            return
        pkg["dialect"] = "event_dialect.json"
        self.battle_places(pkg, rom, EV.Rom(van))
        self.port_bit_commands(pkg, rom)
        self.time_up_scenes(pkg)
        if getattr(self, "shop_redeems", None):
            # the shops that sell abilities and jobs: their stand-in items (the kit trades them after the shop)
            pkg["ability_shops"] = {str(k): [o["operands"]["sValues"][0] for o in v] for k, v in sorted(self.shop_redeems.items())}
        if pkg.get("added"):
            self.added_npcs(pkg["added"])
        if pkg.get("added_points"):
            self.added_points(pkg["added_points"])
        # A new PR map takes the next free id, and a save keeps the id of the map it was made on: the mod's gameplay
        # rooms first, then its hosted opening scene, then the game's own (each group's ids stay when a later one grows).
        opening_map = (pkg.get("start") or {}).get("snes_map")
        for m, h in sorted(hosts.items(), key=lambda pair: (pair[0] not in mine, pair[0] == opening_map, pair[0])):
            if h.get("own_map"):
                self.own_map(pkg, m, h)
        # items whose field use runs a trigger list (port_item_events): by PR content, the kit's KIT:item_event
        evs = self.item_events()
        if evs:
            pkg["item_events"] = {str(self.content_of_item(it)): {"entry": EV.TRIGGER_BASE + e["trigger"],
                                                                  "deny_snes_maps": e["deny_maps"], "keep": e["keep"],
                                                                  "snes_item": it}
                                  for it, e in sorted(evs.items()) if self.content_of_item(it)}
        if pkg.get("start"):
            # the mod's own New Game: its tables again with the start rows (this stage runs after the tables' write)
            self.set_start(pkg["start"])
            self.mm.write()
            self.report["start"] = pkg["start"]
            self.log(f"start: New Game on PR map {pkg['start']['map']} point {pkg['start']['point']}, then event "
                     f"{pkg['start']['event']:#x} (SNES map {pkg['start']['snes_map']})"
                     + (f", gil {pkg['start']['gil']} before it" if pkg['start'].get('gil') is not None else ""))
        os.makedirs(self.out, exist_ok=True)
        EV.write_json(os.path.join(self.out, "event_vm.json"), pkg)
        dl = EV.dialect(rom.ext)
        EV.write_json(os.path.join(self.out, "event_dialect.json"), dl)
        self.write_track(pkg, rw, dl)
        trig = sum(len(r["triggers"]) for m in pkg["maps"].values() for r in m["rooms"])
        self.report_dialog(rom, pkg)
        self.report["events"] = {"owned_maps": len(pkg["owned"]), "events": len(pkg["events"]) - 1,
                                 "entries": len(pkg["entries"]), "routed_triggers": trig, "warps": len(pkg["warps"]),
                                 "pr_ops": len(pkg["pr_ops"]), "rewards_without_command": dict(missing),
                                 **pkg["notes"]}
        self.log(f"events: {len(pkg['owned'])} SNES maps on the VM, {trig} routed triggers, {len(pkg['warps'])} warps, "
                 f"{len(pkg['pr_ops'])} commands as PR ops (rewards without one: {dict(missing)}); moved {rom.moved}")

    # the Track menu's (write_track): {reward slot: a mod's own name for that check}; the mod's events that hand out some
    # other check's reward (ff5_track.Facts); and the mod's access rules, by its own numbers:
    #  checks  {slot: {"needs": [key item ids], "world": 1-3}}: the slots its rules speak of (another slot the same events
    #          give goes by them)
    #  behind  {slot: a slot of checks it lies behind}
    #  shares  [{"slots", "items": [key item ids], "each": n, "first", "next"}]: each of the items is good for n of the
    #          slots; first and next say what is missing with none of them and with those held used up
    #  worlds  {2 or 3: {"open": the story bit set while it can be entered, "needs": [key item ids], "then": what else
    #          opens it, or "never": why it stays shut in this seed}}
    #  places  {slot: SNES map}: the place to show, where its own room's PR area says something else
    #  hints   {"opening": how each hint begins, "people": [{"lines": [dialogue lines that say it], "who", "map": SNES map}]}
    check_names, check_copies, check_rules = {}, (), {}

    def hints(self, dialog):
        """check_rules' hint people whose lines are hints in this seed, with what they say: [{"lines", "who", "map",
        "text", "keys"}]. dialog: the package's rows; keys: the PR's own messages that say it (port_dialogue put the
        line there: its room keeps the PR's scripts and people)."""
        rules = self.check_rules.get("hints")
        if not rules:
            return []
        import ff5_line_map as LM
        story, out = {**self.gd.messages("story_mes"), **self.mm.text("story_mes_en")}, []
        sure, also = self._texts()[2], LM.load_also()
        for p in rules["people"]:
            line = dialog.get(str(p["lines"][0])) or {}
            text = " ".join((line.get("text") or story.get(line.get("key")) or "").split())
            if text.startswith(rules["opening"]):
                keys = {k for n in p["lines"] for run in (sure.get(n, ()), *also.get(n, ())) for k in run}
                out.append({**p, "text": text, "keys": sorted(k for k in keys if " ".join((story.get(k) or "").split()) == text)})
        return out

    def write_track(self, pkg, rw, dl):
        """track.json beside the port, for the kit's Track pages (PrKit/Events/PortTrack.cs): the mod's key items (PR
        content, and the places whose trigger lists test the key item's bit: the locks it opens), its reward slots
        ("checks": the place by the PR area its event's room is in, what the seed put there, the mod's own name for it
        ("name", self.check_names: {slot: text}; it is shown before the check is taken, so it must be the same in every
        seed), the story bits that show it taken ("marks", ff5_track.marks), and what reaching it takes by the mod's own
        rules ("needs": key items' ids, null where no rule tells; "worlds": where it is); "copies", where the event code
        gives a reward that is another check's; "shares": checks that take a turn each from the same key items), the
        people who tell where rewards are and what this seed has them say ("hints"; none where it has no hints), and the
        world maps ("open": the story bit set while it can be entered; "needs", "then": what opens it; "never"). Names are
        system-text keys with English beside them (the kit shows the key's text in the game's language).
        The slots New Game itself gives are no checks."""
        import ff5_events as EV
        import ff5_track as TR
        sys_en = self.gd.messages("system")
        own_text = self.mm.text("system_en")
        maps, areas = self.gd.table("map").rows, self.gd.table("area").rows
        entries = pkg.get("entries", {})

        def text_of(key, default=""):
            t = (own_text.get(key) or sys_en.get(key) or default) if key else default
            return re.sub(r"<[^>]*>", "", t).strip()      # icon tags (<IC_ROD>): the game's own UI draws them

        def area_of(snes_map):
            m = pkg["maps"].get(str(snes_map)) or {}
            row = maps.get((m.get("pr") or {}).get("id"))
            a = areas.get(int(row["area_id"])) if row and str(row.get("area_id", "")).isdigit() else None
            key = a["area_name"] if a else None
            return {"key": key, "text": text_of(key, f"SNES map {snes_map}")}

        # the lock spots (cond_overrides) and the bits their cases test (either way: "clear -> the blocking event",
        # "set -> through")
        spots = []
        for o in pkg.get("cond_overrides", []):
            bits = {c[0] for conds, _ in (entries.get(str(o["entry"])) or {}).get("cases", []) for c in conds
                    if isinstance(c, list) and len(c) == 2 and isinstance(c[0], int)}
            spots.append((o["snes_map"], bits))
        key_items, worlds_of = [], {}
        for k, d in sorted(self.key_items.items()):
            cid = self.key_item_content(k)
            if not cid:
                continue
            row = self.mm.table("content").rows.get(cid)
            key = row["mes_id_name"] if row else None
            # the key item's own bit and the event flags its routine sets: the bits a lock's list tests
            mine = set(EV.ram_bits(*d["bit"]))
            for op, addr, mask in d.get("ram", []):
                if op == "set":
                    mine |= set(EV.ram_bits(addr, mask))
            locks, seen = [], set()
            for snes_map, bits in spots:
                if mine & bits and snes_map not in seen:
                    seen.add(snes_map)
                    locks.append(area_of(snes_map))
            item = {"id": k, "key": key, "text": text_of(key, d["name"]), "content": cid,
                    "bits": sorted(EV.ram_bits(*d["bit"])), "locks": locks}
            key_items.append(item)
            for w in d.get("world_writes", []):
                worlds_of.setdefault(w.get("world"), []).append(item["text"])
        # checks: each reward slot and what the seed put there
        checks = []
        key_bits = {b for d in self.key_items.values() for at, mask in
                    [d["bit"], *((r[1], r[2]) for r in d.get("ram", []))] for b in EV.ram_bits(at, mask)}
        facts = TR.Facts(pkg, dl, self.check_copies)
        marks = TR.marks(pkg, dl, facts, key_bits)
        sites, worlds_at, rules = facts.sites(), facts.worlds(), self.check_rules
        at_start = facts.calls(pkg["start"]["event"]) if pkg.get("start") else set()
        slots = [(sl, [e for e in sl.get("events", []) if e not in self.check_copies]) for sl in rw["slots"]]
        slots = [(sl, events) for sl, events in slots if not events or not set(events) <= at_start]
        of_event = {}
        for sl, events in slots:
            for e in events if sl["n"] in rules.get("checks", {}) else ():
                of_event.setdefault(e, set()).add(sl["n"])
        for sl, events in slots:
            kind, value = self.slot_reward(sl)
            name_key, text = None, kind or "?"
            if kind == "ability" or kind == "spell" and kind in self.progression:
                cs = self.reward_contents(kind, value)
                row = self.mm.table("content").rows.get(cs[0]) if cs else None
                first = text_of(row["mes_id_name"], kind) if row else kind
                text = first + (f" (+{len(cs) - 1} more)" if len(cs) > 1 else "")
            elif kind == "job":
                pid = self.idm.job(value)
                name_key = self.reward_name_key(kind, value)
                if not name_key and pid is not None:
                    name_key = self.gd.table("job").rows[pid]["mes_id_name"]
            elif kind in ("key", "item", "spell"):
                if kind == "key":
                    text = self.key_items.get(value, {}).get("name", text)
                name_key = self.reward_name_key(kind, value)
            elif kind == "gil":
                text = f"{value} gil"
            elif kind == "other":
                name_key, text = self.other_key(value), self.others[value]
            if name_key == PICKED:
                name_key = None
            text = text_of(name_key, text)
            here = [m for e in events for m in sites.get(e, [])]
            rooms = [rules["places"][sl["n"]]] if sl["n"] in rules.get("places", {}) else here
            place = area_of(rooms[0]) if rooms else {"key": None, "text": ""}
            rule = TR.rule_of(sl["n"], events, rules, of_event)
            shared = any(sl["n"] in x["slots"] for x in rules.get("shares", []))
            where = {rule["world"]} if rule else set().union(*(worlds_at.get(m, ()) for m in here))
            checks.append({"slot": sl["n"], "place": place["key"], "place_text": place["text"],
                           "needs": rule["needs"] if rule else [] if shared else None, "worlds": sorted(where),
                           "name": self.check_names.get(sl["n"]), "reward": name_key, "reward_text": text, "kind": kind,
                           "marks": marks.get(sl["n"], []), "events": events,
                           "address": sl["address"], "flags": self.slot_chests.get(sl["n"], [])})
        # chests: each SNES chest a PR one stands for, and the PR treasure flags that say it was opened
        chests, listed = [], set()
        for c in self.mod.chests(self.chest_codes):       # (a chest two SNES maps list: once)
            flag = self.chest_flags.get(c.index)
            if flag is not None and c.index not in listed:
                listed.add(c.index)
                place = area_of(c.map)
                chests.append({"chest": c.index, "address": 0xC00000 | self.chest_address(c.index), "flags": [flag],
                               "snes_map": c.map, "place": place["key"], "place_text": place["text"]})
        # the world maps (SNES 0-2: worlds 1-3) as PR map ids, and the key items that bring a world's vehicles
        worlds = []
        for w in range(3):
            pid = ((pkg["maps"].get(str(w)) or {}).get("pr") or {}).get("id")
            worlds.append({"name": f"World {w + 1}", "pr_map": pid, "key_items": worlds_of.get(w + 1, []),
                           **rules.get("worlds", {}).get(w + 1, {})})
        hints = []
        for h in self.hints(pkg["dialog"]):
            place = area_of(h["map"])
            hints.append({"lines": h["lines"], "keys": h["keys"], "who": h["who"], "place": place["key"],
                          "place_text": place["text"], "text": h["text"]})
        track = {"about": "the Track pages' data (tools/port_ff5.py write_track; PrKit/Events/PortTrack.cs)",
                 "key_items": key_items, "checks": checks, "chests": chests, "copies": facts.copies, "shares": rules.get("shares", []),
                 "worlds": worlds, "hints": hints}
        EV.write_json(os.path.join(self.out, "track.json"), track)
        placed = sum(1 for c in checks if c["place"])
        told = sum(1 for c in checks if c["marks"])
        locks = sum(len(k["locks"]) for k in key_items)
        self.report["track"] = {"key_items": len(key_items), "locks": locks, "checks": len(checks), "placed": placed,
                                "chests": len(chests), "marked": told, "named": sum(1 for c in checks if c["name"]),
                                "ruled": sum(1 for c in checks if c["needs"] is not None), "hints": len(hints)}
        self.log(f"track: {len(key_items)} key items ({locks} locks), {len(checks)} checks ({placed} placed, "
                 f"{told} with a story bit of their own, {self.report['track']['ruled']} with a rule), {len(hints)} hints")

    # the open field's background: the SNES's first (also every town's, where no map names another), and the PR's (its
    # foot_information's for grass). The game's one story fight before it is also fought in a forest, and has that one
    FIELD_LOOK = (0, "1")

    def battle_places(self, pkg, rom, vrom):
        """An event battle is fought before its place's background (the one its command names, or the map's), whoever a mod
        sends there; a PR party brings its own. So it gets the background of the party the PR has for the same battle at
        the same place, else the one most of its battles there have. A party also met elsewhere (at random, or before
        another background) keeps its row, and the battle gets a copy. Only the party a battle starts with counts: the
        game loads no other background when a later one takes over. A battle fought in two places has one row: vanilla's
        place, else the one more battles share. A monster in a box is fought before its map's (box_places)."""
        import ff5_events as EV
        column = "battle_background_asset_id"
        t, base = self.mm.table("monster_party"), self.gd.table("monster_party").rows
        groups, fights, vfights = EV.battle_groups(vrom.data), EV.event_battles(rom), EV.event_battles(vrom)
        shown = lambda k: (base.get(self.idm.party(groups[k][0])) or {}).get(column)  # noqa: E731
        there = defaultdict(Counter)                  # a SNES background -> the PR's in vanilla's fights before it
        for k, looks in sorted(vfights.items()):
            for look in looks if shown(k) else ():
                there[look][shown(k)] += 1
        there[self.FIELD_LOOK[0]] = Counter({self.FIELD_LOOK[1]: 1})
        for look, own in self.own_box_looks(vrom, base, column).items():
            if look not in there:                     # no event is fought there: the PR's own boxes in such places
                there[look] = own
        random = {int(v) for r in self.mm.table("monster_set").rows.values() for c, v in r.items() if re.fullmatch(r"monster_set\d+", c)}
        rows, moved = {}, {}

        def before(party, want):
            """The party's row before the background want: itself, or a copy when it is also met before another."""
            if (party, want) not in rows:
                if t[party][column] == want:
                    rows[party, want] = party
                elif party in random or any(p == party for p, _want in rows):
                    rows[party, want] = t.add({column: want}, copy_of=party)
                else:
                    t.set(party, column, want)
                    rows[party, want] = party
            return rows[party, want]

        for k, looks in sorted(fights.items()):
            look = min(looks, key=lambda x: (x not in vfights.get(k, ()), -sum(there.get(x, Counter()).values()), x))
            if str(k) not in pkg["packs"]:
                continue
            if look not in there:
                for side in (pkg["packs"][str(k)], pkg["packs"][str(k)].get("rare") or {}):
                    if side.get("party") in t.rows:      # it keeps its row's, and so does the row
                        rows[side["party"], t[side["party"]][column]] = side["party"]
                continue
            want = shown(k) if look in vfights.get(k, ()) and shown(k) else there[look].most_common(1)[0][0]
            pack = pkg["packs"][str(k)]
            for side in (pack, pack.get("rare")):
                party = (side or {}).get("party")
                if party not in t.rows:
                    continue
                side["party"] = before(party, want)
                if t[side["party"]][column] != (base.get(party) or {}).get(column):
                    moved[str(k)] = side["party"]
        boxes = self.box_places(rom, there, t, before)
        if moved or boxes:
            self.mm.write()              # (this stage runs after the tables' write)
            if moved:
                self.report["battle_places"] = moved
            if boxes:
                self.report["box_places"] = boxes
            self.log(f"battle places: {len(moved)} event battles and {len(boxes)} boxes before their place's background, "
                     f"{sum(a != b for (a, _want), b in rows.items())} in a row of their own")

    @staticmethod
    def map_look(rom, m):
        """The battle background of a SNES map (its properties' byte 24)."""
        import ff5_events as EV
        return rom.data[EV.hirom(EV.MAP_PROPS) + EV.MAP_PROPS_SIZE * m + 24]

    def own_box_looks(self, vrom, base, column):
        """{a SNES background: the PR's (Counter)} of the PR's own monster-in-a-box chests: their scripts name parties of
        their own, not the row of the battle's number."""
        out = defaultdict(Counter)
        scripts = {int(k): r["script_name"] for k, r in self.gd.table("script").rows.items()}
        found = getattr(self, "chest_entities", None) or {}
        for c in self.van.chests():
            for e in found.get(c.index, ()) if c.battle is not None else ():
                path = os.path.join(os.path.dirname(e["file"]), f"{scripts.get(e['script'])}.json")
                if os.path.exists(path):
                    with open(path, encoding="utf-8") as fh:
                        for party in self.box_battle(json.load(fh))[:1]:
                            out[self.map_look(vrom, c.map)][base[party][column]] += 1
        return out

    def box_places(self, rom, there, t, before):
        """The boxes port_chests gave other battles, each before its map's background: {script: its parties}. The row of
        a battle's number has no place of its own (the PR's boxes don't use it: often a grass field)."""
        out = {}
        for place, group, path in getattr(self, "boxes", ()):
            look = self.map_look(rom, place)
            if look not in there:
                self.log(f"box places: {path}: no fight of the PR's before the SNES background {look}")
                continue
            want = there[look].most_common(1)[0][0]
            doc = json.loads(self.mm.assets[group, path][1])
            parties = self.box_battle(doc)
            now = [before(p, want) if p in t.rows else p for p in parties]
            if any(p in t.rows for p in parties):
                out[os.path.basename(path)[:-5]] = now
            if now != parties:
                self.box_battle(doc, now)
                self.mm.asset(group, path, doc)
        return out

    @staticmethod
    def box_battle(doc, parties=None):
        """The parties [usual, rarer or 0] a box's script fights; parties: put these there instead."""
        for mn in doc["Mnemonics"]:
            if mn["mnemonic"].startswith("Encount"):
                if parties is not None:
                    mn["operands"]["iValues"][:2] = parties
                return mn["operands"]["iValues"][:2]
        return []

    BIT_CASE_BASE = 0x300000     # the package's bit-case entries (bit_cases)

    def port_bit_commands(self, pkg, rom):
        """A mod's own commands whose effect is "by these conditions, set or clear these bits" (a known patch's data
        bit_commands: {code: [{if, set}]}, first holding case wins): each such command in the package gets a bit-case
        entry the kit's VM runs in its place (event_vm.json bit_cases: command address -> entry)."""
        rules = {int(c, 16): r for p in self.patches for c, r in p.get("data", {}).get("bit_commands", {}).items()}
        if not rules:
            return
        import ff5_events as EV
        dl = EV.dialect(rom.ext)
        code = __import__("base64").b64decode(pkg["code"])
        ids, out, n = {}, {}, Counter()
        for pos, op, _size in EV.FE.each_command(code, pkg["events"], dl):
            if op not in rules:
                continue
            if op not in ids:
                eid = self.BIT_CASE_BASE + len(ids)
                ids[op] = eid
                pkg["entries"][str(eid)] = {"cases": [[r["if"], 0] for r in rules[op]], "sets": [r["set"] for r in rules[op]]}
            out[str(pos)] = ids[op]
            n[f"{op:02X}"] += 1
        pkg["bit_cases"] = out
        self.report.setdefault("events_extra", {})["bit_commands"] = dict(n)
        self.log(f"bit commands: {dict(n)} as bit-case entries")

    # --- dialogue (tools/ff5_line_map.py: the SNES line -> PR story key map, on the shared tools/snes_line_map.py) ---

    # dialogue line ids the mod deleted although its image reads them as vanilla's (a ROM-free base zeroes vanilla's
    # text: snes_basedata.blanked): they show blank, not the PR's line
    cleared_lines = ()
    # {line id: text}: a mod's lines in our own words, for one that changes what a vanilla line means but keeps most of
    # the base translation's wording (which isn't shipped); or {line id: another line's id}: it says that vanilla line.
    # Not for a line the mod points at another line's text: it is found by itself (snes_line_map.pointed), and says what
    # a seed writes there.
    line_texts = {}

    def _texts(self):
        if not hasattr(self, "_dlg"):
            import ff5_line_map as LM
            import snes_line_map as SL
            vanilla = LM.texts(self.van.data)
            for line in self.cleared_lines:
                vanilla.pop(line, None)
            mod, self._moved = SL.follow(LM.mod_texts(self.mod.data, vanilla), vanilla,
                                         SL.pointed(LM.starts(self.mod.data), LM.starts(self.van.data)),
                                         {int(i): t for i, t in self.line_texts.items()})
            self._dlg = (mod, vanilla, LM.load(),
                         LM.load(min_score=SL.MIN_EVENT_PAIR, max_keys=SL.PLACE_MAX_KEYS))
        return self._dlg

    def dialog_rows(self):
        """The event VM's dialogue rows: a line the mod left as it was shows the PR's own keys for it (sure pairs,
        then weaker ones: the base's English isn't shipped), or our own words where the PR has none; a line the mod
        wrote or changed, its own text."""
        import ff5_line_map as LM
        import snes_line_map as SL
        mt, vt, sure, weak = self._texts()
        return SL.rows(mt, vt, {**weak, **sure}, own=LM.load_own(), moved=self._moved)

    def audio(self):
        """{"songs", "sounds", "ambience"}: the SNES ids the event VM plays as the PR's (tools/ff5_song_map.py)."""
        import ff5_song_map as SM
        from kit_data import kit_data
        songs, sounds = SM.load(kit_data(SM.PATH, "the SNES songs and sounds the event VM plays as the PR's"))
        return {"songs": songs, "sounds": sounds, "ambience": SM.AMBIENCE}

    def report_dialog(self, rom, pkg):
        """How the lines the VM-owned maps show are told: the PR's keys, the mod's text, or no text yet."""
        import ff5_line_map as LM
        src = LM.Source(self.mod.data)
        ids = set()
        for m in pkg["owned"]:
            for seq in src.event_sequences(m):
                ids.update(seq)
            ids.update(src.npc_lines(m))
        rows = pkg["dialog"]
        ids &= set(self._texts()[0])          # a person's list may hold more than its lines
        c = Counter("text" if "text" in rows.get(str(i), {}) else "pr_key" if "key" in rows.get(str(i), {})
                    else "none" for i in ids)
        self.report.setdefault("text", {})["vm_lines"] = dict(c)
        # songs and sounds the owned maps' events play: with a PR id, or not
        import ff5_song_map as SM
        used = {"songs": set(), "sounds": set()}
        for m in pkg["owned"]:
            for e in src.me.get(m, ()):
                for k, v in SM.event_audio(src.rom, e).items():
                    used[k].update(v)
        audio = {k: {"used": len(v), "mapped": sum(str(x) in pkg[k] for x in v)} for k, v in used.items()}
        self.report["events_audio"] = audio
        self.log(f"audio: the owned maps' events play {audio['songs']['used']} songs ({audio['songs']['mapped']} with "
                 f"a PR bgm) and {audio['sounds']['used']} sounds ({audio['sounds']['mapped']} with a PR SE)")
        self.log(f"dialogue: the owned maps show {len(ids)} lines: {c['pr_key']} on the PR's keys, {c['text']} the "
                 f"mod's own text, {c['none']} with no text yet")

    def port_dialogue(self):
        """The mod's changed lines on the PR's own story keys, where the scene still plays through the PR's scripts
        (its SNES map isn't one the event VM owns); the VM-owned maps' lines go in the package (dialog_rows)."""
        import ff5_events as EV
        import ff5_line_map as LM
        import snes_line_map as SL
        mt, vt, sure, _weak = self._texts()
        mrom = EV.Rom(self.mod.data, self.van.data)
        owned = EV.owned_maps(mrom, EV.Rom(self.van.data))
        src = LM.Source(self.mod.data)
        owned_ids = set()
        for m in owned:
            for seq in src.event_sequences(m):
                owned_ids.update(seq)
            owned_ids.update(src.npc_lines(m))
        if self._moved:     # a vanilla scene's line that now says another line: the PR's own words for that one
            story, own = self.gd_text("story_mes_en"), LM.load_own()
            mt = {**mt, **{i: SL.told(j, sure, story, own) or vt.get(i) for i, j in self._moved.items()}}
        placed = SL.place(mt, vt, sure, owned_ids, also=LM.load_also())
        if placed:
            self.mm.text("story_mes_en").update(placed)
        changed = [i for i in mt if mt[i] != vt.get(i)]
        self.report.setdefault("text", {})["dialogue"] = {
            "changed_lines": len(changed), "placed_on_pr_keys": len(placed),
            "changed_in_owned_maps": sum(i in owned_ids for i in changed),
            "changed_unplaced": sorted(i for i in changed if i not in owned_ids and i not in sure)}
        self.log(f"dialogue: the mod changed {len(changed)} lines; {len(placed)} PR story keys carry them (scenes "
                 f"outside the {len(owned)} VM-owned maps)")

    def port_ai(self):
        """The mod's monster scripts for the kit's SNES AI host (ff5_ai): a shim script and snes_ai.json (write_ai). No
        monster's row names the shim, so under the PR's rules nothing of it plays."""
        import ff5_ai as FA
        self.ai_package, kept, lost = FA.port(
            self.mod, self.van, self.idm, self.mm, elements={a: 1 << b for b, (a, _w) in ELEMENTS.items()},
            people={k: PEOPLE[r["mes_id_name"]] for k, r in self.gd.table("character_status").rows.items() if r["mes_id_name"] in PEOPLE},
            items={i: s for s, (kind, i) in self.idm.items.items() if kind == "item"}, log=self.log)
        self.report["ai"] = {"monsters": len(self.ai_package["dialect"]["scripts"]), "keep the PR's script": kept,
                             "scripts the mod wrote over (the plain game's run)": self.ai_package.pop("mended"),
                             "attacks with no PR ability": lost}

    def port_battle(self):
        """The mod's battle records for the kit's SNES rules (ff5_battle): snes_battle.json (write_battle)."""
        import ff5_battle as FB
        self.battle_package = FB.package(self.mod, self.van, self.idm, self.gd, self._extra_van, made=self.spell_copies,
                                         contents={i: self.content_of_item(i) for i in range(2, 256)},
                                         special=[a for pair in self.ai_package["dialect"]["special"].values() for a in pair])
        self.report["battle"] = {k: len(v) for k, v in self.battle_package.items() if isinstance(v, (dict, list))}

    def write_battle(self):
        import ff5_battle as FB
        FB.write(self.out, self.battle_package)

    def _group_path(self, f):
        rel = os.path.relpath(f, self.gd.root).replace("\\", "/")
        group, path = rel.split("/", 1)
        return group, path

    STAGES = ("port_levels", "port_items", "port_item_events", "port_spells", "port_monsters", "port_formations", "port_key_items", "port_shops",
              "port_chests", "port_rewards", "port_reward_lines", "port_inn_offers", "port_weapon_effects", "port_names", "port_character_names", "port_dialogue",
              "write_battle_extra", "port_ai", "port_battle")
    WRITE_STAGES = ("port_events", "write_ai", "write_battle")
    vanilla_rom_path = staticmethod(F5.vanilla_rom_path)
    NO_FONT_HELP = "(FF IV's option; FF V reads names from its tables)"
    COMBAT_HELP = "default pr: the PR's own; snes: the mod's monster scripts run"

    @classmethod
    def cli_args(cls, ap):
        ap.add_argument("--atb", choices=("snes", "pr"), default=None,
                        help="the port's default ATB (combat.json; default snes: FF V's SNES ATB on the PR's battles)")

    @classmethod
    def cli_kwargs(cls, a):
        return {"atb": a.atb}


ARMOR_NONE = F5.ARMOR.start
NO_REWARD = ("gil", 0)      # an empty reward slot (type 0, id 0)


LEVEL_EXP = (0x115000, 99)              # D1/5000: the total EXP of levels 1-99, 3 bytes each
CHARACTER_EXP = ("1", "1")              # exp_table.csv's (type, group) of the characters' levels: the same 99 figures


def level_exp(rom):
    at, n = LEVEL_EXP
    raw = rom[at: at + 3 * n]
    return [int.from_bytes(raw[3 * i: 3 * i + 3], "little") for i in range(n)]


CHARACTER_NAMES = (0x00BEC9, 4, 8)      # C0/BEC9: four names of eight letters, $FF past the end
CHARACTER_KEYS = ("MSG_CHAR_NAME_02", "MSG_CHAR_NAME_03", "MSG_CHAR_NAME_04", "MSG_CHAR_NAME_05")
PEOPLE = {"MSG_CHAR_NAME_06": 0, **{k: n for n, k in enumerate(CHARACTER_KEYS, 1)}}     # the SNES's numbers: Bartz first


def character_names(rom):
    at, n, size = CHARACTER_NAMES
    return [bytes(rom[at + size * i: at + size * (i + 1)]) for i in range(n)]


def name_mark(raw):
    return hashlib.sha256(raw.encode("utf-8") if isinstance(raw, str) else raw).hexdigest()[:16]


@fact
def character_name_marks(van):
    """A digest of each of the vanilla names (a fact: a ROM-free port carries no vanilla text)."""
    return [name_mark(raw) for raw in character_names(van)]


@fact
def spell_name_marks(van):
    """Per spell, digests of its vanilla names (long and short) as a weapon named after it writes them (a fact: a
    ROM-free port carries no vanilla text)."""
    game = F5.Game(van)
    magic, attacks = game.texts("magic_name"), game.texts("attack_name")
    out = []
    for s in game.spells():
        i = s.id - F5.SPELL_NAMES
        short = magic[s.id] if i < 0 else attacks[i] if i < len(attacks) else ""
        out.append(sorted({name_mark(_short_key(clean(x))) for x in (s.name, short) if _short_key(clean(x))}))
    return out


@fact
def known_patches(mod, van):
    """[{id, data}] of the catalogue's FF V patches present in the mod (patch_catalog.scan; a code scan: a fact).
    The kit's catalogue and every one a mod registered (patch_catalog.add_catalog): a missing file stops the port
    (CatalogMissing), since a port without a mod's patches drops what they give it."""
    import patch_catalog as PCat
    cat = PCat.read_catalog()
    sub = {"patches": [p for p in cat["patches"] if p.get("base") == "ff5"]}
    if not sub["patches"]:
        print(f"port_ff5: no FF V entries in the patch catalogues ({', '.join(cat['files'])}): a mod's own patches "
              "are only found once its catalogue is registered (patch_catalog.add_catalog)", file=sys.stderr)
        return []
    found, _ = PCat.scan(mod, van, sub, base_name="ff5")
    by_id = {p["id"]: p for p in sub["patches"]}
    return [{"id": r["id"], "data": by_id[r["id"]].get("pr", {}).get("data", {})} for r in found if r["state"] == "present"]


@fact
def reward_code(mod, van):
    """The mod's reward command and its key items as its code gives them (tools/ff5_mod_code.py; a code scan: a fact):
    {"code", "key_type", "key_dispatch": [ids the dispatcher names], "key_table": {id: entry} for every id a slot
    could give}."""
    import ff5_mod_code as MC
    cmds = MC.own_commands(mod, van, sizes=MC.vanilla_sizes())
    code, _ = MC.reward_command(cmds)
    out = {"code": code, "key_type": None, "key_dispatch": [], "key_table": {}}
    if code is None:
        return out
    t = MC.key_item_type(mod, van, cmds)
    if t is not None:
        out["key_type"] = t
        out["key_dispatch"] = sorted(MC.key_items(mod, van, cmds))
        out["key_table"] = MC.key_items(mod, van, cmds, [(t, k) for k in range(256)])
    return out


def main(argv=None):
    return Port.main(argv, __doc__)


if __name__ == "__main__":
    sys.exit(main())
