"""The audit of what an event leaves behind it (tools/audit left.py, lasting.py, compare.py): a made-up port whose events
leave the right state passes, and each undo or party change taken out of it stops the audit. No game files, no ROM.

    python -m unittest tests.test_audit_left -v
"""
import contextlib
import copy
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
from audit import compare, gate, left, snes_ff5  # noqa: E402
import ff5_events as EV  # noqa: E402

PARTY = (0, 1, 2, 3)                # Bartz, Lenna, Galuf, Faris
WORLD, CASTLE, ROOM, CELLAR = 0, 90, 91, 92
JOIN, LEAVE = ([c + n for n in EV.PARTY_NAMES] for c in (EV.PARTY_JOIN, EV.PARTY_LEAVE))


def ram(at=CASTLE, party=PARTY, riding=0, vehicles=None, timer=None, hidden=False, dark=False, people=(0, 1), cell=(8, 8)):
    """The SNES's RAM as FF V's field keeps it, as a record's text."""
    r = bytearray(0x2000)
    r[0x0AD6], r[0x0AD7], r[0x0AD8], r[0x0AD9] = at & 0xFF, at >> 8, *cell
    for k in range(4):
        r[0x500 + 0x50 * k] = party[k] if k < len(party) else 0x40
    r[0x0ADC] = riding
    for v in range(1, 7):
        w = (vehicles or {}).get(v)
        r[0x0ADD + 4 * (v - 1):0x0ADD + 4 * v] = bytes((w[0] << 5, 0, w[1], w[2]) if w else (0, 0x80, 0, 0))
    if timer:
        event, shown, frames = timer
        r[0x0AFB] = 1 + shown
        r[0x0AFC:0x0B00] = bytes((frames & 0xFF, frames >> 8, event & 0xFF, event >> 8))
    r[0x0BBD] = not hidden
    r[0x0B45] = 0 if dark else 0xF0
    for k in people:
        r[0x1485 + 20 * k] = 1
    return snes_ff5.windows(r)


def op(name, i=(), s=(), r=()):
    return ["op", 0, name, list(i), list(s), list(r)]


def warp(m, people=(0, 1)):
    return ["warp", 0, m, 8, 8, 0, list(people)]


TALK, SPLIT, MEET, SAIL, CLOCK, STOP, FAINT, SEND = range(1, 9)
SHIP = EV.VEHICLES[5]
# event: (what the SNES's game holds once it is over, the port's acts, the frames it took)
STORY = {
    TALK: (dict(), [], 60),
    SPLIT: (dict(at=ROOM, party=(0, 1)), [op("SysCall", s=[LEAVE[2]]), op("SysCall", s=[LEAVE[3]]), warp(ROOM)], 200),
    MEET: (dict(at=CASTLE), [op("SysCall", s=[JOIN[2]]), op("SysCall", s=[JOIN[3]]), warp(CASTLE)], 200),
    SAIL: (dict(at=WORLD, riding=5, people=()),
           [warp(WORLD, ()), op("SetVehicle", (SHIP, 1, 8, 8, 0, 2)), op("SysCall", s=[EV.BOARD[SHIP]])], 200),
    CLOCK: (dict(timer=(STOP, True, 550)), [op("SysCall", s=[f"KIT:timer_start 0 600 1 snesev:{STOP * 10}"])], 50),
    STOP: (dict(), [op("FinishTimer")], 50),
    FAINT: (dict(), [["fade", 0, "out"], op("HidePlayer"), op("ShowPlayer"), ["fade", 0, "in"]], 50),
    SEND: (dict(people=(1,)), [["hide", 0, 0]], 50),
}
START = dict(vehicles={6: (0, 20, 20)})


