"""Blind porter for FINAL FANTASY IV SNES mods: a mod's ROM -> a Magicite mod for FINAL FANTASY IV PR
(the FF IV side of tools/port.py; the shared parts are snes_rip, snes_font, snes_pr_map, prkit).

    .venv/Scripts/python tools/port_ff4.py MOD.sfc --name MyMod [--out DIR]
    .venv/Scripts/python tools/kit.py port --game ff4 MOD.sfc --name MyMod

Reads the mod and the vanilla ROM (US "Final Fantasy II" Rev 1, rom/vanilla) through the
disassembly's asset list, diffs every record, and writes the records the mod changed onto the PR
rows they belong to (data/ff4_idmap.json): items, weapons and armor (stats, prices, element,
equip rights, spell cast), spells (MP, power, hit), monsters (stats, EXP, gil, drops, steals),
formations, shops, characters (start level, stats, equipment), spell learning, level-up tables,
names, descriptions, and the dialogue (under the mod's own keys, for the event translator).

A field's SNES value becomes the PR column's through the conversion vanilla shows
(snes_pr_map.fit: identity, a ratio such as PR's EXP x0.69, or a table of values); a field the
mod left alone keeps the PR's own value. What it can't place is listed in the report.

Output: pr/mods/<Name>/ (a Magicite folder: master/, message/, keys) and
build/port_checks/<Name>_ff4_port.json (report + dialogue index). Nothing of the ROM is copied
except the mod's own data and text.
"""
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff4_battle as FB  # noqa: E402
import ff4_idmap as M4  # noqa: E402
import ff4_text as FT  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_pr_map as SM  # noqa: E402
from prkit import data  # noqa: E402
from snes_port import PR_ROOT, SnesPort, clean, pr_plain, readable, with_icon  # noqa: E402,F401



