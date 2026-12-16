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
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff4_idmap as M4  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_pr_map as SM  # noqa: E402
from prkit import data  # noqa: E402
from snes_port import PR_ROOT, SnesPort, clean, readable, with_icon  # noqa: E402,F401

# SNES stat bits in the level-up and equipment records (rip: Will Wisdom Vitality Agility Strength)
STAT_BITS = {"spirit": 0x08, "intelligence": 0x10, "vitality": 0x20, "agility": 0x40, "strength": 0x80}
STAT_MOD = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: -1}
SPELL_TEMPLATES = Path(PR_ROOT, "data", "ff4_spell_templates.json")


class Port(SnesPort):
    def __init__(self, mod_data, name, vanilla_data=None, gd=None, idmap=None, out=None, read_font=True, combat=None):
        super().__init__(name, "ff4", gd, idmap or M4.load(), out, combat)
        self.van = F4.Game(vanilla_data if vanilla_data is not None else open(F4.vanilla_rom_path(), "rb").read())
        self.mod = F4.Game(mod_data, self.van.rip)
        fingerprint = hashlib.sha256(self.mod.img.data).hexdigest()
        templates = json.loads(SPELL_TEMPLATES.read_text(encoding="utf-8")).get(fingerprint, {})
        self.spell_templates = {int(slot): entry for slot, entry in templates.items()}
        self.added_items = {}
        self.added_parties = set()       # SNES item -> the SNES item its new PR row was copied from
        if read_font:
            self._font_names()

    # --- helpers --------------------------------------------------------------------------------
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

    def content_of_item(self, snes_id):
        if snes_id in (0, 96, 255):
            return 0
        return self.idm.item_content(snes_id)

    def ability_of_spell(self, snes_id, min_score=7.0):
        pid = self.idm.spell(snes_id)
        if pid is None:
            return None
        sc = self.idm.doc.get("score", {}).get(f"spells:{snes_id}", 99)
        return pid if sc >= min_score else None

    # --- equipment rights -----------------------------------------------------------------------
    def job_bits(self):
        """SNES equip bit -> PR job id, learned from vanilla weapons/armor: the job whose accept flag
        follows the bit on the most items."""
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
        out = {}
        for b in range(14):
            best = max(range(1, njobs + 1), key=lambda j: sum((m >> b & 1) == (j in js) for m, js in pairs))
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
        van, mod = self.van.items(), self.mod.items()
        content = self.mm.table("content")
        msg = self.mm.text("system_en")
        mapped = dict(self.idm.items)
        n = re = 0
        for v, m in zip(van, mod):
            i = v.id
            if i in (0, 96, 255) or m == v or not clean(m.name) or clean(m.name).lower() == "dummy":
                continue
            kind = "weapon" if i < 96 else "armor" if i < 176 else "item"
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
                    and (kind != "armor" or F4.armor_part(j) == F4.armor_part(i))]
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
        stat = lambda k: (lambda it: STAT_MOD[it.equip["statMod"]] if it.equip and it.equip["stats"] & STAT_BITS[k] else 0)  # noqa: E731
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
             + [(f"stat.{k}", stat(k), k, "identity") for k in STAT_BITS]),
            ("armor", [("defense", lambda it: it.equip["attack"], "defense", "identity"),
                       ("evade", lambda it: it.equip["attackPct"], "evasion_rate", "identity"),
                       ("mdef", lambda it: it.equip["magicDefense"], "ability_defense", "identity"),
                       ("mevade", lambda it: it.equip["magicDefensePct"], "ability_evasion_rate", "identity"),
                       ("price", lambda it: it.price, "buy", "identity")]
             + [(f"stat.{k}", stat(k), k, "identity") for k in STAT_BITS]),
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
        if not self.spell_templates:
            return
        spells = self.mod.spells()
        abilities = self.mm.table("ability")
        original = self.gd.table("ability")
        content = self.mm.table("content")
        text = self.mm.text("system_en")
        vanilla_text = self.gd.messages("system")
        for slot, template in self.spell_templates.items():
            spell = spells[slot]
            ability = self.ability_of_spell(slot)
            source = template["ability"]
            source_content = content[self.idm.content(("ability", source))]
            content_id = self.idm.content(("ability", ability))
            targeting = original[template["targeting"]]
            # Retain the ability and content IDs learned in existing saves.
            fields = ("system_id", "attribute_id", "attribute_group_id", "battle_function_group_id",
                      "battle_effect_asset_id", "invalid_boss", "process_prog")
            for field in fields:
                abilities.set(ability, field, original[source][field])
            for field in ("renge_id", "menu_renge_id", "battle_renge_id"):
                abilities.set(ability, field, targeting[field])
            for _, prop, field, _ in self.SPELL_FIELDS:
                abilities.set(ability, field, spell.props[prop])
            abilities.set(ability, "invalid_reflection", int(spell.props["noReflect"]))
            abilities.set(ability, "ability_wait", spell.props["castingTime"])

            # A repurposed spell must not rename other ability rows that share its old text keys.
            name_key = f"MSG_PORT_FF4_SPELL_NAME_{ability}"
            description_key = f"MSG_PORT_FF4_SPELL_INF_{ability}"
            content.set(content_id, "mes_id_name", name_key)
            content.set(content_id, "mes_id_description", description_key)
            text[name_key] = with_icon(vanilla_text[source_content["mes_id_name"]], clean(spell.name))
            text[description_key] = vanilla_text[source_content["mes_id_description"]]
        self.log(f"spells with replacement effects: {len(self.spell_templates)}")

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
        for v, m in zip(vr, mr):
            pid = self.idm.character(v.id)
            if pid not in t.rows:
                continue
            for f, k in slot.items():
                if m.e.get(f) != v.e.get(f):
                    cid = self.content_of_item(m.e.get(f, 0))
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
        van, mod = self.van.levels(), self.mod.levels()
        gc = self.mm.table("growth_curve")
        ex = self.mm.table("exp_table")
        gbase, ebase = self.gd.table("growth_curve"), self.gd.table("exp_table")
        gidx = {(int(r["group_id"]), int(r["lv"])): int(r["id"]) for r in gbase}
        eidx = {(int(r["group_id"]), int(r["lv"])): int(r["id"]) for r in ebase}
        # fits from vanilla: SNES per-level HP/MP gain and stat gains, and EXP -> total EXP
        hp_pairs, mp_pairs, exp_pairs = [], [], []
        for k, tb in enumerate(van):
            g = self.idm.level_tables.get(k)
            if g is None:
                continue
            total = None
            for j, e in enumerate(tb["entries"]):
                lv = tb["start"] + j + 1
                gid = gidx.get((g, lv))
                if gid:
                    hp_pairs.append((e["hp"], int(gbase[gid]["hp_value1"])))
                    mp_pairs.append((e["mp"], int(gbase[gid]["mp_value1"])))
                # the SNES entry for level lv holds the EXP from lv - 1 to lv; the PR keeps totals
                e1, e0 = eidx.get((g, lv)), eidx.get((g, lv - 1))
                if e1 and e0 and j:
                    exp_pairs.append((e["exp"], int(ebase[e1]["total_exp"]) - int(ebase[e0]["total_exp"])))
        fhp, fmp = self.fit("growth.hp", hp_pairs), self.fit("growth.mp", mp_pairs)
        fexp = self.fit("exp_table step<-entry exp", exp_pairs)
        n = 0
        for k, (v, m) in enumerate(zip(van, mod)):
            if v == m:
                continue
            g = self.idm.level_tables.get(k)
            if g is None:
                self.skip(f"level table {k}: no PR growth group")
                continue
            shift = 0            # how far this table's totals moved below the current level
            for j, (ve, me) in enumerate(zip(v["entries"], m["entries"])):
                lv = m["start"] + j + 1
                gid = gidx.get((g, lv))
                if gid and ve != me:
                    row = gbase[gid]
                    for key, col, f in (("hp", "hp_value1", fhp), ("mp", "mp_value1", fmp)):
                        if me[key] != ve[key]:
                            new = self.conv(f, me[key], int(row[col]), ve[key])
                            spread = int(row[col.replace("1", "2")]) - int(row[col])
                            gc.set(gid, col, new)
                            gc.set(gid, col.replace("1", "2"), new + max(0, spread))
                    if (me["stats"], me["statMod"]) != (ve["stats"], ve["statMod"]):
                        for s, bit in STAT_BITS.items():
                            gc.set(gid, s, STAT_MOD[me["statMod"]] if me["stats"] & bit else 0)
                e1, e0 = eidx.get((g, lv)), eidx.get((g, lv - 1))
                if e1 and e0 and j:
                    step = int(ebase[e1]["total_exp"]) - int(ebase[e0]["total_exp"])
                    if me["exp"] != ve["exp"]:
                        new = self.conv(fexp, me["exp"], step, ve["exp"], None)
                        if new is None:
                            self.skip(f"level table {k} level {lv}: EXP {me['exp']} has no PR conversion")
                        else:
                            shift += new - step
                    if shift:
                        ex.set(e1, "total_exp", int(ebase[e1]["total_exp"]) + shift)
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
            if ab is None or m.id in self.spell_templates or m.name == v.name:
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

    def port_dialogue(self):
        """The mod's dialogue under its own keys (<Name>_E1_<n>, _E2_, _M<map>_<n>, _B<n>) in
        story_mes, for the event translator; build/port_checks/<Name>_ff4_dialogue.json indexes them
        and marks the lines the mod changed."""
        vd, md = self.van.dialogue(), self.mod.dialogue()
        tags = speaker_tags(self.gd)
        story = self.mm.text("story_mes_en")
        index = {}
        changed = 0
        for key, text in md.items():
            k = dialogue_key(self.name, key)
            story[k] = pr_text(text, tags)
            same = vd.get(key) == text
            index[k] = {"snes": list(key), "changed": not same}
            changed += not same
        path = os.path.join(PR_ROOT, "build", "port_checks", f"{self.name}_ff4_dialogue.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(index, f, indent=1, ensure_ascii=False)
        self.report["text"]["dialogue"] = {"lines": len(md), "changed": changed, "index": path}
        self.log(f"dialogue: {len(md)} lines ({changed} the mod changed) under {self.name}_* keys")
        # the mod's lines on the PR's own story keys, where the scene still plays through the PR's scripts
        # (tools/ff4_line_map.py: the vanilla SNES line -> PR key map; maps the event VM owns show the own keys)
        import ff4_events as EV
        import ff4_line_map as LM
        mrom, vrom = EV.Rom(self.mod.img.data, self.van.img.data), EV.Rom(self.van.img.data)
        owned = EV.owned_maps(mrom, vrom)
        mt = {EV.dialog_id(k): pr_text(v, tags) for k, v in md.items()}
        vt = {EV.dialog_id(k): pr_text(v, tags) for k, v in vd.items()}
        placed = LM.place(mt, vt, LM.load(), LM.owned_lines(mrom, owned))
        for k, v in placed.items():
            story[k] = v
        self.report["text"]["dialogue"]["placed_on_pr_keys"] = len(placed)
        self.log(f"dialogue: {len(placed)} PR story keys carry the mod's lines (scenes outside the "
                 f"{len(owned)} VM-owned maps)")

    def port_events(self):
        """The mod's own events for the kit's event VM (tools/ff4_events.py): event_vm.json beside the port, with FF IV's
        dialect as event_dialect.json (SnesEventHost loads both from the installed port; players need no ROM). Lines
        play under the port's own keys (port_dialogue); the VM runs the triggers of the maps the mod changed."""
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
        pkg = EV.package(mod, self.name, vanilla=van, own="changed",
                         dialog_key=lambda key: dialogue_key(self.name, key), parties=parties, items=items)
        rom = EV.Rom(mod, van)
        pkg["dialect"] = "event_dialect.json"
        os.makedirs(self.out, exist_ok=True)
        EV.write_json(os.path.join(self.out, "event_vm.json"), pkg)
        EV.write_json(os.path.join(self.out, "event_dialect.json"), EV.dialect(rom.ext))
        trig = sum(len(r["triggers"]) for m in pkg["maps"].values() for r in m["rooms"])
        self.report["events"] = {"owned_maps": len(pkg["owned"]), "events": len(pkg["events"]), "entries": len(pkg["entries"]),
                                 "routed_triggers": trig, "warps": len(pkg["warps"]), "moved_tables": rom.moved,
                                 "commands": rom.notes}
        self.log(f"events: {len(pkg['owned'])} SNES maps on the VM, {trig} routed triggers, {len(pkg['warps'])} warps; "
                 f"moved {rom.moved}; {rom.notes}")

    def port_ai(self):
        """The mod's monster AI on the kit's SNES AI host (tools/ff4_ai.py): a shim script for the monsters whose
        SNES scripts the mod changed, and snes_ai.json (written after the folder: run)."""
        import ff4_ai as FA
        self.ai_package = FA.port(self.mod.img.data, self.van.img.data, self.idm, self.mm, self.name, log=self.log)
        self.report["ai"] = {"snes_ai_monsters": len(self.ai_package["dialect"]["run"]),
                             "abilities": len(self.ai_package["dialect"]["abilities"])}

    def port_maps(self):
        """The mod's changed rooms redrawn on their PR rooms with the PR's own tiles (tools/ff4_maps.py): the changed
        cells' learned stacks and collision, written as the rooms' tilemap and collision files under the port."""
        import ff4_maps as FM
        rep = FM.port(self.mod.img.data, self.van.img.data, self.out, keys_name=f"{self.name.lower()}_maps", log=self.log)
        self.report["maps"] = {k: v for k, v in rep.items() if k != "maps"}

    def port_engine(self):
        """The mod's own battle-formula routines for the kit's 65816 core (tools/engine_package.py, FF IV dialect;
        docs/one-button-porting.md "Battle engine code"): engine_vm.json and its dialect in the port's folder, which
        any kit plugin hosts (PrKit/Engine). A mod whose formulas are vanilla's gets none."""
        import shutil
        import tempfile
        import engine_package as EP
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
    STAGES = ("add_items", "port_items", "port_spells", "port_monsters", "port_formations", "port_encounters",
              "port_shops", "port_characters", "port_learning", "port_levels", "port_names", "port_dialogue", "port_ai")
    WRITE_STAGES = ("port_events", "port_maps", "port_engine", "write_ai")
    vanilla_rom_path = staticmethod(F4.vanilla_rom_path)

    def write_ai(self):
        with open(os.path.join(self.out, "snes_ai.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(self.ai_package, f, separators=(",", ":"))

    @classmethod
    def cli_kwargs(cls, a):
        return {"read_font": not a.no_font}


# --- text helpers ---------------------------------------------------------------------------------


def speaker_tags(gd):
    """{SNES character index: PR name tag} e.g. {0: "(CECIL)"} from the PR's own speaker list."""
    sm = gd.messages("story_mes")
    tags = sorted({v for k, v in sm.items() if k.startswith("SPEAKER_") and re.fullmatch(r"\([A-Z ]+\)", v)})
    order = ["Cecil", "Kain", "Rydia", "Tellah", "Edward", "Rosa", "Yang", "Palom", "Porom", "Cid", "Edge",
             "FuSoYa", "Golbez", "Anna"]
    out = {}
    for i, name in enumerate(order):
        best = max(tags, key=lambda t: SM.name_score(name, t[1:-1].title()), default=None)
        if best and SM.name_score(name, best[1:-1].title()) >= 0.6:
            out[i] = best
    return out


def pr_text(text, tags):
    """SNES dialogue escapes -> PR message text (\\n kept as the PR's literal \\n)."""
    t = text.replace("\\line", "<P>\\n")
    t = re.sub(r"\\char(\d\d)", lambda m: tags.get(int(m.group(1)), "???"), t)
    t = t.replace("\\item", "(ITEM_N)").replace("\\gp", "(NUM)")
    t = re.sub(r"\\(song|wait)\[[0-9A-F]{2}\]", "", t)
    t = re.sub(r"\\x[0-9A-Fa-f]{2}", "", t)
    return t.replace("\n", "\\n")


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