class Seed:
    """Three rooms: the castle's door leads out to the world and to the room, whose cellar has a door out of its own."""
    code, dl = bytes(200), {"ops": {}}
    events = [None] + [10 * e for e in STORY]
    report, dir = {}, ""
    exits = {str(CASTLE): [[5, 5, WORLD], [6, 6, ROOM]], str(ROOM): [[1, 1, CELLAR]], str(CELLAR): []}
    warp_works = ()             # the remaster's rooms where the Warp spell works

    def __init__(self):
        def place(m, *tiles):
            return {"rooms": [{"id": m + 1, "name": f"Map_{m}", "dx": 0, "dy": 0, "entities": {"0": 40, "1": 41}}],
                    "npcs": [[0, 3, 3, 1000, 600], [1, 4, 4, 1000, 601]], "tiles": [list(t) for t in tiles]}
        self.pkg = {"maps": {str(CASTLE): place(CASTLE, (2, 2, 1002)), str(ROOM): place(ROOM, (2, 2, 1003)),
                             str(CELLAR): place(CELLAR), str(WORLD): {"rooms": [{"id": 1, "name": "World", "dx": 0, "dy": 0}]}},
                    "entries": {"1000": {"cases": [[[], TALK]]}, "1002": {"cases": [[[], SPLIT]]},
                                "1003": {"cases": [[[], MEET]]}},
                    "exits": self.exits, "events": self.events, "owned": [CASTLE, ROOM, CELLAR]}
        self.owned = set(self.pkg["owned"])

    def place(self, m):
        return f"SNES map {m}"

    def table(self, name, game=False):
        return {m + 1: {"moving_availability": str(int(m in self.warp_works))} for m in (CASTLE, ROOM, CELLAR)}


