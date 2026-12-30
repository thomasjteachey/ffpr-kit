"""FF VI: the SNES game's rooms, items, characters, flags and lines as the remaster numbers them (snes_maps.py, idmap.py,
data/snes_event_maps.json, snes_dialog.py), for a mod's ROM and its port."""
import json
import os
import re
import zipfile

import idmap as M
import prdata as P
import snes_dialog
import snes_maps as SM

EMPTY = 0xFF
STATS = ("vigor", "speed", "stamina", "magic")


class Ids:
    def __init__(self, rom_path, doc, zip_path=None):
        """doc: the duet's file: "items" names a function that sets the mod's own item rows ("module:function"), "dialog" the
        file and part of the player's zip that hold its lines."""
        self.rom_path = rom_path
        with open(rom_path, "rb") as f:
            self.rom = f.read()
        if doc.get("items"):
            module, _, function = doc["items"].partition(":")
            getattr(__import__(module), function)()
        with open(P.data_file("snes_event_maps.json"), encoding="utf-8") as f:
            maps = json.load(f)
        self.flags = {int(k, 16): f"{re.sub(r'[^0-9]', '', v[0])}:{v[1]}" for k, v in maps["flags"].items() if v[0].startswith("ScenarioFlag")}
        self.songs = {int(k): v[0] for k, v in maps["bgm"].items()}
        self.names = {int(r["id"]): r["map_name"] for r in P.Table("map")}
        self.captions = snes_dialog.captions(self.rom)
        self.lines, self.people = {}, {}
        if zip_path and doc.get("dialog"):
            name, part = doc["dialog"]
            with zipfile.ZipFile(zip_path) as z:
                self.lines = json.loads(z.read(name))[part]

    # --- places -----------------------------------------------------------------------------------------------------
    def place(self, m, x, y):
        """SNES (map, cell) -> (PR map name, x, y), or None."""
        return SM.to_pr(m, x, y)

    def same_place(self, snes, pr_map, cell):
        """(whether the PR map is a room of the SNES map's, how far the cell is off, or None)."""
        name = self.names.get(pr_map)
        hit = next((mt for mt in SM.pr_maps(snes[0]) if mt.pr == name), None)
        if hit is None:
            return False, None
        return True, (cell[0] - snes[1] - hit.dx, cell[1] - snes[2] - hit.dy)

    # --- what the party has -----------------------------------------------------------------------------------------
    def facts(self, state):
        """The SNES state as the remaster's: {what: value}. Only what both games have."""
        out = {"gil": state["gil"], "chests opened": len(state["chests"]), "party": sorted(M.character(i) for i in state["party"])}
        for i, n in state["items"].items():
            if M.item(int(i)):
                out[f"item {M.item_content(int(i))}"] = n
        for e in state["espers"]:
            out[f"item {M.esper_content(e)}"] = 1
        on = set(state["flags"])
        for bit, flag in self.flags.items():
            out[f"flag {flag}"] = bit in on
        for i, c in state["characters"].items():
            who = f"character {M.character(int(i))} "
            for k in ("level", "exp", "max_hp", "max_mp", *STATS):
                out[who + k] = c[k]
            out[who + "gear"] = sorted(M.item_content(g) for g in c["gear"] if g != EMPTY and M.item(g))
            out[who + "esper"] = 0 if c["esper"] == EMPTY else M.esper_content(c["esper"])
            for s, v in c["spells"].items():
                if M.spell(int(s)):
                    out[who + f"spell {M.spell(int(s))}"] = 100 if v == 255 else v
        return out

    def pr_facts(self, state):
        out = {"gil": state["gil"], "chests opened": len(state["chests"]), "party": sorted(state["party"])}
        out.update({f"item {i}": n for i, n in state["items"]})
        on = set(state["flags"])
        for flag in self.flags.values():
            out[f"flag {flag}"] = flag in on
        magic = {M.spell(k) for k in range(54)}
        for i, c in state["characters"].items():
            who = f"character {i} "
            self.people[int(i)] = c["name"]
            if "level" not in c:
                continue
            for k in ("level", "exp", "max_hp", "max_mp"):
                out[who + k] = c[k]
            for k, v in zip(STATS, c["own"]):
                out[who + k] = v
            out[who + "gear"] = sorted(g for _, g in c["gear"] if g)
            out[who + "esper"] = c["esper"]
            out.update({who + f"spell {s}": min(v, 100) for s, v in c["skills"] if s in magic and v})
        return out

    def battle(self, formation):
        return M.party(formation)

    def song(self, n):
        return self.songs.get(n)

    # --- what is said -----------------------------------------------------------------------------------------------
    def said(self, index):
        """The SNES line, as plain words."""
        return words(self.captions.get(index, ""))

    def pr_said(self, key):
        pages = self.lines.get(key)
        if pages is None:
            pages = [P.messages().get(key, "")]
        return words("\n".join(p or "" for p in pages))

    def name(self, what):
        """A fact's words with the names a reader knows."""
        def one(m):
            kind, n = m.group(1), int(m.group(2))
            if kind == "character":
                return self.people.get(n, m.group(0))
            if kind == "item":
                row = P.Table("content").rows.get(n) or {}
                return "item " + (re.sub(r"<[^>]*>", "", P.messages().get(row.get("mes_id_name", ""), "")) or str(n))
            row = P.Table("ability").rows.get(n) or {}
            key = next((r["mes_id_name"] for r in P.Table("content") if r["type_id"] == "4" and r["type_value"] == str(n)), "")
            return "spell " + (re.sub(r"<[^>]*>", "", P.messages().get(key, "")) or str(n)) if row else m.group(0)
        return re.sub(r"\b(character|item|spell) (\d+)", one, what)


def words(text):
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"(?m)^\s*[\w ?.'-]{2,16}:", " ", text)          # who speaks
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