class Port(SnesPort):
    """font: {code: text} of the letters the mod drew into its menu font, when they are known; else (read_font) names that
    use redrawn tiles are read from the pixels.
    attack_looks: what the mod's attacks without a twin in vanilla look like (ff4_attack_looks).
    weapon_likes: {the mod's weapon: the vanilla weapon it is held and swung like}, where the likest shape is the wrong one.
    party_art: {PR job: where the mod keeps the pictures of a fighter the remaster never lets into the party} (ff4_party_art).
    phrases: {SNES text: words} for the dialogue, words: known words for its cut ones (ff4_text); places: {SNES map title: words},
    rooms: the titles that are kinds of rooms (ff4_places); messages: {battle message number: words} of the mod's own ones;
    classes: {PR job without a name: its name}; credits: (the mod's title, then who made it), shown before the remaster's own;
     battle: the battle rules in the mod's code (ff4_battle); party: what its code does with members who leave (ff4_party);
     again: its New Game+ (ff4_again)."""

    GROWN_JOB = 4                   # the remaster's job of Rydia as an adult

    def __init__(self, mod_data, name, vanilla_data=None, gd=None, idmap=None, out=None, read_font=True, combat=None, font=None,
                 attack_looks=None, weapon_likes=None, party_art=None, phrases=None, words=(), places=None, rooms=(),
                 messages=None, classes=None, credits=(), battle=None, people=None, save_mark=None, party=None, again=None):
        super().__init__(name, "ff4", gd, idmap or M4.load(), out, combat)
        self.battle = battle             # the mod's own battle rules (ff4_battle.py)
        self.save_mark = save_mark       # the words beside a file of the save list and the switches that ask for them (Events/SaveMarks.cs)
        self.party = party               # what its code does with who joins and leaves (ff4_party.Members)
        self.again = again               # its New Game+ (ff4_again)
        self.people = people or {}       # what the mod's code does with its people (ff4_people.People's rule, own, looks)
        self.van = F4.Game(vanilla_data if vanilla_data is not None else open(F4.vanilla_rom_path(), "rb").read())
        self.mod = F4.Game(mod_data, font=font)
        self.added_items = {}            # SNES item -> the SNES item its new PR row was copied from
        self.added_parties = set()
        self.attack_looks = attack_looks or {}
        self.weapon_likes = weapon_likes or {}
        self.party_art = party_art or {}
        self.phrases, self.known_words = phrases or {}, set(words)
        self.place_names, self.room_kinds = places or {}, tuple(rooms)
        self.messages, self.classes, self.credits = messages or {}, classes or {}, tuple(credits)
        self.added_spells = {}           # SNES attack slot without a PR row of its own -> the row the port made for it
        self.added_monsters = {}         # SNES monster slot without a PR row -> the row the port made for it
        self._layout_report()
        if read_font and not font:
            self._font_names()

    # --- helpers --------------------------------------------------------------------------------
    def _layout_report(self):
        """Where the mod's code keeps its tables, in the log and the report: what moved, what to look at, and the tables
        whose place the code doesn't prove (their stages stop with a LayoutError)."""
        lay = self.mod.layout
        ids = {k: f"{r.start}-{r.stop - 1}" for k, r in [*lay.parts.items(), ("consumables", lay.consumables), ("bows", lay.bows),
                                                         ("arrows", lay.arrows)] if len(r)}
        self.report["layout"] = {"moved": {k: f"{a:06X} -> {b:06X}" for k, (a, b) in lay.moved.items()},
                                 "notes": lay.notes, "blocked": lay.blocked, "items": ids}
        for k, v in self.report["layout"]["moved"].items():
            self.log(f"layout: {k} moved {v}")
        for x in lay.notes:
            self.log(f"layout: {x}")
        for k, why in lay.blocked.items():
            self.log(f"layout: {k} NOT READ: {why}")
        doubts = self.report["layout"]["doubts"] = self.mod.doubts()
        for x in doubts[:20]:
            self.log(f"layout: DOUBTFUL: {x}")
        if len(doubts) > 20:
            self.log(f"layout: DOUBTFUL: {len(doubts) - 20} more (in the report)")
        self.same_items = (lay.parts, lay.consumables) == (self.van.layout.parts, self.van.layout.consumables)

    def _font_names(self):
        """Names drawn with the mod's own font tiles (letters packed into one tile) are read from
        the pixels, with the PRs' own English names as the spelling model."""
        words = []
        for g in ("ff4", "ff6", "ff5"):
            try:
                gd = data.GameData(g)
                if gd.extracted:
                    import snes_font as F
                    words += [w for v in gd.messages("system").values() for w in F._words(data.strip_tags(v))]
            except (KeyError, FileNotFoundError):
                pass
        reader = F4.font_reader(self.mod, self.van, words)
        if reader:
            self.mod.names_reader = reader
            self.log(f"font: {len(reader.changed)} font tiles the mod redrew; names using them are read from the pixels")

    def stage(self, name):
        """A stage whose table the mod's code doesn't prove is left out, loudly: the port has the PR's own data there."""
        try:
            super().stage(name)
        except F4.LayoutError as e:
            self.report.setdefault("not_ported", {})[name] = str(e)
            self.log(f"NOT PORTED: {name}: {e}")

    def content_of_item(self, snes_id):
        if snes_id in self.mod.layout.nothing:
            return 0
        return self.idm.item_content(snes_id)

    def learned_ability(self, spell_list, snes_id):
        """The ability row a character with this spell list learns the spell as."""
        return self.idm.spell(snes_id)

    def shop_ids(self):
        """{SNES shop: PR product group}"""
        return self.idm.shops

    def ability_of_spell(self, snes_id, min_score=7.0):
        pid = self.idm.spell(snes_id)
        if pid is None:
            return None
        sc = self.idm.doc.get("score", {}).get(f"spells:{snes_id}", 99)
        return pid if sc >= min_score else None

    # --- equipment rights -----------------------------------------------------------------------
    def job_bits(self):
        """SNES class (its bit in the equip masks) -> PR job id: the job of each class's character, and for a class no record
        starts with (the grown Rydia) the job no other class has whose accept flag follows the bit on the most items."""
        if hasattr(self, "_job_bits"):
            return self._job_bits
        jg = self.gd.table("job_group")
        njobs = sum(1 for c in jg.columns if c.startswith("job") and c.endswith("_accept"))
        pairs = []
        items = self.van.items()
        for it in items:
            row = self.idm.item(it.id)
            if not row or row[0] not in ("weapon", "armor") or not it.equip:
                continue
            pr = self.gd.table(row[0]).rows.get(row[1])
            if not pr or int(pr["equip_job_group_id"]) not in jg.rows:
                continue
            g = jg[int(pr["equip_job_group_id"])]
            pairs.append((it.equip_mask, {j for j in range(1, njobs + 1) if g[f"job{j}_accept"] == "1"}))
        status = self.gd.table("character_status")
        out = {}
        for slot, ch in enumerate(self.van.characters()):
            row = status.rows.get(self.idm.character(slot))
            if row and ch["props"]["class"] < 14:
                out[ch["props"]["class"]] = int(row["job_id"])
        for b in sorted(set(range(14)) - set(out)):
            free = [j for j in range(1, njobs + 1) if j not in out.values()]
            best = max(free, key=lambda j: sum((m >> b & 1) == (j in js) for m, js in pairs))
            agree = sum((m >> b & 1) == (best in js) for m, js in pairs) / max(1, len(pairs))
            if agree >= 0.9:
                out[b] = best
        self._job_bits = out
        self._njobs = njobs
        return out

    def job_group_for(self, mask, keep):
        """A job_group row accepting the jobs of a SNES equip mask (an existing row when one matches)."""
        jg = self.mm.table("job_group")
        bits = self.job_bits()
        want = {bits[b] for b in bits if mask >> b & 1}
        unknown = {j for j in keep if j not in bits.values()}   # jobs no SNES bit decides keep the PR's choice
        want |= unknown
        for i, r in jg.rows.items():
            if {j for j in range(1, self._njobs + 1) if r[f"job{j}_accept"] == "1"} == want:
                return i
        return jg.add({f"job{j}_accept": int(j in want) for j in range(1, self._njobs + 1)})

    # --- data -----------------------------------------------------------------------------------
    USE_WEIGHTS = {"effect": 4, "target": 2, "element": 2, "boss": 1, "damage": 1, "splitDamage": 1}
    # item columns that say what an item does (copied from a template), not how strong it is
    ITEM_BEHAVIOUR = ("type_id", "system_id", "attribute_id", "renge_id", "menu_renge_id", "battle_renge_id",
                      "invalid_reflection", "period_id", "throw_flag", "preparation_flag", "drink_flag",
                      "machine_flag", "condition_group_id", "battle_effect_asset_id", "menu_se_asset_id",
                      "menu_function_group_id", "battle_function_group_id")

    def use_template(self, it, mapped):
        """The vanilla consumable whose use (effect, target, element...) is most like it's, or None."""
        if not it.use:
            return None
        van = self.van.items()
        score = lambda j: sum(w for k, w in self.USE_WEIGHTS.items() if van[j].use.get(k) == it.use.get(k))  # noqa: E731
        cands = [j for j in mapped if mapped[j][0] == "item" and van[j].use and clean(van[j].name).lower() != "dummy"]
        best = max(cands, key=lambda j: (score(j), -abs(j - it.id)), default=None)
        return best if best is not None and score(best) >= self.USE_WEIGHTS["effect"] else None

    def add_items(self):
        """Two kinds of item slot get a template (the vanilla item whose PR row they start from):
        SNES items the PR has no row for (slots vanilla left unused) that the mod names get a new
        weapon/armor/item row, content row and name key, copied from the consumable that works most
        alike or else the nearest mapped item of the same kind (armor: the same part); consumables
        whose use the mod changed (a slot given another item) take that template's behaviour
        columns and icon. port_items then writes the mod's values compared with the template."""
        if not self.same_items:
            raise F4.LayoutError("the mod's item ids mean other things than vanilla's (weapons, armor or consumables start "
                                 "elsewhere): the port needs to be told what each item is")
        van, mod = self.van.items(), self.mod.items()
        content = self.mm.table("content")
        msg = self.mm.text("system_en")
        mapped = dict(self.idm.items)
        n = re = 0
        for v, m in zip(van, mod):
            i = v.id
            if i in self.mod.layout.nothing or m == v or not clean(m.name) or clean(m.name).lower() == "dummy":
                continue
            kind = m.kind
            if mapped.get(i):
                if kind != "item" or not m.use or {k: m.use.get(k) for k in self.USE_WEIGHTS} == {
                        k: v.use.get(k) for k in self.USE_WEIGHTS}:
                    continue
                tpl = self.use_template(m, mapped)
                if tpl is None or tpl == i:
                    continue
                pid, tpid = mapped[i][1], mapped[tpl][1]
                t, src = self.mm.table("item"), self.gd.table("item")[tpid]
                for col in self.ITEM_BEHAVIOUR:
                    t.set(pid, col, src[col])
                cid = self.idm.item_content(i)
                if cid is not None:
                    content.set(cid, "icon_id", self.gd.table("content")[self.idm.item_content(tpl)]["icon_id"])
                self.added_items[i] = tpl
                re += 1
                continue
            same = [j for j in mapped if mapped[j][0] == kind
                    and (kind != "armor" or van[j].part == m.part)]
            if not same:
                self.skip(f"item {i} {m.name}: no {kind} to copy")
                continue
            tpl = (self.use_template(m, mapped) if kind == "item" else None) or min(same, key=lambda j: (abs(j - i), j))
            t = self.mm.table(kind)
            pid = t.add({"sort_id": max(int(r["sort_id"]) for r in t.rows.values()) + 1},
                        copy_of=mapped[tpl][1])
            ctpl = self.idm.item_content(tpl)
            key = f"{self.name.upper()}_ITEM_NAME_{i:03d}"
            vals = {"mes_id_name": key, "type_value": pid}
            if m.description:
                vals["mes_id_description"] = f"{self.name.upper()}_ITEM_INF_{i:03d}"
                msg[vals["mes_id_description"]] = clean(m.description)
            cid = content.add(vals, copy_of=ctpl)
            tpl_name = self.gd.messages("system").get(self.gd.table("content")[ctpl]["mes_id_name"], "")
            msg[key] = with_icon(tpl_name, clean(m.name))      # the template's menu icon
            if not readable(m.name):
                self.skip(f"item {i} name: {m.name!r} has letters no table or font reading gives (written without them)")
            self.idm.items[i] = (kind, pid)
            self.idm.contents[(kind, pid)] = cid
            self.added_items[i] = tpl
            n += 1
        self.report["tables"]["retemplated items"] = re
        self.report["tables"]["new items"] = n
        self.log(f"new items: {n}; consumable slots given another item: {re}")

    def port_items(self):
        van, mod = self.van.items(), self.mod.items()
        idm = self.idm

        def rows_of(kind):
            return [(v, m) for v, m in zip(van, mod)
                    if v.id not in self.added_items and idm.item(v.id) and idm.item(v.id)[0] == kind]

        def added(kind):
            return [(van[self.added_items[i]], mod[i], idm.item(i)[1]) for i in sorted(self.added_items)
                    if idm.item(i)[0] == kind]

        es_get = lambda key: (lambda it: it.element_status.get(key, 0))  # noqa: E731
        stat = lambda k: (lambda it: it.stats.get(k, 0))  # noqa: E731
        # a weapon's element bits -> its one PR attribute id (bits learned from vanilla's weapons)
        wbase = self.gd.table("weapon")
        elem_ids = SM.BitIds().learn([(es_get("element")(v), int(wbase[idm.item(v.id)[1]]["attribute_id"]))
                                      for v, _ in rows_of("weapon") if idm.item(v.id)[1] in wbase.rows])
        self.report["fits"]["weapon.attribute_id<-element bits"] = elem_ids.describe()
        for kind, specs in (
            ("weapon", [("attack", lambda it: it.equip["attack"], "attack", "identity"),
                        ("hit", lambda it: it.equip["attackPct"], "accuracy_rate", "identity"),
                        ("price", lambda it: it.price, "buy", "identity"),
                        ("element", lambda it: elem_ids.id_for(es_get("element")(it)), "attribute_id", None)]
             + [(f"stat.{k}", stat(k), k, "identity") for k in F4.STAT_BITS]),
            ("armor", [("defense", lambda it: it.equip["attack"], "defense", "identity"),
                       ("evade", lambda it: it.equip["attackPct"], "evasion_rate", "identity"),
                       ("mdef", lambda it: it.equip["magicDefense"], "ability_defense", "identity"),
                       ("mevade", lambda it: it.equip["magicDefensePct"], "ability_evasion_rate", "identity"),
                       ("price", lambda it: it.price, "buy", "identity")]
             + [(f"stat.{k}", stat(k), k, "identity") for k in F4.STAT_BITS]),
            ("item", [("price", lambda it: it.price, "buy", "identity"),
                      ("power", lambda it: it.use.get("power") if it.use else None, "standard_value", "identity"),
                      ("hit", lambda it: it.use.get("hit") if it.use else None, "accuracy_rate", "identity")])):
            pairs = rows_of(kind)
            touched = self.port_rows(kind, kind, [p[0] for p in pairs], [p[1] for p in pairs],
                                     lambda it: idm.item(it.id)[1], specs, extra=added(kind))
            if kind == "armor":   # element resistance and status protection: bit masks -> group ids
                touched |= self.port_masks(kind, kind, [p[0] for p in pairs], [p[1] for p in pairs],
                                           lambda it: idm.item(it.id)[1], [
                                               ("element", es_get("element"), "resistance_attribute", "attribute_group"),
                                               ("status", es_get("status"), "resistance_condition", "condition_group")],
                                           extra=added(kind))
                self.report["tables"][kind] = len(touched)
            pairs = pairs + [(van[self.added_items[i]], mod[i]) for i in sorted(self.added_items)
                             if idm.item(i)[0] == kind]
            t = self.mm.table(kind)
            base = self.gd.table(kind)
            self.resell(kind, touched)
            if kind == "weapon":
                for v, m in pairs:
                    pid = idm.item(m.id)[1]
                    if m.equip.get("spellCast") != v.equip.get("spellCast"):
                        ab = self.ability_of_spell(m.equip["spellCast"]) if m.equip["spellCast"] else 0
                        if ab is None:
                            self.skip(f"weapon {v.id} casts SNES attack {m.equip['spellCast']}: no PR ability for it")
                        else:
                            t.set(pid, "trigger_ability_id", ab)
            if kind in ("weapon", "armor"):
                for v, m in pairs:
                    if m.equip_mask != v.equip_mask:
                        pid = idm.item(m.id)[1]
                        jg = self.gd.table("job_group")
                        g = jg.rows.get(int((base.rows.get(pid) or t[pid])["equip_job_group_id"]))
                        keep = {j for j in range(1, 30) if g and g.get(f"job{j}_accept") == "1"}
                        t.set(pid, "equip_job_group_id", self.job_group_for(m.equip_mask, keep))
            self.log(f"{kind}: {len(t.changed)} rows")

    SPELL_FIELDS = (("mp", "mpCost", "use_value", "identity"), ("power", "power", "standard_value", "identity"),
                    ("hit", "hit", "accuracy_rate", "identity"))

    def port_spells(self):
        self.port_spell_rows(lambda v: v.id < 192, "...")

    def port_monsters(self):
        van, mod = self.van.monsters(), self.mod.monsters()
        specs = [("level", lambda m: m.props["level"], "lv", "identity"),
                 ("hp", lambda m: m.props["hp"], "hp", "identity"),
                 ("exp", lambda m: m.exp, "exp", "identity"),
                 ("gp", lambda m: m.gp, "gill", "identity"),
                 ("hits", lambda m: m.attack[0], "attack_count", "identity"),
                 ("hit%", lambda m: m.attack[1], "accuracy_rate", "identity"),
                 ("attack", lambda m: m.attack[2], "attack", "identity"),
                 ("evade", lambda m: m.defense[1], "evasion_rate", "identity"),
                 ("defense", lambda m: m.defense[2], "defense", "identity"),
                 ("mevade", lambda m: m.magic_defense[1], "magic_evasion_rate", "identity"),
                 ("mdef", lambda m: m.magic_defense[2], "ability_defense", "identity"),
                 ("speed", lambda m: m.speed[0], "agility", "identity"),
                 ("magic", lambda m: m.props["magicAttack"], "magic", "identity"),
                 ("magic", lambda m: m.props["magicAttack"], "intelligence", "identity"),
                 ("drop rate", lambda m: m.drop_rate, "drop_rate", None),
                 ("type", lambda m: m.props["creatureType"], "species", None),
                 ("boss", lambda m: int(m.props["boss"]), "boss", "identity")]
        pid = lambda m: self.idm.monster(m.id)  # noqa: E731
        self.port_rows("monster", "monster", van, mod, pid, specs)
        t = self.mm.table("monster")
        base = self.gd.table("monster")
        # element weak/resist and status immunity: SNES bit masks -> the PR's group tables
        self.port_masks("monster", "monster", van, mod, pid, [
            ("elements", lambda m: m.props["weakElements"] | m.props["strongElements"] << 8,
             "resistance_attribute", "attribute_group"),
            ("immune", lambda m: m.props["statusImmunity"], "resistance_condition", "condition_group")])
        # drops: SNES 4 slots (steal/50%, 33%, 16%, 2%) -> the PR's drop list and first steal
        for v, m in zip(van, mod):
            p = pid(v)
            if p not in t.rows or m.drops == v.drops:
                continue
            cs = [self.content_of_item(i) for i in m.drops]
            if any(c is None for c in cs):
                self.skip(f"monster {v.id} drops {m.drops}: an item has no PR row")
                continue
            for k, c in enumerate(cs, 1):
                t.set(p, f"drop_content_id{k}", c)
                t.set(p, f"drop_content_id{k}_value", 1 if c else 0)
            t.set(p, "steal_content_id1", cs[0])
        # names
        msg = self.mm.text("system_en")
        vmsg = self.gd.messages("system")
        n = 0
        for v, m in zip(van, mod):
            p = pid(v)
            if p in t.rows and m.name != v.name and m.name:
                if not readable(m.name):
                    self.skip(f"monster {v.id} name: {m.name!r} has letters no table or font reading gives")
                    continue
                key = t[p]["mes_id_name"]
                if key in vmsg:
                    msg[key] = m.name
                    n += 1
        self.report["text"]["monster names"] = n
        self.log(f"monster: {len(t.changed)} rows, {n} names")

    def monster_row(self, slot):
        """The PR monster id of an SNES monster slot, None when it has none."""
        return self.added_monsters.get(slot) or self.idm.monster(slot)

    def spell_row(self, slot):
        """The PR ability id of an SNES attack slot, None when it has none."""
        return self.added_spells.get(slot) or self.idm.spell(slot)

    def port_looks(self):
        """What the mod's spells and attacks look like (tools/ff4_attack_looks.py): their rows here, the colors and the
        summoned creatures in <port>/effects (write_looks), played by the kit's EffectLooks."""
        import ff4_attack_looks
        self.looks = ff4_attack_looks.port(self, **self.attack_looks)

    def port_weapon_looks(self):
        """What the mod's weapons look like in the hand, hitting and thrown (tools/ff4_weapon_looks.py): their rows here, the
        colors and drawings in <port>/effects (write_looks), drawn by the kit's WeaponLooks and EffectLooks."""
        import ff4_weapon_looks
        self.weapon_looks = ff4_weapon_looks.port(self, self.weapon_likes)

    def write_looks(self):
        import ff4_attack_looks
        import ff4_weapon_looks
        ff4_weapon_looks.write(self, getattr(self, "weapon_looks", None))
        if getattr(self, "looks", None):
            ff4_attack_looks.write(self, self.looks)

    def port_art(self):
        """The mod's own monster pictures (tools/ff4_art.py): their rows here, the files in <port>/art (write_art), served
        by the kit's ArtSwap."""
        import ff4_art
        self.pictures = ff4_art.port(self)

    def port_party_art(self):
        """The battle frames, portrait and walking sprite of the mod's own fighters (tools/ff4_party_art.py)."""
        import ff4_party_art
        self.fighters = ff4_party_art.port(self, self.party_art)

    def write_art(self):
        import ff4_art
        import ff4_party_art
        ff4_art.write(self, getattr(self, "pictures", None))
        ff4_party_art.write(self, getattr(self, "fighters", None))
        if getattr(self, "figures", None):          # people in colors the remaster has nobody in (ff4_people)
            from art_folder import ArtFolder
            art = ArtFolder(os.path.join(self.out, "art"), standalone_battle=True)
            for group, (like, grade, frames) in self.figures.items():
                art.figure(group, like, grade, frames)
            art.save()

    def port_formations(self):
        van, mod = self.van.formations(), self.mod.formations()
        n = self.port_parties([(f"formation {i}", i + 1, [mid for mid, cnt in m["monsters"] for _ in range(cnt)])
                               for i, (v, m) in enumerate(zip(van, mod)) if v["monsters"] != m["monsters"]],
                              add_missing=True)     # a battle the PR dropped (unused in vanilla): a new party
        self.log(f"monster_party: {n} formations ({len(self.added_parties)} new)")

    def port_encounters(self):
        """Random battle groups (8 battles each) -> the PR's monster_set rows holding the same
        battles in the same order. A slot matches its party (SNES battle + 1) or a party the PR
        added with the same monsters; a row matching 6 of 8 slots is the group's (several rows may
        share a group). Only the slots the mod changed are written."""
        van, mod = self.van.battle_groups(), self.mod.battle_groups()
        t = self.mm.table("monster_set")
        parties = self.mm.table("monster_party")
        base_parties = self.gd.table("monster_party")

        def pr_key(pid):
            r = base_parties.rows.get(pid)
            return tuple(sorted(int(r[f"monster{k}"]) for k in range(1, 10) if int(r[f"monster{k}"]))) if r else None
        forms = self.van.formations()

        def snes_key(b):
            if b >= len(forms):
                return None
            ids = [self.idm.monster(mid) for mid, cnt in forms[b]["monsters"] for _ in range(cnt)]
            return None if None in ids else tuple(sorted(ids))
        rows = {int(r["id"]): [int(r[f"monster_set{k}"]) for k in range(1, 9)] for r in self.gd.table("monster_set")}
        n = 0
        for kind in ("map", "world"):
            for k, (v, m) in enumerate(zip(van.get(kind, []), mod.get(kind, []))):
                vs = [v[f"battle{j}"] for j in range(1, 9)]
                ms = [m[f"battle{j}"] for j in range(1, 9)]
                if vs == ms:
                    continue
                same = lambda p, b: p - 1 == b or (pr_key(p) is not None and pr_key(p) == snes_key(b))  # noqa: E731
                hits = [rid for rid, seq in rows.items() if sum(same(p, b) for p, b in zip(seq, vs)) >= 6]
                if not hits:
                    self.skip(f"{kind} battle group {k}: no PR monster_set holds {vs}")
                    continue
                if any(b + 1 not in parties.rows for b in ms):
                    self.skip(f"{kind} battle group {k}: battles {[b for b in ms if b + 1 not in parties.rows]} have no PR party")
                    continue
                for rid in hits:
                    for j, (a, b) in enumerate(zip(vs, ms), 1):
                        if a != b:
                            t.set(rid, f"monster_set{j}", b + 1)
                n += 1
        self.report["tables"]["monster_set"] = n
        self.log(f"monster_set: {n} battle groups ({len(t.changed)} rows)")

    def port_shops(self):
        self.port_shop_lists([(k, lambda m=m: [self.content_of_item(i) for i in m], m)
                              for k, (v, m) in enumerate(zip(self.van.shops(), self.mod.shops())) if v != m], "items ")

    def port_characters(self):
        van, mod = self.van.characters(), self.mod.characters()
        specs = [("level", lambda c: c.p["level"], "lv", "identity"),
                 ("hp", lambda c: c.p["hp"], "hp", "identity"),
                 ("mp", lambda c: c.p["mp"], "mp", "identity"),
                 ("str", lambda c: c.p["strength"], "strength", "identity"),
                 ("agi", lambda c: c.p["agility"], "agility", "identity"),
                 ("vit", lambda c: c.p["stamina"], "vitality", "identity"),
                 ("int", lambda c: c.p["intellect"], "intelligence", "identity"),
                 ("spi", lambda c: c.p["spirit"], "spirit", "identity"),
                 ("exp", lambda c: c.p["experience"], "exp", "identity")]

        class C:
            def __init__(self, i, c):
                self.id, self.p, self.e = i, c["props"], c["equip"]
        vr = [C(i, c) for i, c in enumerate(van)]
        mr = [C(i, c) for i, c in enumerate(mod)]
        self.port_rows("character_status", "character_status", vr, mr, lambda c: self.idm.character(c.id), specs)
        # start equipment: right hand, left hand, head, body, arms -> the PR's content_id1-5, matched
        # per slot from vanilla (the slot whose content is the vanilla item's)
        t = self.mm.table("character_status")
        base = self.gd.table("character_status")
        slot_votes = {}
        for c in vr:
            pid = self.idm.character(c.id)
            if pid not in base.rows:
                continue
            row = base[pid]
            for f in ("rightHand", "leftHand", "helmet", "armor", "shield"):
                cid = self.content_of_item(c.e.get(f, 0))
                for k in range(1, 7):
                    if cid and int(row[f"content_id{k}"]) == cid:
                        slot_votes.setdefault(f, Counter())[k] += 1
        slot = {f: v.most_common(1)[0][0] for f, v in slot_votes.items()}
        self.report["fits"]["character equipment slots"] = slot
        # a slot left empty holds the PR's own "nothing" item of that slot: a 0 there stops the first command of a battle
        bare = {k: Counter(int(base[self.idm.character(c.id)][f"content_id{k}"]) for c in vr
                           if self.idm.character(c.id) in base.rows and c.e.get(f, 0) in self.van.layout.nothing) for f, k in slot.items()}
        empty = {k: v.most_common(1)[0][0] for k, v in bare.items() if v}
        if not self.same_items:         # an item id that means another thing now must not land in an armor slot
            self.skip("start equipment: the mod's item ids are not tied yet")
            slot = {}
        for v, m in zip(vr, mr):
            pid = self.idm.character(v.id)
            if pid not in t.rows:
                continue
            for f, k in slot.items():
                if m.e.get(f) != v.e.get(f):
                    cid = self.content_of_item(m.e.get(f, 0)) or empty.get(k)
                    if cid is None:
                        self.skip(f"character {v.id} {f}: item {m.e.get(f)} has no PR row")
                        continue
                    t.set(pid, f"content_id{k}", cid)
        self.log(f"character_status: {len(t.changed)} rows")

    def port_learning(self):
        van, mod = self.van.spell_lists(), self.mod.spell_lists()
        t = self.mm.table("learning")
        rows_by_job = {}
        for r in self.gd.table("learning"):
            rows_by_job.setdefault(int(r["job_id"]), []).append(int(r["id"]))
        n = 0
        for k, (v, m) in enumerate(zip(van.values(), mod.values())):
            if v["learned"] == m["learned"]:
                continue
            job = self.idm.spell_lists.get(k)
            if job is None:
                self.skip(f"spell list {k}: no PR job learns it")
                continue
            want = []
            for lvl, sp in m["learned"]:
                ab = self.ability_of_spell(sp)
                c = self.idm.content(("ability", ab)) if ab else None
                if c is None:
                    self.skip(f"spell list {k}: SNES spell {sp} at level {lvl} has no PR ability")
                    continue
                want.append((lvl, c))
            rows = sorted(rows_by_job.get(job, []), key=lambda i: int(self.gd.table("learning")[i]["value1"]))
            for j, (lvl, c) in enumerate(want):
                if j < len(rows):
                    t.set(rows[j], "value1", lvl)
                    t.set(rows[j], "content_id", c)
                else:
                    t.add({"type_id": 1, "value1": lvl, "value2": 0, "job_id": job, "content_id": c})
            for rid in rows[len(want):]:
                t.set(rid, "value1", 100)         # past the level cap: never learned
            n += 1
        self.report["tables"]["learning"] = n
        self.log(f"learning: {n} spell lists")

    def port_levels(self):
        """Each actor's level table (what it takes to the next level, the gains) onto the growth group of its PR character:
        a SNES row `level` (from it to the next) is the PR's row level + 1. The gains from level 70 on are picks from 8
        random ones the PR keeps in its code: what changed there is reported."""
        van, mod = self.van.levels(), self.mod.levels()
        gc = self.mm.table("growth_curve")
        ex = self.mm.table("exp_table")
        gbase, ebase = self.gd.table("growth_curve"), self.gd.table("exp_table")
        gidx = {(int(r["group_id"]), int(r["lv"])): int(r["id"]) for r in gbase}
        eidx = {(int(r["group_id"]), int(r["lv"])): int(r["id"]) for r in ebase}
        total = lambda g, lv: int(ebase[eidx[g, lv]]["total_exp"]) if (g, lv) in eidx else None  # noqa: E731
        levels = range(1, F4.LAST_ROW + 2)
        # fits from vanilla: SNES per-level HP/MP gain and stat gains, and EXP -> total EXP
        hp_pairs, mp_pairs, exp_pairs = [], [], []
        for actor, tb in van.items():
            g = self.idm.level_tables.get(actor)
            for lv in levels if g else ():
                e, gid = tb["rows"].get(lv), gidx.get((g, lv + 1))
                if e and gid and lv >= tb["start"]:
                    hp_pairs.append((e["hp"], int(gbase[gid]["hp_value1"])))
                    mp_pairs.append((e["mp"], int(gbase[gid]["mp_value1"])))
                    if total(g, lv) is not None and total(g, lv + 1) is not None:
                        exp_pairs.append((e["exp"], total(g, lv + 1) - total(g, lv)))
        fhp, fmp = self.fit("growth.hp", hp_pairs), self.fit("growth.mp", mp_pairs)
        fexp = self.fit("exp_table step<-entry exp", exp_pairs)
        n, done = 0, set()
        for actor, m in mod.items():
            v, g = van.get(actor), self.idm.level_tables.get(actor)
            if v is None or v["rows"] == m["rows"] or g in done:
                continue
            if g is None or not m["rows"]:
                self.skip(f"level table of actor {actor}: {m.get('problem', 'no PR growth group')}")
                continue
            done.add(g)
            shift = 0            # how far this table's totals moved below the current level
            for lv in range(m["start"], 99):
                ve, me = v["rows"][min(lv, F4.LAST_ROW + 1)], m["rows"][min(lv, F4.LAST_ROW + 1)]
                gid = gidx.get((g, lv + 1))
                if gid and ve != me:
                    row = gbase[gid]
                    for key, col, f in (("hp", "hp_value1", fhp), ("mp", "mp_value1", fmp)):
                        if me[key] != ve[key]:
                            new = self.conv(f, me[key], int(row[col]), ve[key])
                            spread = int(row[col.replace("1", "2")]) - int(row[col])
                            gc.set(gid, col, new)
                            gc.set(gid, col.replace("1", "2"), new + max(0, spread))
                    if me["gains"] != ve["gains"]:
                        if isinstance(me["gains"], list):
                            if lv == F4.LAST_ROW + 1:
                                self.skip(f"level table of actor {actor}: the random gains from level 70 on")
                        else:
                            for s in F4.STAT_BITS:
                                gc.set(gid, s, me["gains"].get(s, 0))
                if total(g, lv) is not None and total(g, lv + 1) is not None:
                    step = total(g, lv + 1) - total(g, lv)
                    if me["exp"] != ve["exp"]:
                        new = self.conv(fexp, me["exp"], step, ve["exp"], None)
                        if new is None:
                            self.skip(f"level table of actor {actor} level {lv}: EXP {me['exp']} has no PR conversion")
                        else:
                            shift += new - step
                    if shift:
                        ex.set(eidx[g, lv + 1], "total_exp", total(g, lv + 1) + shift)
            n += 1
        self.report["tables"]["levels"] = n
        self.log(f"levels: {n} tables (growth_curve {len(gc.changed)} rows, exp_table {len(ex.changed)} rows)")

    # --- text -----------------------------------------------------------------------------------
    def port_names(self):
        """Item, weapon, armor and spell names and item descriptions (content.csv keys)."""
        msg = self.mm.text("system_en")
        vmsg = self.gd.messages("system")
        content = self.gd.table("content")
        by_row = {(r["type_id"], int(r["type_value"])): r for r in content}
        n = 0

        def put(key, text):
            nonlocal n
            if key and key != "None" and key in vmsg and text:
                if not readable(text):
                    self.skip(f"name {key}: {text!r} has letters no table or font reading gives")
                    return
                old = vmsg[key]
                tag = re.match(r"^(<[^>]+>)", old)
                msg[key] = (tag.group(1) if tag else "") + text
                n += 1
        for v, m in zip(self.van.items(), self.mod.items()):
            row = self.idm.item(v.id)
            if not row:
                continue
            c = by_row.get((str(M4.CONTENT_TYPE[row[0]]), row[1]))
            if not c:
                continue
            if m.name != v.name:
                put(c["mes_id_name"], clean(m.name))
            if m.description != v.description and m.description:
                put(c["mes_id_description"], clean(m.description))
        for v, m in zip(self.van.spells(), self.mod.spells()):
            ab = self.ability_of_spell(v.id)
            if ab is None or m.name == v.name:
                continue
            c = by_row.get(("4", ab))
            if c:
                put(c["mes_id_name"], clean(m.name))
        # characters and classes
        cs = self.gd.table("character_status")
        vnames, mnames = self.van.img.texts("characterNames"), self.mod.img.texts("characterNames")
        for slot in range(min(len(vnames), len(mnames))):
            pid = self.idm.character(slot)
            if pid in cs.rows and mnames[slot] != vnames[slot]:
                put(cs[pid]["mes_id_name"], clean(mnames[slot]))
        self.report["text"]["names"] = n
        self.log(f"names: {n} keys")

    def key(self, what, n):
        return f"{self.name.upper()}_{what}_{n:03d}"

    def say(self, key, text):
        if not readable(text) or re.search(r"[^\x20-\x7E\n]", text):
            raise ValueError(f"{key}: {text!r} has letters the PR's font may lack")
        self.mm.text("system_en")[key] = text.replace("\n", "\\n")
        return key

    def shown_name(self, cid):
        """What the port shows for a thing of the content table, without its icon."""
        row = self.mm.table("content").rows.get(cid)
        if not row:
            return ""
        key = row["mes_id_name"]
        return pr_plain(self.mm.text("system_en").get(key) or self.gd.messages("system").get(key, ""))

    def item_name(self, i):
        return self.shown_name(self.idm.item_content(i))

    def attack_name(self, slot):
        a = self.ability_of_spell(slot)
        return self.shown_name(self.idm.content(("ability", a))) if a is not None else ""

    def short_names(self, symbols):
        """{(picture, short name) or (None, short name): the name the port shows}: how the SNES text calls the things the
        player can have. Without a picture only where one thing is called so."""
        out, bare = {}, {}
        raw = self.mod.items()
        for x in raw:
            if x.id in self.mod.layout.nothing or not (full := self.item_name(x.id)):
                continue
            for short in {FT.norm(x.name), FT.norm(full)} - {""}:
                out.setdefault((symbols.get(x.symbol), short), full)
                bare.setdefault(short, set()).add(full)
        for slot, x in enumerate(self.mod.spells()):
            full = self.attack_name(slot)
            for short in {FT.norm(x.name), FT.norm(full)} - {""} if full else ():
                bare.setdefault(short, set()).add(full)
                for sym in symbols.values():                            # (a spell bears its magic's picture or its user's)
                    out.setdefault((sym, short), full)
        out.update({(None, k): next(iter(v)) for k, v in bare.items() if len(v) == 1})
        return out

    @property
    def composer(self):
        """The mod's SNES dialogue -> the remaster's (tools/ff4_text.py), once the port's names are in place."""
        if not hasattr(self, "_composer"):
            table = self.mod.rip.char_table("dialog")
            symbols = {k[0]: v[1:] for k, v in table.items() if len(k) == 1 and re.fullmatch(r"\\[a-z]+", v)
                       and v[1:] not in FT.CONTROLS}
            words = FT.words_of([*self.gd.messages("story_mes").values(), *self.gd.messages("system").values()]) | self.known_words
            for text in self.mod.dialogue().values():                   # the mod's own words, where the window doesn't cut them
                words |= FT.words_of([re.sub(r"\\[a-z]+(?:\d\d)?(?:\[\w\w\])?", " ", re.sub(r"[A-Za-z']+-\\n[a-z']+", " ", text).replace("\\n", " "))])
            self._composer = FT.Texts(speaker_tags(self.gd), self.short_names(symbols), words, self.phrases, symbols.values())
        return self._composer

    def port_dialogue(self):
        """The mod's dialogue under its own keys (<Name>_E1_<n>, _E2_, _M<map>_<n>, _B<n>) in
        story_mes, for the event translator; build/port_checks/<Name>_ff4_dialogue.json indexes them
        and marks the lines the mod changed. Who speaks goes on the window's name plate (story_cha, one name a message):
        a line several people speak in is as many messages (<key>, <key>_2, ...; self.spoken: {key: them all})."""
        vd, md = self.van.dialogue(), self.mod.dialogue()
        tell = self.composer.compose
        story, plates = self.mm.text("story_mes_en"), self.mm.text("story_cha_en")
        index, self.spoken = {}, {}
        changed = 0
        names = {t.strip("()").title(): t for t in self.composer.tags.values()}     # (a name written out is the tag's too)
        for key, text in md.items():
            k = dialogue_key(self.name, key)
            whole = tell(text)
            said = FT.speeches(whole, names)
            self.spoken[k] = [k] + [f"{k}_{i}" for i in range(2, len(said) + 1)]
            for part, (who, words) in zip(self.spoken[k], said):
                story[part], plates[part] = words, who
            same = vd.get(key) == text
            index[k] = {"snes": list(key), "changed": not same}
            changed += not same
            if FT.says_something(text) and (bad := FT.faults(whole)):
                self.skip(f"dialogue {k}: {'; '.join(bad)}")
        path = os.path.join(PR_ROOT, "build", "port_checks", f"{self.name}_ff4_dialogue.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(index, f, indent=1, ensure_ascii=False)
        c = self.composer
        self.report["text"]["dialogue"] = {"lines": len(md), "changed": changed, "index": path, "words joined": sorted(c.unknown),
                                           "hyphens kept": sorted(c.hyphens), "short names left": sorted(c.short)}
        self.log(f"dialogue: {len(md)} lines ({changed} the mod changed) under {self.name}_* keys"
                 + (f"; short names left: {', '.join(sorted(c.short)[:12])}" if c.short else ""))
        # the mod's lines on the PR's own story keys, where the scene still plays through the PR's scripts
        # (tools/ff4_line_map.py: the vanilla SNES line -> PR key map; maps the event VM owns show the own keys)
        import ff4_events as EV
        import ff4_line_map as LM
        mrom, vrom = EV.Rom(self.mod.img.data, self.van.img.data), EV.Rom(self.van.img.data)
        owned = EV.owned_maps(mrom, vrom)
        mt = {EV.dialog_id(k): tell(v) for k, v in md.items()}
        vt = {EV.dialog_id(k): tell(v) for k, v in vd.items()}
        placed = LM.place(mt, vt, LM.load(), LM.owned_lines(mrom, owned))
        for k, v in placed.items():
            said = FT.speeches(v, names)
            # (one message of the PR's own script: with several speakers the names stay in the words)
            plates[k], story[k] = said[0] if len(said) == 1 else ("", v)
        self.report["text"]["dialogue"]["placed_on_pr_keys"] = len(placed)
        self.log(f"dialogue: {len(placed)} PR story keys carry the mod's lines (scenes outside the "
                 f"{len(owned)} VM-owned maps)")

    def dialog_keys(self, key):
        """The messages that say an SNES line, in their order."""
        k = dialogue_key(self.name, key)
        return getattr(self, "spoken", {}).get(k, [k])

    # --- places ---------------------------------------------------------------------------------
    AREAS = 1000                    # a new place's area row: + its number

    @property
    def places(self):
        if not hasattr(self, "_places_of"):
            import ff4_places
            self._places_of = ff4_places.Places(self.van, self.mod, self.gd, self.place_names, self.room_kinds)
        return self._places_of

    def map_names(self, m):
        """What the map row of SNES room m says: {"map_title", "area_id"} (a place the remaster hasn't gets its area row now);
        no "area_id" when nothing tells where the room is."""
        area, title = self.places.of(m)
        own = self.__dict__.setdefault("_place_rows", {})
        if isinstance(area, str):
            if area not in own:
                n = len(own)
                own[area] = self.mm.table("area").add({"map_type": 1, "area_name": self.say(self.key("AREA", n), area)}, id=self.AREAS + n)
            area = own[area]
        if title and title not in self.gd.messages("system"):
            keys = self.__dict__.setdefault("_room_titles", {})
            if title not in keys:
                keys[title] = self.say(self.key("ROOM", len(keys)), title)
            title = keys[title]
        return {"map_title": title or "None", **({"area_id": area} if area is not None else {})}

    def port_places(self):
        """The titles of the PR rooms whose SNES room has another one now."""
        t, p = self.mm.table("map"), self.places
        n = 0
        for m, (new, old) in enumerate(zip(p.mod, p.van)):
            if new == old and new[0] not in p.new or not p.own.get(m) or p.own[m][0][0] not in t.rows:
                continue                                                # (the same place in other words: the PR's stay)
            for k, v in self.map_names(m).items():
                t.set(p.own[m][0][0], k, v)
            n += 1
        self.log(f"places: {n} rooms have another title, {len(self.__dict__.get('_place_rows', ()))} places of the mod's own")

    def port_messages(self):
        """The battle messages only the mod has, under <NAME>_BMSG_<n>; a job and a fighter the remaster has no name for."""
        for n, text in sorted(self.messages.items()):
            self.say(self.key("BMSG", n), text)
        jobs, chars, names = self.mm.table("job"), self.mm.table("character_status"), self.mm.table("character_default_name")
        for j, text in self.classes.items():
            jobs.set(j, "mes_id_name", self.say(self.key("JOB", j), text))
        named = {int(r["character_id"]) for r in names.rows.values()}
        for slot in range(len(self.mod.characters())):
            row = self.idm.character(slot)
            if row in chars.rows and row not in named:
                named.add(row)
                key = chars[row]["mes_id_name"]
                names.add({"id": row, "character_id": row, "tag_name": self.gd.messages("system")[key].upper(), "mes_id_name": key})

    END_ROLL = "Assets/GameAssets/Serial/Res/EndRoll/"

    def port_credits(self):
        """The mod's credits at the head of the end roll: the text of its first line, in the remaster's own markup."""
        if not self.credits:
            return
        folder = os.path.join(self.gd.root, "end_roll", *self.END_ROLL.strip("/").split("/"))
        first = min(f for f in os.listdir(folder) if f.endswith("_dev.txt"))
        with open(os.path.join(folder, first), encoding="utf-8-sig") as f:
            key = re.search(r'"messageids": \[\s*"(\w+)"', f.read())[1]      # (the game's file isn't strict JSON)
        with open(os.path.join(folder, "stuff_ja.txt"), encoding="utf-8-sig", newline="") as f:
            text = f.read()
        head = re.search(rf"^{key}\t(<color[^>]*><b>)(.*?)(</b></color>)", text, re.M)
        title, *others = (c.replace("\n", "\\n") for c in self.credits)
        own = head[1] + title + head[3] + "\\n\\n" + "".join("\\n" + o + "\\n" for o in others) + "\\n\\n\\n"
        self.mm.asset("end_roll", self.END_ROLL + "stuff_ja.txt", text[:head.start(1)] + own + text[head.start(1):])
        self.log(f"credits: {title} at the head of the end roll")

    def party_members(self):
        """Who joins and leaves by which number (ff4_party), with the characters' start gear as ported."""
        import ff4_party
        t = self.mm.table("character_status")
        rows = {s: pid for s in range(len(self.mod.characters())) if (pid := self.idm.character(s)) is not None}
        jobs = {self.mod.characters()[s]["props"]["class"]: int(t[pid]["job_id"]) for s, pid in rows.items()}
        jobs.setdefault(ff4_party.RYDIA_GROWN[1], self.GROWN_JOB)
        return ff4_party.Members(self.mod, rows, jobs, {pid: [int(t[pid][f"content_id{k}"]) for k in range(1, 7)] for pid in rows.values()}, self.party)

    def port_events(self):
        """The mod's own events for the kit's event VM (tools/ff4_events.py): event_vm.json beside the port, with FF IV's
        dialect as event_dialect.json (SnesEventHost loads both from the installed port; players need no ROM). Lines
        play under the port's own keys (port_dialogue); the VM runs every trigger, person and exit, New Game included
        (own="all"), so the PR's battle scripts of its own scenes go too: their fights are the mod's now."""
        import ff4_events as EV
        mod = self.mod.img.data
        van = self.van.img.data
        parties = set(self.mm.table("monster_party").rows)
        items = {}
        for i in range(1, 256):
            try:
                c = self.content_of_item(i)
            except (KeyError, IndexError, TypeError):
                c = None
            if c:
                items[i] = c
        import ff4_song_map as SM
        songs, sounds = SM.load()
        # (a spell list belongs to the characters of the classes that use it)
        slots = {c["props"]["class"]: self.idm.character(k) for k, c in enumerate(self.mod.characters())}
        who = {}
        for cls, lists in self.mod.class_spell_lists().items():
            for k in lists:
                if k is not None:
                    who.setdefault(k, set()).update({slots.get(cls)} - {None})
        import ff4_people as FP
        import ff4_ways as FW
        people = FP.People(mod, FW.World(mod, van), van, **self.people)
        members = self.party_members()
        pkg = EV.package(mod, self.name, vanilla=van, own="all",
                         dialog_key=self.dialog_keys, texts=self.composer.compose, parties=parties, items=items,
                         songs=songs, sounds=sounds, ambience=SM.AMBIENCE,
                         spells=self.learned_ability, spell_lists={k: sorted(v) for k, v in who.items()}, shops=self.shop_ids(),
                         save_mark=self.save_mark, people=people, scenes=getattr(getattr(self, "map_port", None), "scenes", None), party=members, walkers=members.walkers(), again=self.again)
        rooms = {int(m): [r["id"] for r in row["rooms"]] for m, row in pkg["maps"].items()}
        self.moon_rooms = sorted({r for m in self.mod.layout.moon_maps() for r in rooms.get(m, ())})
        self.figures = people.write_rows(self.mm.table("mapobject"))
        rom = EV.Rom(mod, van)
        pkg["dialect"] = "event_dialect.json"
        self.added_npcs(pkg["added"], pkg["people"])
        if getattr(self, "map_port", None):
            gone = FP.one_use(self.map_port, {r["look"] for v in pkg["added"].values() for r in v if r["look"] and not r.get("body")})
            self.log("people: story layers out of their rooms, a figure is a thing there and somebody here: " + (", ".join(f"{a} {b}" for a, b in gone) or "none"))
        self.added_points(pkg["added_points"])
        t = self.mm.table("monster_party")
        scripted = [i for i, r in t.rows.items() if r["script_name"] not in ("", "0")]
        for i in scripted:
            t.set(i, "script_name", 0)
        self.set_start(pkg["start"])
        self.mm.write()              # (this stage runs after the tables' write)
        self.report["start"] = pkg["start"]
        self.log(f"start: New Game on PR map {pkg['start']['map']} point {pkg['start']['point']}, then event "
                 f"{pkg['start']['event']:#x} (SNES map {pkg['start']['snes_map']}); {len(scripted)} parties lose the "
                 f"battle scripts of the PR's own scenes")
        os.makedirs(self.out, exist_ok=True)
        EV.write_json(os.path.join(self.out, "event_vm.json"), pkg)
        EV.write_json(os.path.join(self.out, "event_dialect.json"), EV.dialect(rom.ext))
        trig = sum(len(r["triggers"]) for m in pkg["maps"].values() for r in m["rooms"])
        self.report["events"] = {"owned_maps": len(pkg["owned"]), "events": len(pkg["events"]), "entries": len(pkg["entries"]),
                                 "routed_triggers": trig, "warps": len(pkg["warps"]), **pkg["notes"]}
        self.log("people: " + ", ".join(f"{n} {k}" for k, n in people.tally.items()) + f"; {len(self.figures)} repainted figures")
        self.log(f"events: {len(pkg['owned'])} SNES maps on the VM, {trig} routed triggers, {len(pkg['warps'])} warps; "
                 f"moved {rom.moved}; {rom.notes}")

    def port_ai(self):
        """The mod's monster AI on the kit's SNES AI host (tools/ff4_ai.py): a shim script for the monsters whose
        SNES scripts the mod changed, and snes_ai.json (written after the folder: run)."""
        import ff4_ai as FA
        self.ai_package = FA.port(self.mod.img.data, self.van.img.data, self.idm, self.mm, self.name, log=self.log, porter=self)
        self.report["ai"] = {"snes_ai_monsters": len(self.ai_package["dialect"]["run"]),
                             "abilities": len(self.ai_package["dialect"]["abilities"])}

    def port_rooms(self):
        """The mod's maps (tools/ff4_map_port.py): rooms drawn anew or patched, their doors, chests, save points, names, monsters
        and colors. Before the events: they find the port's own rooms."""
        import ff4_map_port
        self.map_port = ff4_map_port.port(self)
        # The event stage places NPCs and arrivals on the standing floor, even at a layer change.
        for name, room in self.map_port.files.items():
            if room.entry_only:
                self._levels[name] = room.standing_layers()
        self.report["maps"] = self.map_port.report()

    def first_point(self, rname):
        import snes_event_common as SC
        room = self.map_port.files.get(rname) if getattr(self, "map_port", None) else None
        return SC.point_object(**(self.map_port.title(room) if room else {}))

    def write_rooms(self):
        """The colors of the rooms whose palette the mod changed (room_colors.json, drawn by the kit's RoomColors)."""
        if getattr(self, "map_port", None):
            self.map_port.write_colors(self.out)

    def port_engine(self):
        """The mod's own battle-formula routines for the kit's 65816 core (tools/engine_package.py, FF IV dialect;
        docs/one-button-porting.md "Battle engine code"): engine_vm.json and its dialect in the port's folder, which
        any kit plugin hosts (PrKit/Engine). A mod whose formulas are vanilla's gets none."""
        import shutil
        import tempfile
        import engine_package as EP
        if not os.path.exists(EP.dialect_path("ff4")):
            self.log("engine: no FF IV engine dialect in this kit: the battle rules are the plugin's")
            return
        fd, path = tempfile.mkstemp(suffix=".sfc")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(bytes(self.mod.img.data))
            pkg = EP.build("ff4", path)
        finally:
            os.remove(path)
        rep = {"routines": len(pkg["routines"]), "bytes": sum(r["bytes"] for r in pkg["routines"].values()),
               "needs": len(pkg["needs"]), "no_point": len(pkg.get("no_point", []))}
        self.report["engine"] = rep
        if not pkg["routines"]:
            self.log("engine: the mod's battle formulas are vanilla's: no engine package")
            return
        with open(os.path.join(self.out, EP.PACKAGE), "w", encoding="utf-8", newline="\n") as f:
            json.dump(pkg, f, separators=(",", ":"))
        shutil.copyfile(EP.dialect_path("ff4"), os.path.join(self.out, pkg["dialect"]))
        self.log(f"engine: {rep['routines']} of the mod's formula routines on the kit's core ({rep['bytes']} bytes of "
                 f"its code); {rep['needs']} reach vanilla code the kit doesn't answer yet; {rep['no_point']} have no PR "
                 f"calculation point yet")

    # --- all ------------------------------------------------------------------------------------
    STAGES = ("add_items", "port_items", "port_weapon_looks", "port_spells", "port_looks", "port_monsters", "port_art", "port_formations", "port_encounters",
              "port_shops", "port_characters", "port_party_art", "port_learning", "port_levels", "port_names", "port_messages", "port_places", "port_credits", "port_dialogue", "port_ai", "port_battle",
              "port_rooms")
    WRITE_STAGES = ("port_events", "write_rooms", "port_engine", "write_ai", "write_art", "write_looks")
    vanilla_rom_path = staticmethod(F4.vanilla_rom_path)

    def port_battle(self):
        """The mod's battle rules for the kit's hosts, and the rows they need (ff4_battle.py)."""
        found = FB.settings(self, self.battle)
        if found:
            self.combat_settings = {**(self.combat_settings or {}), **found}
            self.report["ff4_battle"] = sorted(found["ff4_battle"])

    def write_ai(self):
        """The monsters' scripts. Which rooms read the moon's acts is known now that the rooms have their numbers (port_events)."""
        if getattr(self, "moon_rooms", None):
            self.ai_package["dialect"]["moon_maps"] = self.moon_rooms
            self.log(f"monster AI: the moon's acts in {len(self.moon_rooms)} rooms")
        with open(os.path.join(self.out, "snes_ai.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(self.ai_package, f, separators=(",", ":"))

    @classmethod
    def cli_kwargs(cls, a):
        return {"read_font": not a.no_font}


# --- text helpers ---------------------------------------------------------------------------------


SPEAKERS = ("Cecil", "Kain", "Rydia", "Tellah", "Gilbart", "Rosa", "Yang", "Palom", "Porom", "Cid", "Edge", "Fusoya", "Golbez", "Anna")


def speaker_tags(gd):
    """{SNES character index: what the PR's text has for the name}: a tag ("(CECIL)", "(GILBART)" for Edward), or the plain name
    of one who has none (Golbez, Anna); from the PR's own speaker list."""
    known = sorted({v for k, v in gd.messages("story_mes").items() if k.startswith("SPEAKER_") and re.fullmatch(r"\([A-Z ]+\)|\w+", v)})
    out = {}
    for i, name in enumerate(SPEAKERS):
        best = max(known, key=lambda t: SM.name_score(name, t.strip("()").title()), default=None)
        if best and SM.name_score(name, best.strip("()").title()) >= 0.6:
            out[i] = best
    return out


def dialogue_key(name, key):
    tag = key[0]
    if tag == "event1":
        return f"{name}_E1_{key[1]:03d}"
    if tag == "event2":
        return f"{name}_E2_{key[1]:03d}"
    if tag == "battle":
        return f"{name}_B_{key[1]:03d}"
    return f"{name}_M{key[1]:03d}_{key[2]:02d}"


def main(argv=None):
    return Port.main(argv, __doc__)


if __name__ == "__main__":
    sys.exit(main())