class Left(unittest.TestCase):
    def setUp(self):
        self.seed, self.tmp = Seed(), tempfile.mkdtemp(prefix="audit-left-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.acts = {e: copy.deepcopy(acts) for e, (_snes, acts, _n) in STORY.items()}
        self.snes_warp = ()     # the SNES maps whose properties let the spell work

    def image(self):
        rom = bytearray(EV.hirom(EV.MAP_PROPS) + EV.MAP_PROPS_SIZE * 128)
        for m in self.snes_warp:
            rom[EV.hirom(EV.MAP_PROPS) + EV.MAP_PROPS_SIZE * m + snes_ff5.PERMITS] = snes_ff5.WARP_SPELL
        path = os.path.join(self.tmp, "rom.sfc")
        with open(path, "wb") as f:
            f.write(rom)
        return path

    def audit(self, events=None):
        """The findings of compare.run with the SNES's records and the port's runs as this story has them."""
        jobs = {e: (CASTLE if e != MEET else ROOM, 2, 2, "a tile") for e in events or STORY}
        start = {e: {**START, "at": jobs[e][0], "party": (0, 1) if e == MEET else PARTY,
                     **({"timer": (9, False, 500)} if e == STOP else {})} for e in jobs}
        records = {e: {"trace": [], "start_bits": "00" * 192, "frames": STORY[e][2],
                       "ram": {"start": ram(**start[e]), "end": ram(**{**START, "at": jobs[e][0], **STORY[e][0]})}} for e in jobs}
        runs = {e: {"trace": [], "error": None, "running": False, "acts": self.acts[e]} for e in jobs}
        for e in jobs:
            if (m := STORY[e][0].get("at", jobs[e][0])) != jobs[e][0]:
                records[e]["trace"].append(f"map {m} 8 8")
                runs[e]["trace"].append(f"warp {m} 8 8")
        with mock.patch.object(compare, "jobs", lambda seed: jobs), \
                mock.patch.object(compare, "snes_records", lambda *a, **k: (records, 500)), \
                mock.patch.object(compare, "vm_records", lambda *a, **k: runs), \
                mock.patch.object(snes_ff5, "event_key", lambda seed, e, m: f"e{e}"):
            return compare.run(self.seed, self.image(), work=self.tmp)

    def gating(self, *events):
        return {(f["rule"], f["detail"]["event"]): f["text"] for f in self.audit(events) if f["severity"] in gate.GATING}

    def test_the_story_as_the_snes_leaves_it_passes(self):
        self.assertEqual(self.gating(), {})

    def test_what_is_taken_out_is_found(self):
        """Each act that changes or undoes something, taken out of the port: the audit names the event and what is wrong."""
        def without(e, *gone):
            self.acts = {k: copy.deepcopy(v[1]) for k, v in STORY.items()}
            for i in sorted(gone, reverse=True):
                del self.acts[e][i]
            got = self.gating()
            self.assertEqual(len(got), 1, got)
            (rule, event), text = next(iter(got.items()))
            self.assertEqual(event, e)
            return rule, text.split("): ", 1)[1]
        self.assertEqual(without(SPLIT, 1), ("left-party", "the party is Bartz, Lenna on the SNES, Bartz, Lenna, Faris in the port"))
        self.assertEqual(without(MEET, 0)[0], "left-party")
        self.assertEqual(without(SAIL, 1, 2), ("left-riding", "the party is on the ship on the SNES, on foot in the port"))
        rule, text = without(CLOCK, 0)
        self.assertEqual((rule, text), ("left-timer", "the SNES leaves a shown timer for event 6, the port no timer"))
        self.assertEqual(without(STOP, 0)[0], "left-timer")
        self.assertEqual(without(FAINT, 2), ("left-hidden", "on the SNES the party is drawn, in the port the party is not drawn"))
        self.assertEqual(without(FAINT, 3), ("left-dark", "on the SNES the picture is lit, in the port the picture is left black"))
        self.assertEqual(without(SEND, 0)[0], "left-people")

    def test_the_gate_stops_on_one(self):
        """The whole way: the mod's audit command ends with 1 once an undo is gone, with 0 as it was."""
        folder = os.path.join(self.tmp, "port")
        os.makedirs(folder)
        profile = gate.Profile("made-up", __file__, self.tmp, [{"name": "port"}], None, lambda d: self.seed,
                               {"snes": lambda seed: self.audit()})
        with mock.patch.object(gate, "seeds", lambda *a, **k: [folder]), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(gate.run(profile), 0)
            del self.acts[MEET][1]
            self.assertEqual(gate.run(profile), 1)
        self.assertIn("left-party", out.getvalue())

    def test_a_vehicle_left_elsewhere(self):
        self.acts[TALK] = [op("SetVehicle", (EV.VEHICLES[6], 1, 30, 20, 0))]
        got = self.gating(TALK)
        self.assertEqual(set(got), {("left-vehicles", TALK)})
        self.assertIn("the airship: on world map 0 at (20,20) on the SNES, on world map 0 at (30,20) in the port",
                      got[("left-vehicles", TALK)])

    def test_a_switch_is_not_an_action(self):
        """The port shows and hides by a person's switch at once, the SNES as the next room loads: said, not counted."""
        self.acts[TALK] = [["person", 0, 1, 0]]
        rows = [f for f in self.audit([TALK]) if f["rule"] == "left-people"]
        self.assertEqual([f["severity"] for f in rows], ["info"])
        self.acts[TALK] = [["person", 0, 1, 0], ["hide", 0, 1]]
        self.assertEqual(set(self.gating(TALK)), {("left-people", TALK)})

    def test_the_remasters_own_script_takes_over(self):
        self.acts[TALK] = [op("HidePlayer"), ["ends", 0]]
        self.assertEqual(self.gating(TALK), {})

    # --- the lasting states ---

    def lasting(self):
        return {f["key"]: (f["severity"], f["text"]) for f in self.audit() if f["audit"] == "lasting"}

    def test_a_split_with_one_way_on_is_closed(self):
        self.assertEqual(self.lasting().get(f"lasting/way-out/party:e{SPLIT}"), None)
        self.assertEqual(self.lasting().get(f"lasting/as-snes/party:e{SPLIT}"), None)

    def test_warp_out_of_a_split(self):
        """The remaster lets the spell work in the cellar and the SNES doesn't: the party walks off halved."""
        self.seed.warp_works = (CELLAR,)
        severity, text = self.lasting()[f"lasting/way-out/party:e{SPLIT}"]
        self.assertEqual(severity, "high")
        self.assertIn("Galuf, Faris out of the party; event 3 takes it back", text)
        self.assertIn(f"the Warp spell on SNES map {CELLAR}", text)
        self.snes_warp = (CELLAR,)
        got = self.lasting()
        self.assertNotIn(f"lasting/way-out/party:e{SPLIT}", got)
        self.assertEqual(got[f"lasting/as-snes/party:e{SPLIT}"][0], "info")

    def test_a_door_out_of_a_split(self):
        self.seed.exits = self.seed.pkg["exits"] = {**Seed.exits, str(CELLAR): [[9, 9, WORLD]]}
        self.assertIn(f"the exit of SNES map {CELLAR} at (9,9)", self.lasting()[f"lasting/as-snes/party:e{SPLIT}"][1])

    def test_an_item_that_leaves(self):
        """An item's event leads out of every map that doesn't refuse it, unless it brings them back itself."""
        self.seed.pkg["entries"]["1007"] = {"cases": [[[], SAIL]]}
        self.seed.pkg["item_events"] = {"1693": {"entry": 1007, "deny_snes_maps": [ROOM]}}
        self.assertIn(f"item content 1693 on SNES map {CELLAR},", self.lasting()[f"lasting/as-snes/party:e{SPLIT}"][1])
        self.seed.pkg["item_events"]["1693"]["deny_snes_maps"] = [ROOM, CELLAR]
        self.assertNotIn(f"lasting/as-snes/party:e{SPLIT}", self.lasting())

    def test_nothing_takes_it_back(self):
        """No undo near: the story moved on, no stretch (the comparison still says so when the SNES's party differs)."""
        self.acts[MEET] = []
        self.seed.warp_works = (CELLAR,)
        self.assertNotIn(f"lasting/way-out/party:e{SPLIT}", self.lasting())


class Commands(unittest.TestCase):
    """The PR ops of the commands that leave something (ff5_events)."""

    @staticmethod
    def mn(name, i=(), s=(), comment=""):
        return (name, *i, *s)

    def test_krile_takes_galufs_place(self):
        self.assertEqual(EV.party_ops(bytes([4]), self.mn), [("SysCall", LEAVE[2]), ("SysCall", JOIN[4])])
        self.assertEqual(EV.party_ops(bytes([0x84]), self.mn), [("SysCall", LEAVE[2]), ("SysCall", LEAVE[4])])
        self.assertEqual(EV.party_ops(bytes([0x83]), self.mn), [("SysCall", LEAVE[3])])
        self.assertEqual(EV.party_ops(bytes([0x0B]), self.mn), [("SysCall", JOIN[3])])

    def test_vehicles(self):
        rows = {0: [(1, "W", 0, 0, True)], 2: [(19, "W3", 1, 2, True)], 4: [(29, "Sea", 0, 0, True)], 221: [(299, "Sky", 9, 7, True)],
                300: [(77, "Room", 0, 0, True)]}
        with mock.patch.object(EV, "alignment", lambda *a, **k: rows):
            def arrive(m, x, y, v):
                return EV.arrival_ops(0xE1, bytes([m & 0xFF, m >> 8, x, y, v << 5]), self.mn)
            self.assertIsNone(arrive(0, 5, 6, 0))
            self.assertIsNone(arrive(300, 5, 6, 3))             # a room: the party walks
            for (m, v), row in {(0, 5): 2, (2, 6): 19, (2, 1): 9, (4, 6): 13, (221, 6): 12, (0, 3): 4}.items():
                got = arrive(m, 5, 6, v)
                pid, _n, dx, dy, _ok = rows[m][0]
                self.assertEqual(got[-2:], [("SetVehicle", row, pid, 5 + dx, 6 + dy, 0, 2), ("SysCall", EV.BOARD[row])])
                self.assertEqual({r for _op, r in got[:-2]}, set(EV.VEHICLE_ROWS[v]) - {row})     # one of each vehicle
            self.assertEqual(EV.vehicle_ops(0xD2, bytes([2, 5, 6, 6 << 5 | 24]), self.mn)[-1], ("SetVehicle", 19, 19, 6, 8, 0))
        off = EV.ride_off(self.mn)
        self.assertEqual(off["12"], {"ops": [("SysCall", EV.ALIGHT), ("LoseVehicle", 12)]})
        self.assertEqual({int(t) for t in off}, {t for rows in EV.VEHICLE_ROWS.values() for t in rows})
        self.assertEqual(set(EV.VEHICLE_ROOMS.values()) | set(EV.VEHICLE_WORLDS.values()) | set(EV.VEHICLES.values()), set(EV.BOARD))


class Ram(unittest.TestCase):
    def test_state(self):
        s = snes_ff5.state(ram(at=ROOM, party=(0, 4), riding=6, vehicles={6: (1, 2, 3), 5: (0, 7, 8)}, timer=(300, False, 700), hidden=True))
        self.assertEqual((s["map"], s["cell"], s["party"], s["riding"], s["vehicles"], s["timer"], s["hidden"], s["dark"]),
                         (ROOM, (8, 8), {0, 4}, 6, {5: (0, 7, 8)}, (300, False, 700), True, False))
        self.assertEqual({k for k, on in s["people"].items() if on}, {0, 1})

    def test_a_fade_that_still_runs(self):
        w = {a: 0 for a in range(0x0B40, 0x0B50)}
        w[0x0B43], w[0x0B45] = 0x83, 0x90
        self.assertTrue(snes_ff5.settled_dark(w))               # on its way out
        w[0x0B43], w[0x0B45] = 0x03, 0x10
        self.assertFalse(snes_ff5.settled_dark(w))              # on its way in

    def test_play_leaves_its_start_alone(self):
        start = snes_ff5.state(ram())
        kept = copy.deepcopy(start)
        left.play(start, STORY[SPLIT][1] + [op("LoseVehicle", (EV.VEHICLES[6],))], snes_ff5.Facts(Seed()))
        self.assertEqual(start, kept)


if __name__ == "__main__":
    unittest.main()
