"""Compile the mod's monster AI into PR scripts (tools/ai_compile.py) and add them to the mod.

Each compiled monster gets its own new script (sc_ai_<mod>_NNN) and its
monster.script_id points at it, so shared vanilla scripts stay intact. Scripts
the mod didn't change, and scripts using features the compiler can't express
(bringing monsters in, events, animations) keep the PR's own script.

Bosses are compiled only when nothing else in the PR depends on their AI: the
PR's own script for them sets no modes or battle-specific variables, and their
formations' battle event scripts either don't touch AI state (cosmetic routines,
or ones checked by hand: SAFE_SCRIPTS) or run a routine that owns which monsters
are on screen (ENTRANCE_SCRIPTS). Those fights are hybrids: the mod's AI with its own
"bring in / hide" instructions left out, the PR routine handling entrances.
Anything else (story events, the final battle's tiers) keeps the PR's script.
"""
import copy
import json
import os
from collections import Counter

import glob

import ai_compile as AC
import ai_corpus
import ff6snes as S
import port_misses
import port_specials
import prdata as P
import snes_ai as A

AI_PATH = "Assets/GameAssets/Serial/Res/Battle/MonsterAI"
BATTLE_SCRIPTS = os.path.join(P.VANILLA, "battle_script", "Assets", "GameAssets", "Serial", "Res", "Battle", "BattleScript")
GENERIC_SYSCALLS = {"WaitBattleEndEnemyDisappear", "血塗られた盾", "PauseEscapeManipulate", "ResumeEscapeManipulate",
                    "HideBattleUI", "ShowBattleUI", "プレイヤーサイドZ値変更", "プレイヤーサイドZ値戻す"}
# Battle event scripts read by hand (pr/vanilla/battle_script): they don't depend on the
# AI of the bosses in them (Veldt: Gau joining; Cultists' Tower: statuses at the start).
# Nelapa's script is safe once its PR-only opening act is gone (drop_vanilla_ai_remnants): its SNES AI
# owns that act; the rest of the PR script only services the escape countdown.
SAFE_SCRIPTS = {"sc_b_0239", "sc_b_2019", "sc_b_2024"}
# The PR's copies of its monsters' vanilla AI in their battle scripts (lines, forced acts), by SNES
# origin: tools/pr_battle_origins.py. drop_vanilla_ai_remnants removes them from fights the plugin
# runs on the mod's own scripts.
ORIGINS = P.data_file("pr_battle_origins_ff6.json")
REMNANT = "vanilla AI the mod's SNES script replaces (port_ai.drop_vanilla_ai_remnants)"
# acts whose controller waits for them: a Nop alone stalls the fight, so they're reported, not dropped
# (a mod rewrites the controller itself)
STALLING_ACTS = {"BattleActFury"}
# a scene of the vanilla AI (a labelled block whose lines all go): what it shows and does goes too; its
# control flow and the system calls that pair up around it (GENERIC_SYSCALLS: escape and UI holds, layer
# order) stay, so whatever the caller paused is resumed
SCENE_OPS = {"Msg", "MsgClose", "PlayBattleEffect", "SyncBattleEffect", "BattleAction", "BattleAnim", "Wait",
             "PlaySE", "StopSE", "PlayBGM", "StopBGM", "SyncBGM", "FadeOut", "BattleAddEnemy", "BattleAddFellow",
             "BattleCondition", "BattleSleepEnemy", "SysCall"}
# Event scripts whose routine decides who is on screen: Chadarnook's switch, Hidon's
# ghosts, Inferno's parts, Air Force's bays, No.128's arms, tentacles, Dream Stooges,
# Ultros moving (Esper Cave), Soul Saver.
# Event scripts that play an SNES battle event when the fight opens, the monsters it brings in
# already on screen in the PR party: the AI's "event N" and its bring-ins are left out (the
# Whelk: event 5 is the Biggs/Wedge talk sc_b_0011 shows first; the mod then brings the head out).
INTRO_SCRIPTS = {"sc_b_0011": {0x05}}
ENTRANCE_SCRIPTS = {"sc_b_2016", "sc_b_2020", "sc_b_2021", "sc_b_2013", "sc_b_2010", "sc_b_2029", "sc_b_2028",
                    "sc_b_2007", "sc_b_0939"}
# Of those, routines that can't stand in for a mod's own F5 entries where its scripts run in the plugin
# (SNES_AI_STATUS), so those entries stay the mod's: they never hide a monster (at most they revive one that truly
# died), or they act on the PR AI's variables, which a mod's scripts never write (decompiled, tools/decomp/bosses).
# The mod's arms and parts (boss flag: HP loss doesn't kill) never die in the PR, so a revive routine never acts there.
# Found by a hybrid-fight batch (2026-11-29), after the user's Number 128 on the Deck:
#   sc_b_2010 Number 128: No128RebornCheck sets a dead arm's HP back after its timer; adds or hides nobody. A killed
#     arm's hide left to it stood at 1 HP for good.
#   sc_b_2021 Inferno: InfernoEnemyCheck, the same shape (set_CurrentHP, timer resets). Striker/Rake sat at 0 HP for
#     a minute, died, and came back at 2/3 HP instead of hiding and returning full after the mod's timer.
#   sc_b_2020 Hidon: HiddenEnemyCheck reads the units and writes the PR AI's variables only. Hidon's "bring the
#     ghosts back" and his own extra life were dropped: dead ghosts stayed dead, Hidon died at the 0-HP limit.
#   sc_b_2016 Chadarnook: ChadarnookSwich switches forms by the PR AI's state. The mod's own swap (F5 0E on a timer)
#     was dropped and the forms never switched.
READ_ONLY_ROUTINES = {"sc_b_2010", "sc_b_2021", "sc_b_2020"}
# FF6 engine callbacks dedicated to morphing. Other battle callbacks may also stage
# dialogue, enemies, or victory, so the porter leaves them in place.
NATIVE_MORPH_CALLS = {"チャダルヌーク切り替え処理"}
# PR abilities whose effect writes variables a battle routine reads
COUPLING_PROGS = {"IFRIT_SHIVA_BATTLE_VARIABLE_CALC", "VARGAS_BATTLE_VARIABLE_CALC"}
COUPLED = {"GetEnemyMode", "BattleCondition", "BattleAddEnemy", "BattleSleepEnemy", "BattleForceExit", "BattleEndEnabled"}
FINAL_BATTLE = set(range(343, 352))  # Kefka's tower tiers (SNES ids)


class BossPolicy:
    """Which bosses can take a compiled script without breaking PR battle events."""

    def __init__(self):
        names = {r["id"]: r["script_name"] for r in P.Table("script")}
        self.risky = {}
        self.native_morph_calls = {}
        self.adding = set()   # battle scripts that bring monsters in themselves (BattleAddEnemy)
        for f in glob.glob(os.path.join(BATTLE_SCRIPTS, "*.json")):
            doc = json.load(open(f, encoding="utf-8"))
            calls = {m["operands"]["sValues"][0] for m in doc["Mnemonics"] if m["mnemonic"] == "SysCall"}
            morph_calls = calls & NATIVE_MORPH_CALLS
            if morph_calls:
                self.native_morph_calls[os.path.basename(f)[:-5]] = morph_calls
            used = {m["mnemonic"] for m in doc["Mnemonics"]} & COUPLED
            if "BattleAddEnemy" in used:   # brings monsters in itself (the Flans' split, Chaser's Trappers, Opinicus)
                self.adding.add(os.path.basename(f)[:-5])
            special = calls - GENERIC_SYSCALLS
            if used or special:
                self.risky[os.path.basename(f)[:-5]] = sorted(used) + sorted(special)[:3]
        self.party_scripts = {}
        self.script_parties = {}   # (monster, battle script) -> the parties with both
        for r in P.Table("monster_party"):
            name = names.get(r["script_name"])
            for k in range(1, 10):
                m = int(r[f"monster{k}"])
                if m and name:
                    self.party_scripts.setdefault(m, set()).add(name)
                    self.script_parties.setdefault((m, name), set()).add(int(r["id"]))
        self.parties, self.members = {}, {}
        for r in P.Table("monster_party"):
            if int(r["id"]) >= 2000:  # the porter's own random-encounter formations
                continue
            for k in range(1, 10):
                m = int(r[f"monster{k}"])
                if m:
                    if int(r["id"]) not in self.parties.setdefault(m, []):
                        self.parties[m].append(int(r["id"]))
                    self.members.setdefault(int(r["id"]), set()).add(m)

    def party_members(self, party):
        return self.members.get(party, set())

    def parties_all(self):
        return set(self.members)

    def add_event_parties(self, mpt):
        """The parties port_events made for the mod's story fights (7000 + the PR's event party: the mod's line-up
        on that party's look and battle script) count as the fights their monsters are in."""
        self._add((pid, r) for pid, r in mpt.rows.items()
                  if 7000 <= pid < 9000)   # port_events' story fights, and new_fights' (8000 + formation)

    def add_own_parties(self, mpt):
        """A monster no party of the game fields (its unused ones, those only another fight's event brings in) that the mod
        puts in formations of its own: the parties made for them are the fights it is in. Left out, it counted as having no
        fight and kept whatever AI the game's row names: a monster of another number's, or none. -> their SNES ids."""
        game = P.Table("monster_party").rows
        own = {pid: r for pid, r in mpt.rows.items() if pid not in game}
        new = {m for r in own.values() for m in (int(r.get(f"monster{k}", "0") or 0) for k in range(1, 10))
               if 0 < m <= 384 and not self.parties.get(m)}
        self._add(own.items(), new)
        return sorted(m - 1 for m in new)

    def _add(self, parties, only=None):
        names = {r["id"]: r["script_name"] for r in P.Table("script")}
        for pid, r in parties:
            name = names.get(r.get("script_name"))
            for k in range(1, 10):
                m = int(r.get(f"monster{k}", "0") or 0)
                if not m or only is not None and m not in only:
                    continue
                if pid not in self.parties.setdefault(m, []):
                    self.parties[m].append(pid)
                self.members.setdefault(pid, set()).add(m)
                if name:
                    self.party_scripts.setdefault(m, set()).add(name)
                    self.script_parties.setdefault((m, name), set()).add(pid)

    def drop_parties(self, gone):
        """Parties not fought any more (a new fight took over their story event: replace_fights): their
        battle scripts no longer count for their monsters (the mod's Soulblazers left party 463's sc_b_0939), nor
        do the PR's copies of those parties (the same line-up and script: 463's 3409, which no map starts)."""
        rows = P.Table("monster_party").rows

        def look(r):
            return r.get("script_name"), tuple(sorted(r.get(f"monster{k}", "0") for k in range(1, 10)))
        gone = set(gone)
        looks = {look(rows[p]) for p in gone if p in rows}
        gone |= {p for p, r in rows.items() if look(r) in looks}
        for (m, name), ps in self.script_parties.items():
            if ps and ps <= gone:
                self.party_scripts.get(m, set()).discard(name)

    def snes_reason(self, e, vdoc, replaced=()):
        """With the plugin's interpreter (SNES_AI): None if boss e (SNES id) can run its mod script there,
        else why it keeps the PR's AI. The PR AI's own modes and variables matter only where a battle
        script of its fights reads them (GetEnemyMode, a boss routine): those are risky unless the profile
        lists the script as one that works alongside the mod's AI (snes_ai_hybrid_scripts: the plugin
        sets the modes it reads, snes_ai_events). replaced: vanilla parties port_events swapped for the mod's
        line-up (7000 + party): not fought any more."""
        keep = profile_setting("snes_ai_keep", {})
        if e in keep:
            return keep[e]
        # Later waves may have separate monster parties with no script on their rows.
        # Their owning battle script can be declared by a profile after checking its staging.
        staging = profile_setting("snes_ai_native_staging", {}).get(e)
        hybrid = profile_setting("snes_ai_hybrid_scripts", {})
        if e in FINAL_BATTLE and staging not in hybrid:
            return "final battle (the PR's four tiers are its own battle event)"
        if not [p for p in self.parties.get(e + 1, []) if p not in replaced]:
            if e in profile_setting("snes_ai_brought_in", {}):
                return None   # brought in by a fight on the plugin (checked once pass 1 is done)
            return "no formation of its own (another fight's event brings it in)"
        scripts = set(self.party_scripts.get(e + 1, ()))
        if staging:
            scripts.add(staging)
        for name in sorted(scripts):
            if name in SAFE_SCRIPTS or name in ENTRANCE_SCRIPTS or name in INTRO_SCRIPTS or name in hybrid or name in self.native_morph_calls:
                continue
            if name in self.risky:
                return f"battle event {name} uses " + "/".join(self.risky[name])
        return None

    def reason(self, e, vdoc, ab=None):
        """(None, hybrid) if boss e (SNES id) can be compiled, else (why not, False)."""
        if e in FINAL_BATTLE:
            return "final battle", False
        if vdoc is None:
            return "PR script not found", False
        if not self.parties.get(e + 1):
            return "no formation of its own (another fight's event brings it in)", False
        if {m["mnemonic"] for m in vdoc["Mnemonics"]} & {"ModeSet", "ModeCount"}:
            return "PR script sets modes for its battle event", False
        if ab is not None:
            progs = {ab[x]["process_prog"] for m in vdoc["Mnemonics"] for x in m["operands"]["iValues"]
                     if m["mnemonic"].endswith("Act") and x in ab.rows}
            if progs & COUPLING_PROGS:
                return "PR script writes variables its battle routine reads (" + "/".join(sorted(progs & COUPLING_PROGS)) + ")", False
        hybrid = False
        for name in sorted(self.party_scripts.get(e + 1, ())):
            if name in SAFE_SCRIPTS:
                continue
            if name in ENTRANCE_SCRIPTS or name in INTRO_SCRIPTS:
                hybrid = True
                continue
            if name in self.risky:
                return f"battle event {name} uses " + "/".join(self.risky[name]), False
        return None, hybrid


# The seed mod seeds: every monster's turns, counters and death are decided by the seed mod's plugin running the mod's own
# SNES script (the plugin's enemy-AI code, SnesAi.cs). Its PR script is a shim whose rows carry markers the
# plugin answers: LoopAct [MARK_TURN] (the turn: one act, several, or the idle "nothing"),
# CounterAct [MARK_COUNTER] (after a hit), FinalAttackAct [MARK_FINAL] (on death). Confused or berserk,
# the PR's own default: its Battle (FF6 RandMonsterAction acts at random too).
MARK_TURN, MARK_COUNTER, MARK_FINAL = 7680, 7681, 7682
SNES_AI = False       # a seed tool or port.py (profile.snes_ai) turns it on
# a mod whose plugin runs its scripts on the kit's SnesAiHost (PrKit/Ff6): the porter sets these from its
# profile (port.py: snes_ai, snes_ai_rules). Rules: the mod engine's script changes (SnesAiRules, chosen by name);
# status effects: the host's FB 0B/0C/02 (the mod's boss deaths), off for the seed mod until tested there
SNES_AI_RULES = "vanilla"
SNES_AI_STATUS = False
SNES_AI_F5 = True     # F5 (monsters in and out) by the plugin (the plugin's enemy-AI entries code): on once its fights pass in game
SNES_AI_VERSION = 6   # v6: Chadarnook's swap handshake (AI variable 9) after the act, not before it
#                       v5: Nelapa's SNES AI owns its one-shot Doom opening (not PR sc_b_2019)


# what the plugin's interpreter does today (the plugin's enemy-AI code): every attack, target, condition, variable,
# timer reset (FB 00/04), battle line (F3) and animation (FA: the PR's own ability for each, SnesAi.AnimationAbility;
# a sound by snes_ai_data's cues), and on death "everyone leaves like a boss" (F5 op 1/4 on mask FF) or the
# monster's own exit; a monster whose script needs anything else (battle events and formation changes the profile
# doesn't name, commands without an ability, other misc effects) keeps its previous AI until the plugin does it
SNES_AI_MISC = {0x00, 0x04}
# with SNES_AI_STATUS (the mod): the battle's end (02, 09), a status set/cleared on itself (0B/0C), a target
# made invincible / vulnerable (01/05: the SNES's $3A3C zeroes its damage), monsters made targetable /
# untargetable (06/07: $2F46), itself hidden (0D: status 4 bit 5, "removed from battle")
SNES_AI_STATUS_MISC = {0x01, 0x02, 0x05, 0x06, 0x07, 0x09, 0x0B, 0x0C, 0x0D}
PROFILE = None   # the porting profile (port.py): its per-fight AI settings, below
# The seed mod's items and commands (F6 use/throw, F4) as the PR's monster abilities, as Square ported them:
# a thrown weapon is a physical hit with its power (Square's 740-756: Mythril Knife 30 = 740 ... Fuma
# Shuriken 132 = 747; animation by kind), a used item an ability with the item's own effect (Square's
# 760 is Hi-Potion so), Steal 693, Jump 1391 (it lands as 1392), GP Rain 694 (GIL_THROW); Capture
# (steal and hit) has no monster version: Steal. Rows Square has no copy of are made from 7700 on.
ITEM_ABILITY_BASE = 7700
CMD_ABILITY = {0x00: 1, 0x05: 693, 0x06: 693, 0x16: 1391, 0x18: 694}
# The party's commands without a monster version of Square's, by the PR ability they play: a script that uses one gets a
# copy of the row as a monster's (type 3). The profile's snes_ai_commands {command: PR ability} wins (a mod whose command
# casts something else).
PARTY_COMMAND_ABILITY = {0x1A: 18, 0x1B: 19}   # Health, Shock
THROW_EFFECT = {"5": "1169", "3": "1169", "4": "1167", "15": "1170"}   # weapon category -> throw animation
SQUARE_THROWS = range(740, 757)
SQUARE_ITEM_USE = 760


def profile_setting(name, default=None):
    """A per-fight AI setting of the porting profile (a porting profile: snes_ai_events, ...)."""
    v = getattr(PROFILE, name, None) if PROFILE is not None else None
    return default if v is None else v


def command_known(c):
    return c in CMD_ABILITY or c in PARTY_COMMAND_ABILITY or c in profile_setting("snes_ai_commands", {})


def formation_targets(ops):
    """The SNES formations an AI section changes to (F2)."""
    return {args[1] | (args[2] & 0x7F) << 8 for op, args in ops if op == "formation"}


def snes_ai_unsupported(main, counter, events_ok=(), formation_ok=False):
    """The first command the plugin can't run yet in this monster's seed mod's script, or None. events_ok: the
    SNES battle events (F7) the fight takes care of another way (the PR's battle script plays it, or the
    plugin sets the PR monster mode its battle script reads: profile snes_ai_events); formation_ok: a
    formation change (F2) the PR's battle routine makes itself."""
    for section, ops in (("main", main), ("counter", counter)):
        for op, args in ops:
            if op == "event" and args[0] in events_ok:
                continue
            if op == "formation" and formation_ok:
                continue
            if op in ("formation", "event"):
                return f"{section}: {op}"
            if op == "misc" and args[0] not in SNES_AI_MISC | (SNES_AI_STATUS_MISC if SNES_AI_STATUS else set()):
                return f"{section}: misc {args[0]:02x}"
            if op == "command" and any(c != 0xFE and not command_known(c) for c in args):
                return f"{section}: command {' '.join(f'{c:02x}' for c in args)}"
            # "enemies" (F5): the plugin brings members in and out (the plugin's enemy-AI entries code); until that's on,
            # only a death's "everyone dies" runs there
            if op == "enemies" and not SNES_AI_F5:
                _anim, mode, mask = args
                if not (section == "counter" and mode in (1, 4) and mask in (0x00, 0xFF)):
                    return f"{section}: enemies mode {mode} mask {mask:02x}"
    return None


def host_morph_calls(native_calls, script_parties, ai, pr_entrances):
    """Replace a native morph only when the host owns the swap in every use of that battle script."""
    host = set(ai["plugin"]) - set(pr_entrances)
    scripts = ai["scripts"]
    parties = ai["party_members"]
    calls = {}
    for name, callbacks in native_calls.items():
        by_party = {}
        for (enemy, script), party_ids in script_parties.items():
            if script == name:
                for party in party_ids:
                    by_party.setdefault(party, set()).add(enemy - 1)

        def host_owns_morph(party, enemies):
            slots = {slot: member[0] for slot, member in enumerate(parties.get(party, ())) if member}
            hosted = {slot: enemy for slot, enemy in slots.items() if enemy in host}
            morphing = set()
            for self_slot, actor in hosted.items():
                code = scripts.get(actor)
                if not code:
                    continue
                for outgoing, incoming in A.morph_slots(bytes.fromhex(code), self_slot):
                    if outgoing in hosted and incoming in hosted:
                        morphing.update((hosted[outgoing], hosted[incoming]))
            return enemies <= morphing

        if by_party and all(host_owns_morph(party, enemies) for party, enemies in by_party.items()):
            calls[name] = callbacks
    return calls


def resolve_host_morphs(native_calls, script_parties, ai, pr_entrances):
    """Keep native switches and suppress host entries together when a shared form is still native."""
    while True:
        calls = host_morph_calls(native_calls, script_parties, ai, pr_entrances)
        kept = native_calls.keys() - calls.keys()
        native_forms = {enemy - 1 for enemy, name in script_parties if name in kept}
        new_native_forms = (native_forms & set(ai["plugin"])) - pr_entrances
        if not new_native_forms:
            return calls
        # Entry ownership is per monster. Deferring a shared form can invalidate another battle script.
        pr_entrances.update(new_native_forms)


def lines_beside_event(ops, event):
    """(what an AI section says before the battle event in the turn that has it, what it says after it): message numbers."""
    turn, before, after = [], [], []
    for op, args in [*ops, ("end", ())]:
        if op not in ("wait", "endif", "end"):
            turn.append((op, args))
            continue
        at = next((i for i, (o, a) in enumerate(turn) if o == "event" and a[0] == event), None)
        for i, (o, a) in enumerate(turn):
            if at is not None and o == "message":
                (before if i < at else after).append(a[0] | (a[1] << 8 if len(a) > 1 else 0))
        turn = []
    return before, after


def event_lines(monsters, ops, scene, mod_rom, text):
    """What the mod's monsters say around a battle event the PR's script plays, in the places where the script has vanilla's
    monsters say theirs: ({instruction: [line key...]}, [message with no place]). The plugin can't show those itself: the
    scene has the message window. ops: the script's lines (ORIGINS); scene: instruction -> the scene it is in; text: message ->
    line keys."""
    put, homeless = {}, []
    of = lambda o: o.get("origin") or [None]  # noqa: E731
    for m in monsters:
        events = {e for e, mode in profile_setting("snes_ai_events", {}).get(m, {}).items() if mode}
        exits = profile_setting("snes_ai_entry_events", {}).get(m, {})
        own = [o["at"] for o in ops if of(o)[0] == "message" and of(o)[2] == m]
        talk = {e: [o["at"] for o in ops if of(o)[0] == "event" and e in of(o)[1]] for e in events}
        talked = {scene(at[0]) for at in talk.values() if at}
        for e, at in talk.items():
            said = [[], []]
            for section in A.script(mod_rom, m):
                for side, new in zip(said, lines_beside_event(insert_entry_events(section, exits), e)):
                    side += new
            if at:
                here = [i for i in own if scene(i) == scene(at[0])]
                places = [i for i in here if i < at[0]], [i for i in here if i > at[0]]
            else:                                # (an event of the mod's own: the scene none of the others talks in)
                said, places = [said[0] + said[1]], ([i for i in own if scene(i) not in talked],)
            for messages, free in zip(said, places):
                keys = [k for n in messages for k in text(n)]
                if not free:
                    homeless += messages
                elif keys:
                    put.update({i: [k] for i, k in zip(free, keys)})
                    put[free[min(len(free), len(keys)) - 1]] = keys[min(len(free), len(keys)) - 1:]
    return put, homeless


def drop_vanilla_ai_remnants(out_dir, mod_rom, plugin_monsters, host_entrance_calls=None, text=None):
    """In fights whose monsters all run the mod's SNES scripts in the plugin, the PR battle script's copy
    of their vanilla AI (ORIGINS) becomes Nops in the port's copy of the script (the copy an earlier
    step wrote, else vanilla's): a forced act and an AI message line always (the mod's script makes its
    own acts and shows its own lines, but for those around an event the script plays: they take the
    places of vanilla's, event_lines); a battle event's line when a fight monster's vanilla AI calls
    that event and none of the mod's scripts for them does. host_entrance_calls lists native routines
    whose entry/exit behavior the host takes over. Lines of no known origin stay. The copies are
    listed in battle_script/keys/vanilla_ai_remnants.json. Returns log lines."""
    import port_chests
    import pr_script as Sc
    from port_monster_ext import KEPT_ROUTINES      # a boss with vanilla's AI goes on with these
    host_entrance_calls = host_entrance_calls or {}
    plugin_monsters = set(plugin_monsters)
    akeys, keys, out = port_chests.asset_keys(), {}, []
    if os.path.exists(ORIGINS):
        origins = json.load(open(ORIGINS, encoding="utf-8"))
    else:
        origins = {}
        out.append(f"vanilla AI remnants: no {os.path.basename(ORIGINS)} (tools/pr_battle_origins.py): left in")
    for name in sorted(origins.keys() | host_entrance_calls.keys()):
        s = origins.get(name, {"monsters": (), "events": {}, "ops": ()})
        mons = s["monsters"]
        if name in KEPT_ROUTINES or name not in host_entrance_calls and (not mons or not all(m in plugin_monsters for m in mons)):
            continue
        called = set()
        for m in mons:
            main, counter = A.script(mod_rom, m)
            called.update(a[0] for op, a in main + counter if op == "event")
        vanilla_called = {e for es in s["events"].values() for e in es}
        lines, acts, stalls, unknown = set(), set(), [], 0
        if name in host_entrance_calls:
            acts.update(host_entrance_calls[name])
        for o in s["ops"]:
            if "act" in o:
                (stalls.append(o["call"]) if o["act"] in STALLING_ACTS else acts.add(o["call"]))
            elif o["origin"] is None:
                unknown += 1
            elif o["origin"][0] == "message":
                lines.add(o["key"])
            elif set(o["origin"][1]) & vanilla_called and not set(o["origin"][1]) & called:
                lines.add(o["key"])
        if stalls:
            out.append(f"vanilla AI remnant left in {name}: {', '.join(stalls)} (its controller waits for the act)")
        if not lines and not acts:
            continue
        f = os.path.join(BATTLE_SCRIPTS, name + ".json")
        mine = os.path.join(out_dir, os.path.relpath(f, P.VANILLA))
        sc = Sc.load_path(mine if os.path.exists(mine) else f)
        ms, n = sc["Mnemonics"], 0

        def nop(i):
            x = Sc.op("Nop", label=ms[i]["label"], kind=ms[i].get("type", 1))
            x["comment"] = REMNANT
            ms[i] = x

        def sv0(m):
            return (m["operands"].get("sValues") or [""])[0]
        said_at = {o["at"]: o["key"] for o in s["ops"] if "key" in o}
        put, homeless = event_lines(mons, s["ops"], lambda i: max((k for k, m in enumerate(ms[:i]) if m["label"]), default=0),
                                    mod_rom, text) if text else ({}, [])
        for i in [i for i in put if sv0(ms[i]) != said_at[i]]:       # (an earlier step's own line there)
            homeless.append(sv0(ms[i]))
            del put[i]
        for i, own in put.items():
            ms[i]["operands"]["sValues"][0] = own[0]
            n += 1
            if own[1:]:
                more = []
                for k in own:
                    more.append(copy.deepcopy(ms[i]))
                    more[-1]["label"], more[-1]["operands"]["sValues"][0] = "", k
                at = Sc.append(sc, f"said_{i}", [*more, Sc.op("Jump", i=[i])])
                ms[i] = Sc.op("Jump", i=[at], label=ms[i]["label"], kind=ms[i].get("type", 1))
        # the scenes: labelled blocks with lines, all of them going
        starts = [i for i, m in enumerate(ms) if m["label"]] + [len(ms)]
        scenes = []
        for a, b in zip(starts, starts[1:]):
            said = {sv0(m) for m in ms[a:b] if m["mnemonic"] == "Msg" and sv0(m).startswith("E")}
            if said and said <= lines:
                scenes.append((a, b))
        kept_calls = GENERIC_SYSCALLS | set(stalls)   # a stalling act stays even inside a dropped scene
        for a, b in scenes:
            for i in range(a + 1, b):
                m = ms[i]
                if m["mnemonic"] in SCENE_OPS and not (m["mnemonic"] == "SysCall" and sv0(m) in kept_calls):
                    nop(i)
                    n += 1
        for i, m in enumerate(ms):
            if m["mnemonic"] == "Msg" and sv0(m) in lines or m["mnemonic"] == "SysCall" and sv0(m) in acts:
                nop(i)
                n += 1
        # every line of the script gone and its per-turn dispatcher (EventMain) only there to start those
        # scenes (each of its jumps out lands on a dropped scene): it returns at once, so what decided to
        # start them (e.g. a check that forces a replay and clears queued acts) goes too. A dispatcher that
        # runs a routine of its own and starts no scene (an entrance check) stays.
        said_all = {o["key"] for o in s["ops"] if "key" in o}
        main = [i for i, m in enumerate(ms) if m["label"] == "EventMain"]

        def jumps_out(at):
            end = next((i for i in range(at, len(ms)) if ms[i]["mnemonic"] == "Return"), len(ms))
            out_ = set()
            for m in ms[at:end]:
                iv = list(m["operands"].get("iValues") or []) + [0, 0, 0]
                t = iv[2] if m["mnemonic"] == "Branch" else iv[0] if m["mnemonic"] in ("Jump", "Call") else None
                if t is not None and not at <= t <= end:
                    out_.add(t)
            return out_
        dropped = {a for a, _ in scenes}

        def only_starts_scenes(at, seen):
            """Every jump out of the block at `at` lands on a dropped scene, or on a block without lines
            of its own that itself only starts dropped scenes (a forced replay of one)."""
            seen.add(at)
            out_ = jumps_out(at)
            return bool(out_) and all(t in dropped or t not in seen and only_starts_scenes(t, seen) for t in out_)
        if said_all and said_all <= lines and main and ms[main[0]]["mnemonic"] != "Return" and \
                only_starts_scenes(main[0], set()):
            ret = Sc.op("Return", label=ms[main[0]]["label"], kind=ms[main[0]].get("type", 1))
            ret["comment"] = REMNANT
            ms[main[0]] = ret   # the label's own Nop: every jump to it now returns (no index moves)
            n += 1
        if n == 0 and not any(m.get("comment") == REMNANT for m in ms):
            continue   # an earlier step already removed them (its own keys list the script)
        Sc.save_path(sc, out_dir, f)
        rel = os.path.relpath(f, P.VANILLA).replace("\\", "/")
        group, value = rel.split("/", 1)
        value = os.path.splitext(value)[0]
        k = akeys.get((group, value))
        assert k, f"{rel}: no asset key"
        keys.setdefault(group, {})[k] = value
        actors = f" (SNES {', '.join(map(str, mons))})" if mons else ""
        out.append(f"vanilla AI remnants dropped from {name}{actors}: {len(lines)} lines, "
                   f"{len(scenes)} scenes, acts {sorted(acts) or 'none'}" +
                   (f"; the mod's in their place: {', '.join(k for own in put.values() for k in own)}" if put else "") +
                   (f"; no place for {homeless}" if homeless else "") +
                   (f"; {unknown} lines of unknown origin kept" if unknown else ""))
    for group, kv in keys.items():
        kdir = os.path.join(out_dir, group, "keys")
        os.makedirs(kdir, exist_ok=True)
        with open(os.path.join(kdir, "vanilla_ai_remnants.json"), "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)
    return out


def own_low_hp(van, mod, mo, plugin_monsters, bosses):
    """The porter keeps the PR's HP for a mod's 1-HP monster (port.py: a placeholder's death ends or
    breaks the PR's fight, e.g. the PR AI's erase-all final attack). That reason goes away where the
    plugin runs the monster's own SNES script (its death, invincibility and counters are the script's)
    and none of its fights has a PR battle routine that tracks monsters (a risky script other than
    SAFE_SCRIPTS: entrances, form switches, HP checks). Those get the mod's HP back, e.g. a story
    monster whose 1 HP is how its fight ends. Returns the SNES ids changed."""
    import ff6snes as S
    out = []
    plugin_monsters = set(plugin_monsters)
    for ev, eb in zip(S.enemies(van), S.enemies(mod)):
        if ev.id not in plugin_monsters or not (1 == eb.hp < ev.hp) or S.blank_enemy(mod, ev.id):
            continue
        scripts = bosses.party_scripts.get(ev.id + 1, set())
        if any(s in bosses.risky and s not in SAFE_SCRIPTS or s in ENTRANCE_SCRIPTS or s in INTRO_SCRIPTS
               for s in scripts):
            continue
        row = mo[ev.id + 1]
        if str(row["hp"]) != str(eb.hp):
            row["hp"] = str(eb.hp)
            out.append(ev.id)
    return out


def shim_script(battle):
    """The PR's layout (sc_ai_17D_UltimaBuster): FinalAttackAct before SyncAI so a death runs whatever
    branch the pass took; SyncAI, Blank, ExecMsg so lines riding on an act get shown (a pass with a
    line set and no ExecMsg spins for good); counters before the confusion branch (SNES counters run
    while confused, only their "if dead"/"if always" blocks); the turn's row in the table."""
    m = AC.mn
    return [m("Nop", label="Main", pad=False),
            m("FinalAttackAct", [MARK_FINAL], [100], pad=False),
            m("SyncAI"), m("Blank"),
            m("ExecMsg", [1], [1]),  # ViewMes passes this row to Msg, which reads a second integer
            m("CounterAct", [MARK_COUNTER], [100], pad=False),
            m("IsMyCondition", [AC.CONFUSE, 11]),
            m("StartTable"),
            m("LoopAct", [MARK_TURN], [1], pad=False),
            m("EndTable"), m("JumpBattleAI"),
            m("Nop", label="confused", pad=False), m("StartTable"),
            m("Act", [battle], [100], pad=False),
            m("EndTable"), m("JumpBattleAI"),
            m("Nop", label="EndBattle", pad=False), m("Exit")]


def native_reaction_shim(doc, first_turn, turn_count):
    """Run the SNES turn while keeping a native encounter's reaction and continuation rows."""
    import copy
    ops = copy.deepcopy(doc["Mnemonics"])
    end = first_turn + turn_count
    turns = ops[first_turn:end]
    if len(turns) != turn_count or any(row["mnemonic"] != "Act" or row["label"] for row in turns):
        raise ValueError("Expected consecutive unlabeled native Act rows")
    ops[first_turn:end] = [AC.mn("LoopAct", [MARK_TURN], [1], pad=False)] + [
        AC.mn("Nop", pad=False) for _ in turns[1:]
    ]
    return ops


def native_final_shim(doc):
    """Run the source death counter before the native AI's regular turn loop."""
    import copy
    ops = copy.deepcopy(doc["Mnemonics"])
    if ops[0]["mnemonic"] != "Nop":
        raise ValueError("Expected a native AI entry label before the turn loop")
    ops[0] = AC.mn("FinalAttackAct", [MARK_FINAL], [100], label=ops[0]["label"], pad=False)
    return ops


def party_resolver(tables, cap=12):
    """SNES formation f -> the PR party ids that battle can be: f + 1 (the PR numbers parties
    from 1: 255 of vanilla's formations match that way), the parties port_encounters made for a
    the mod's formation (NEW_PARTY_BASE + f, and one per further place's look: port_encounters.party_ids),
    and the PR's own copies of party f + 1 (ids past the SNES range with the same monsters:
    Chaser's 123 has 3088)."""
    import port_encounters as E
    import prdata as P
    vmp = P.Table("monster_party")
    mp = tables.get("monster_party") or vmp

    def members(row):
        return tuple(sorted(int(row[f"monster{k}"]) for k in range(1, 13) if row.get(f"monster{k}", "0") not in ("0", "")))

    copies = {}
    for pid, row in vmp.rows.items():
        if pid > 576:
            copies.setdefault(members(row), []).append(pid)

    def parties(f):
        out = []
        if f + 1 in mp.rows:
            out.append(f + 1)
            out += copies.get(members(vmp[f + 1]), []) if f + 1 in vmp.rows else []
        out += E.party_ids(f, mp.rows)
        return sorted(set(out))[:cap]
    return parties


def formation_slots(rom):
    """SNES enemy id -> {slot: {enemy ids}} over every formation it appears in."""
    import port_encounters as E
    out = {}
    for f in range(576):
        raw = rom.data[E.FORMATIONS + 15 * f:E.FORMATIONS + 15 * f + 15]
        here = {s: raw[2 + s] | ((raw[14] >> s & 1) << 8) for s in range(6) if raw[1] >> s & 1}
        for m in set(here.values()):
            slots = out.setdefault(m, {})
            for s, x in here.items():
                slots.setdefault(s, set()).add(x)
    return out


def battle_ability(ab, doc):
    """The monster's own "Battle" ability (attack animation) in its vanilla PR script."""
    if not doc:
        return 1
    counts = Counter()
    for m in doc["Mnemonics"]:
        if m["mnemonic"] in ("Act", "LoopAct", "CounterAct"):
            for x in m["operands"]["iValues"]:
                if x in ab.rows and ab[x]["type_id"] == "4":
                    counts[x] += 1
    return counts.most_common(1)[0][0] if counts else 1


def ability_names(ab):
    """PR ability -> its name's key, for the ones that have one."""
    return {int(r["type_value"]): r["mes_id_name"] for r in P.Table("content").rows.values()
            if r["type_id"] == "4" and r["mes_id_name"] not in ("", "None") and int(r["type_value"]) in ab.rows}


def kept_numbers(van, mod, ab, vmo, scripts, compiled, slots):
    """Every monster whose AI the mod changed and the port kept the PR's for: (SNES id, its script with the mod's
    numbers (ai_kept), what has no place in it)."""
    import ai_kept
    import ff6snes as _S
    import idmap as M
    names = ability_names(ab)
    alike = {}
    for i, n in names.items():
        alike.setdefault(n, []).append(i)
    for e in range(384):
        old, new = A.script(van, e), A.script(mod, e)
        if e in compiled or old == new or _S.blank_enemy(mod, e):
            continue
        sid = int(vmo[e + 1]["script_id"])
        doc = ai_corpus.load_pr(scripts[sid]["script_name"]) if sid in scripts.rows else None
        if doc is None:
            continue
        battle = battle_ability(ab, doc)
        before = AC.Context(e, battle, port_specials.special_of(van, van, e, battle), slots.get(e, {}))
        after = AC.Context(e, battle, port_specials.special_of(van, mod, e, battle), slots.get(e, {}))

        def attack(mods, a):
            if mods:
                return [after.ability(a)]
            if a >= 0xEE:
                return [before.ability(a)]
            i = M.spell(a)
            if i is None or i not in ab.rows:
                return []
            # ...and the PR's copies of it, but for those that also keep the fight's count (a variable)
            return [i] + [x for x in alike.get(names.get(i), ())
                          if x != i and ab[x]["process_prog"] == ab[i]["process_prog"]]
        rows, notes = ai_kept.rewrite(doc, old, new, attack)
        if rows != doc["Mnemonics"]:
            yield e, dict(doc, Mnemonics=rows), notes


def port(van, mod, tables, out_dir, log, battle_messages=False):
    """battle_messages: compiled scripts show the mod's monster battle lines (battle_text);
    the lines they use are left in port.battle_texts {story_mes key: text}."""
    ab = P.Table("ability")
    mo = tables.setdefault("monster", P.Table("monster"))
    scripts = tables.setdefault("monster_ai_script", P.Table("monster_ai_script"))
    vmo = P.Table("monster")
    changed = {"monster": set(), "monster_ai_script": set()}
    stats, reasons = Counter(), Counter()
    bosses = BossPolicy()
    boss_kept, boss_tests = {}, []
    keys, values = [], []
    dest_dir = os.path.join(out_dir, "monster_ai", *AI_PATH.split("/"))
    os.makedirs(dest_dir, exist_ok=True)

    # pass 1: compile everything that can be
    slots = formation_slots(mod)
    formation_parties = party_resolver(tables)
    import battle_text
    # a profile with its own battle text table (the ROM-hack mod: its own battle-messages class and message keys) says so with
    # battle_lines(rom); every other mod reads the vanilla table's place (battle_text.Messages, the mod's own battle-text keys)
    make_lines = profile_setting("battle_lines")
    battle_lines = (make_lines(mod) if make_lines else battle_text.Messages(mod)) if battle_messages else None
    compiled = {}  # SNES id -> (mnemonics, ctx)
    is_boss = {e: vmo[e + 1]["boss"] != "0" for e in range(384)}
    import ff6snes as _S
    if AC.scaled_tiers():
        # The seed mod's ability scaling: a row per placeholder the compiled scripts cast (ai_compile
        # SCALED_BASE + k), a copy of a spell of its category; the seed mod's plugin swaps in the spell
        # the seed mod would cast (the plugin's ability-scaling code). No name rows: the act shows the swapped spell's.
        abt = tables.setdefault("ability", P.Table("ability"))
        changed["ability"] = set()
        for k in range(AC.SCALED_COUNT):
            aid, src = AC.SCALED_BASE + k, AC.scaled_stand_in(k)
            if aid in ab.rows:
                raise ValueError(f"ability scaling placeholder {aid} would overwrite an ability")
            row = dict(abt[src], id=str(aid), sort_id=str(aid))
            if abt.rows.get(aid) != row:
                abt.rows[aid] = row
                changed["ability"].add(aid)
    if SNES_AI:
        abt = tables.setdefault("ability", P.Table("ability"))
        changed.setdefault("ability", set())
        for aid in (MARK_TURN, MARK_COUNTER, MARK_FINAL):
            if aid in ab.rows:
                raise ValueError(f"AI marker {aid} would overwrite an ability")
            row = dict(abt[AC.NOTHING], id=str(aid), sort_id=str(aid))
            if abt.rows.get(aid) != row:
                abt.rows[aid] = row
                changed["ability"].add(aid)
        # The monster item abilities share this range with the monster special copies.
        port.item_abilities = item_abilities(mod, abt, tables, changed["ability"], taken=set(port_specials.plan(van, mod)[1]))
    shimmed = set()   # monsters whose turns the plugin runs (their PR script is the shim)
    # SNES events the plugin answers with a PR monster mode (or nothing: the PR's battle script plays them)
    event_modes = profile_setting("snes_ai_events", {}) if SNES_AI_STATUS else {}
    pr_entrances = set()   # on the plugin, its F5 entries left to the fight's PR battle routine
    # vanilla parties port_events replaced with the mod's line-up (its 7000 + party): not fought any more
    mpt0 = tables.get("monster_party")
    followups = profile_setting("snes_ai_followups", ())
    changing = {enemy for row in followups for enemy in row["monsters"]}
    native_turns = {enemy for row in followups if row.get("native_turns") for enemy in row["monsters"]}
    if SNES_AI:
        changed["monster_party"] = new_fights(van, mod, tables, log)
    replaced = {p for p in bosses.parties_all() if mpt0 is not None and 7000 + p in mpt0.rows}
    if SNES_AI:
        taken = replace_fights(out_dir, log)   # story fights a new fight took over (Ultros, Wrexsoul)
        replaced |= taken
        bosses.drop_parties(taken)
    if SNES_AI and mpt0 is not None:
        bosses.add_event_parties(mpt0)
        own = bosses.add_own_parties(mpt0)
        if own:
            log(f"  monsters only the mod's own formations field: SNES {', '.join(map(str, own))}")
    native_reactions = profile_setting("snes_ai_native_reactions", {})
    for e in range(384):
        vmain, vcounter = A.script(van, e)
        bmain, bcounter = A.script(mod, e)
        if SNES_AI and _S.blank_enemy(mod, e) and not _S.blank_enemy(van, e):
            stats["slot BNW emptied (kept PR script)"] += 1   # the PR's own fights still field the vanilla monster
            continue
        if SNES_AI:
            # every monster runs its seed mod's script in the plugin, but bosses whose PR battle events need
            # the PR's own AI (modes, variables they read, other fights' entrances) keep it for now
            sid = int(vmo[e + 1]["script_id"])
            vname = scripts[sid]["script_name"] if sid in scripts.rows else None
            vdoc = ai_corpus.load_pr(vname) if vname else None
            if is_boss[e]:
                why = bosses.snes_reason(e, vdoc, replaced) if SNES_AI_STATUS else bosses.reason(e, vdoc, ab)[0]
                if why:
                    boss_kept[e] = why
                    continue
            # any monster (bosses checked above): a party whose PR battle routine decides who is on screen
            # (ENTRANCE_SCRIPTS: Chadarnook's sc_b_2016 switches its forms by NoSelectChad, Hidon's ghosts,
            # Air Force's bays...) keeps its earlier AI: the seed mod's F5 would fight that routine
            # SNES battle events (F7) the fight handles another way: the PR's battle script plays the
            # intro (INTRO_SCRIPTS), or the plugin sets the PR mode a battle script reads (profile)
            events_ok = set(event_modes.get(e, {}))
            events_ok.update(n for s in bosses.party_scripts.get(e + 1, ()) for n in INTRO_SCRIPTS.get(s, ()))
            why = snes_ai_unsupported(bmain, bcounter, events_ok, e in profile_setting("snes_ai_formation_changes", {})
                                      or e in profile_setting("snes_ai_formation_deaths", ()) or e in changing
                                      or mpt0 is not None and routable(mod, bmain + bcounter, mpt0.rows))
            moves = any(op == "enemies" and not (args[1] in (1, 5) and args[2] == 0xFF)
                        for op, args in list(bmain) + list(bcounter))   # F5 other than "everyone dies"
            if why is None and moves:
                for name in sorted(bosses.party_scripts.get(e + 1, ())):
                    if SNES_AI_STATUS and (name in READ_ONLY_ROUTINES or name in bosses.native_morph_calls):
                        continue
                    if name in ENTRANCE_SCRIPTS or name in bosses.adding:
                        if SNES_AI_STATUS:
                            # The mod: its script runs in the plugin all the same, its own bring-ins and hides
                            # left to the PR routine (as the compiled hybrids did: pr_entrances)
                            pr_entrances.add(e)
                        else:
                            why = f"battle event {name} decides who is on screen"
                        break
            if why is None:
                ctx = AC.Context(e, battle_ability(ab, vdoc), None)
                if e in native_turns:
                    ops = native_final_shim(vdoc)
                elif e in native_reactions:
                    ops = native_reaction_shim(vdoc, *native_reactions[e])
                else:
                    ops = shim_script(ctx.battle)
                compiled[e] = (ops, ctx)
                shimmed.add(e)
                stats["own script in the plugin"] += 1
                continue
            reasons[f"plugin can't yet: {why}"] += 1   # its previous AI (compiled, or the PR's own)
        if (vmain, vcounter) == (bmain, bcounter):
            stats["unchanged"] += 1
            continue
        if _S.blank_enemy(mod, e) and not _S.blank_enemy(van, e):
            stats["slot BNW emptied (kept PR script)"] += 1
            continue
        sid = int(vmo[e + 1]["script_id"])
        vname = scripts[sid]["script_name"] if sid in scripts.rows else None
        vdoc = ai_corpus.load_pr(vname) if vname else None
        hybrid = False
        if is_boss[e]:
            why, hybrid = bosses.reason(e, vdoc, ab)
            if why:
                boss_kept[e] = why
                continue
        battle = battle_ability(ab, vdoc)
        special = port_specials.special_of(van, mod, e, battle)   # its own special (a copy where the mod changed a shared one)
        ctx = AC.Context(e, battle, special, slots.get(e, {}), pr_entrances=hybrid)
        ctx.pr_events = {n for s in bosses.party_scripts.get(e + 1, ()) for n in INTRO_SCRIPTS.get(s, ())}
        ctx.formation_parties = formation_parties
        ctx.message_keys = battle_lines
        try:
            compiled[e] = (AC.compile_script(ctx, bmain, bcounter), ctx)
        except AC.Unsupported as ex:
            if is_boss[e]:
                boss_kept[e] = f"uses {ex}"
            else:
                stats["unsupported (kept PR script)"] += 1
                reasons[str(ex)] += 1

    # a boss only ever brought in by another fight (Chupon by Ultros) runs its mod script only when that
    # fight's monster does (else the PR's AI brings in its own)
    for e, by in profile_setting("snes_ai_brought_in", {}).items():
        if SNES_AI and e in shimmed and by not in shimmed:
            shimmed.discard(e)
            compiled.pop(e, None)
            stats["own script in the plugin"] -= 1
            boss_kept[e] = f"brought in by monster {by}, which keeps its earlier AI"

    # pass 2: a multi-part boss fight switches to the mod's AI only as a whole
    changed_bosses = {e for e in range(384) if is_boss[e] and A.script(van, e) != A.script(mod, e)}
    while True:
        dropped = False
        for e in [e for e in compiled if is_boss[e]]:
            mates = {m - 1 for p in bosses.parties.get(e + 1, []) if not (SNES_AI and p in replaced)
                     for m in bosses.party_members(p)} - {e}
            blocking = sorted(m for m in mates if (is_boss.get(m) if SNES_AI else m in changed_bosses) and m not in compiled)
            if blocking:
                del compiled[e]
                boss_kept[e] = f"shares a fight with boss(es) {blocking} that keep the PR script"
                dropped = True
        if not dropped:
            break

    # pass 3: write
    for e in sorted(compiled):
        mnemonics, ctx = compiled[e]
        row = mo[e + 1]
        name = f"sc_ai_{P.file_tag()}_{e:03d}"   # the live slots the seed mod's folder ships (its live AI file list): shims too
        doc = {"SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": 0, "KeepBadStatusVisual": 0, "RidingVehicle": 0},
               "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(mnemonics)}],
               "ScriptLocal": [], "ScriptLocalValue": [], "Mnemonics": mnemonics, "Animations": [],
               "Name": name + ".json", "Title": {"main": "", "sub": ""}}
        with open(os.path.join(dest_dir, name + ".json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))   # dumps: the C encoder
        new_sid = 3000 + e
        scripts.rows[new_sid] = {"id": str(new_sid), "script_name": name}
        changed["monster_ai_script"].add(new_sid)
        if row["script_id"] != str(new_sid):
            row["script_id"] = str(new_sid)
            changed["monster"].add(e + 1)
        keys.append(name)
        values.append(f"{AI_PATH}/{name}")
        stats["compiled"] += 1
        stats["branches skipped"] += ctx.skipped
        if is_boss[e]:
            stats["bosses compiled"] += 1
            # a boss only brought in by another fight (Chupon) starts with its bringer's fight
            by = profile_setting("snes_ai_brought_in", {}).get(e)
            parties = bosses.parties.get(e + 1) or (bosses.parties.get(by + 1, []) if by is not None else [])
            boss_tests.append({"snes_id": e, "parties": parties, "hybrid": ctx.pr_entrances})
            if ctx.pr_entrances:
                stats["bosses compiled as hybrids"] += 1
    stats["boss (kept PR script)"] = len(boss_kept)

    # pass 4: the scripts kept above, with the mod's own numbers (spells, HP limits, timers) in their rows
    for e, doc, notes in kept_numbers(van, mod, ab, vmo, scripts, compiled, slots):
        name, new_sid = f"sc_ai_{P.file_tag()}_{e:03d}", 3000 + e
        doc["Name"] = name + ".json"
        with open(os.path.join(dest_dir, name + ".json"), "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        scripts.rows[new_sid] = {"id": str(new_sid), "script_name": name}
        changed["monster_ai_script"].add(new_sid)
        was = vmo[e + 1]["script_id"]
        # the monster and the game's own copies of it (ids past 384, the same name)
        for i in [e + 1] + [i for i, row in vmo.rows.items() if i > 384 and row["script_id"] == was
                            and row["mes_id_name"] == vmo[e + 1]["mes_id_name"]]:
            if i in mo.rows and mo[i]["script_id"] == was:
                mo[i]["script_id"] = str(new_sid)
                changed["monster"].add(i)
        keys.append(name)
        values.append(f"{AI_PATH}/{name}")
        stats["kept PR script, the mod's numbers"] += 1
        for line in notes:
            log(f"  monster {e}'s kept script: {line}")
    # the PR's own copies of a monster (ids past 384, the original's name: Chaser's 551 in party 124)
    # that a formation's battles field: the original's shim, so the plugin runs its seed mod's script
    copies = {}
    if SNES_AI:
        import re
        in_battles = set()
        mpt = tables.get("monster_party") or vmp_table()
        for f in range(576):
            for p in formation_parties(f):
                row = mpt.rows.get(p)
                if row:
                    in_battles.update(int(row[f"monster{k}"]) for k in range(1, 10) if row.get(f"monster{k}", "0") not in ("0", ""))
        # ...and the Coliseum's copies (profile snes_ai_coliseum_copies: the PR's ids for them, 500-611 in
        # vanilla): the SNES Coliseum runs the monster's own script, the PR gives each copy its own
        lo, hi = profile_setting("snes_ai_coliseum_copies", (0, -1))
        in_battles.update(range(lo, hi + 1))
        for c in sorted(x for x in in_battles if x > 384 and x in mo.rows):
            m = re.fullmatch(r"MSG_MON_NAME_(\d+)", mo[c]["mes_id_name"])
            e = int(m.group(1)) - 1 if m else -1
            if e in shimmed and e in compiled:
                copies[c] = e
                if mo[c]["script_id"] != mo[e + 1]["script_id"]:
                    mo[c]["script_id"] = mo[e + 1]["script_id"]
                    changed["monster"].add(c)
        if hi >= lo:
            col = [c for c in copies if lo <= c <= hi]
            log(f"  Coliseum copies on their regular's script: {len(col)} of {sum(1 for c in range(lo, hi + 1) if c in mo.rows)} "
                f"(the rest: a regular kept on the PR's AI, or no regular by name)")
    # every monster's SNES AI for the plugin's interpreter (the kit's SnesAiHost: the seed mod's seeds, the mod's
    # data file), which runs the mod's own scripts the way the SNES runs them (2026-11-12:
    # "make all enemies/bosses behave like the SNES"; 2026-11-19: the mod's too)
    sa = None
    if SNES_AI:
        sa = snes_ai_data(van, mod, ab, vmo, scripts, tables.get("monster_party"), formation_parties, battle_lines)
    ours = battle_lines.texts if battle_lines else {}   # the mod's own lines (its battle-text keys)
    used = set(k for ks in (sa["message_keys"].values() if sa else []) for k in ks if k in ours)
    for e in compiled:
        for m in compiled[e][0]:
            used.update(x for x in m["operands"].get("sValues", []) if x in ours)
    port.battle_texts = {k: v for k, v in (battle_lines.texts.items() if battle_lines else []) if k in used}
    stats["battle lines"] = len(port.battle_texts)
    os.makedirs(os.path.join(out_dir, "monster_ai", "keys"), exist_ok=True)
    with open(os.path.join(out_dir, "monster_ai", "keys", f"{P.file_tag()}_ai.json"), "w", encoding="utf-8") as f:
        json.dump({"keys": keys, "values": values}, f, indent=1)
    log(f"monster AI: {dict(stats)}; unsupported: {dict(reasons)}")
    log(f"  bosses compiled: {[(t['snes_id'], t['parties']) for t in boss_tests]}")
    for e, why in sorted(boss_kept.items()):
        log(f"  boss {e} kept PR script: {why}")
    port.boss_tests = boss_tests
    # The mod's story fights the PR has no event for (Kaiser, Kefka at the Sealed Gate): started from the PR's
    # own map scripts, by the mod's own step (their parties are new_fights')
    if SNES_AI and PROFILE is not None:
        for name, ids in PROFILE.boss_event_port(out_dir, tables, log, mod.data).items():
            changed.setdefault(name, set()).update(ids)
    if sa is None:
        sa = snes_ai_data(van, mod, ab, vmo, scripts, tables.get("monster_party"), formation_parties)
    if followups:
        sa["formation_changes"] = {row["formation"]: {row["followup_formation"]: row["followup_party"]} for row in followups}
        sa["formation_final_only"] = sorted(native_turns)
    if SNES_AI:
        formation_routes(mod, sa, sorted(e for e in shimmed if e in compiled))
        for row in followups:
            if "battle_script" in row:
                party = row["party"]
                mpt0[party]["script_name"] = str(row["battle_script"])
                changed.setdefault("monster_party", set()).add(party)
    port.snes_ai = sa
    # The mod's encounter types (front/back/pincer/side) per party, from the same party -> formation map
    # the plugin's FC 1B reads (port_encounters.port_encounter_types)
    if profile_setting("encounter_types", False) and tables.get("monster_party") is not None:
        import port_encounters
        changed.setdefault("monster_party", set()).update(
            port_encounters.port_encounter_types(van, mod, tables["monster_party"], sa["formations"], log))
    sa["plugin"] = sorted(e for e in shimmed if e in compiled)
    entrance_calls = resolve_host_morphs(bosses.native_morph_calls, bosses.script_parties, sa, pr_entrances)
    for line in drop_vanilla_ai_remnants(out_dir, mod, sa["plugin"], entrance_calls, battle_lines):
        log("  " + line)
    own_hp = own_low_hp(van, mod, mo, sa["plugin"], bosses)
    changed["monster"].update(e + 1 for e in own_hp)
    if own_hp:
        log(f"  1-HP monsters on their SNES scripts keep the mod's HP: SNES {', '.join(map(str, own_hp))}")
    if pr_entrances:
        sa["pr_entrances"] = sorted(e for e in pr_entrances if e in shimmed)
    sa.update(getattr(port, "item_abilities", {}))
    sa["copies"] = copies
    log(f"  SNES AI for the plugin: {len(sa['scripts'])} scripts, {len(sa['message_keys'])} battle lines as the PR's text, "
        f"{len(sa['messages'])} of our own" + (f", no line for messages {sa['unmapped_messages']}" if sa['unmapped_messages'] else ""))
    return changed


def item_abilities(mod, abt, tables, changed, taken=()):
    """{"item_use": {SNES item: ability}, "throws": {SNES item: ability}, "commands": {command: ability}}
    for every item the seed mod's scripts use or throw (F6 00/01 i1 i2): Square's monster ability where it made one
    (by the weapon's power, the item's effect), else a row of our own from ITEM_ABILITY_BASE up."""
    import idmap as M
    used, thrown, commands = set(), set(), set()
    for e in monster_ids():
        main, counter = A.script(mod, e)
        for op, args in list(main) + list(counter):
            if op == "item":
                (thrown if args[0] else used).update(i for i in args[1:3] if i != 0xFE)
            elif op == "command":
                commands.update(args)
    content = tables.get("content") or P.Table("content")
    items = tables.get("item") or P.Table("item")
    weapons = tables.get("weapon") or P.Table("weapon")
    out = {"item_use": {}, "throws": {}, "commands": dict(CMD_ABILITY)}
    next_id = ITEM_ABILITY_BASE

    def new_row(base, **cols):
        nonlocal next_id
        # Earlier porters also add rows here, including copies for weapon spell procs.
        while next_id in taken or next_id in abt.rows:
            next_id += 1
        aid = next_id
        next_id += 1
        abt.rows[aid] = dict(abt[base], id=str(aid), sort_id=str(aid), **cols)
        changed.add(aid)
        return aid
    for i in sorted(thrown):
        c = content.rows.get(M.item_content(i))
        w = weapons.rows.get(int(c["type_value"])) if c and c["type_id"] == "2" else None
        if not w:
            continue
        effect = THROW_EFFECT.get(w["category_type"], "1169")
        same = [a for a in SQUARE_THROWS if abt[a]["standard_value"] == w["attack"]]   # Square's powers are all different
        out["throws"][i] = same[0] if same else new_row(SQUARE_THROWS[0], standard_value=w["attack"], battle_effect_asset_id=effect)
    for i in sorted(used):
        cols = item_use_cols(i, tables)
        if cols is None:
            continue
        sq = abt[SQUARE_ITEM_USE]
        out["item_use"][i] = SQUARE_ITEM_USE if all(sq[k] == v for k, v in cols.items()) else new_row(SQUARE_ITEM_USE, **cols)
    out["commands"].update(profile_setting("snes_ai_commands", {}))
    for c in sorted(commands & PARTY_COMMAND_ABILITY.keys() - out["commands"].keys()):
        out["commands"][c] = new_row(PARTY_COMMAND_ABILITY[c], type_id="3")
    return out


def monster_ids():
    """Every monster with a script to read: the SNES's 384, and a mod's past them once port_monster_ext has numbered them."""
    import idmap as M
    return [*range(384), *sorted(M.MONSTER_EXT)]


def item_use_cols(i, tables):
    """The columns an ability for SNES item i takes from the item's PR row (None: no such consumable)."""
    import idmap as M
    content = tables.get("content") or P.Table("content")
    items = tables.get("item") or P.Table("item")
    c = content.rows.get(M.item_content(i))
    it = items.rows.get(int(c["type_value"])) if c and c["type_id"] == "1" else None
    if not it:
        return None
    return dict(system_id=it["system_id"], standard_value=it["standard_value"], battle_effect_asset_id=it["battle_effect_asset_id"],
                battle_function_group_id=it["battle_function_group_id"], condition_group_id=it["condition_group_id"],
                attribute_id=it["attribute_id"], accuracy_rate=it["accuracy_rate"], invalid_reflection=it["invalid_reflection"])


def refresh_item_abilities(tables, log):
    """The monsters' item abilities again, from the item rows as the port left them: item_abilities runs in port()
    before port.port_item_effects rewrites a mod's repurposed consumables (it stays last: its groups take the highest
    ids), so the mod's Slim Jim (Smoke Bomb's row) was copied as Smoke Bomb and Dadaluma's "speed up" ran him out of
    the battle (the user, 2026-11-28). Rows keep their ids (the plugin's data holds them); an item that now differs
    from Square's item-use row gets one of its own after the others. {"ability": changed ids}."""
    ia = getattr(port, "item_abilities", None)
    if not ia or not ia.get("item_use"):
        return {}
    abt = tables["ability"]
    ch = set()
    for i, aid in sorted(ia["item_use"].items()):
        cols = item_use_cols(i, tables)
        if cols is None:
            continue
        if aid == SQUARE_ITEM_USE:
            if all(abt[SQUARE_ITEM_USE][k] == v for k, v in cols.items()):
                continue
            aid = max(abt.rows) + 1   # the port's last stage that adds abilities: nothing after it takes ids
            abt.rows[aid] = dict(abt[SQUARE_ITEM_USE], id=str(aid), sort_id=str(aid))
            ia["item_use"][i] = aid
            ch.add(aid)
        row = abt.rows[aid]
        diff = {k: v for k, v in cols.items() if row[k] != v}
        if diff:
            row.update(diff)
            ch.add(aid)
            log(f"monster item use: SNES item {i:02x} -> ability {aid} redone from the item's final row ({diff})")
    return {"ability": ch} if ch else {}


def vmp_table():
    import prdata as P
    return P.Table("monster_party")


def stale_formations(rom, mp, formations, resolver=None):
    """Re-point, in place, each party whose formation (vanilla's number, from idmap) doesn't hold its monsters in
    the mod's ROM: a mod that renumbered its formations fights the party under another number, and the slots,
    shown-at-start mask and FC 1B checks must come from that one (a mod's box Whelk is its formation 372, while
    its 433, vanilla's number for that fight, is another fight: no slots were made, the shell's "hide slot 2"
    hid the shell itself). The new formation: the one formation, among those whose battles use the party
    (resolver), that holds its monsters; else the one formation holding exactly its monsters (the same kinds,
    if no count matches). Unresolved
    parties keep theirs. -> {party: new formation}."""
    import port_encounters as E
    from collections import defaultdict
    ids_of = {}

    def ids(f):
        if f not in ids_of:
            r = E.formation_raw(rom, f)
            ids_of[f] = [e for e in (r[2 + s] | ((r[14] >> s & 1) << 8) for s in range(6)) if e != 0x1FF] if r else []
        return ids_of[f]
    used = defaultdict(set)
    if resolver:
        for f in range(576):
            for p in resolver(f):
                used[p].add(f)
    fixed = {}
    for p, f in formations.items():
        row = mp.rows.get(p)
        if row is None or not 0 <= f < 576:
            continue
        mem = [int(row[f"monster{k}"]) - 1 for k in range(1, 10) if row.get(f"monster{k}", "0") not in ("0", "")]
        if not mem or set(mem) <= set(ids(f)):
            continue
        fits = [g for g in sorted(used.get(p, ())) if set(mem) <= set(ids(g))]
        if len(fits) != 1:
            fits = [g for g in range(576) if sorted(ids(g)) == sorted(mem)]
        if len(fits) != 1:   # the same kinds in other numbers (the PR's party lists fewer or more copies)
            fits = [g for g in range(576) if set(ids(g)) == set(mem)]
        if len(fits) == 1:
            fixed[p] = fits[0]
    formations.update(fixed)
    return fixed


def party_slots(rom, mp, formations, members=None):
    """{PR party: [-1, SNES slot of cell 1, ..., of cell 9]} (-1: no SNES member there): each member of
    the party's SNES formation to the cell holding the same monster nearest its SNES position
    (port_encounters' placement), so the plugin's monster slots are the SNES ones (the seed mod's scripts aim at
    slots $30-$35, check them, and bring monsters in and out by slot masks). A formation's byte 1 is
    its shown-at-start mask: a member outside it starts hidden (13 vanilla formations: Air Force's Bit,
    Chupon, Flame Eater's balloons...) and the PR's parties mostly leave it out (Square brings it in
    with an AddEnemy ability: EventCommand.InBattleEnemy into a cell); it gets the free cell nearest
    its SNES position. members (filled if given): {party: [[SNES id, cell, shown at start, the PR
    party lists it] or None for each slot 0-5]}."""
    import port_encounters as E
    out = {}
    script_names = {r["id"]: r["script_name"] for r in P.Table("script")}   # a party's script_name is a script id
    for p, f in formations.items():
        row = mp.rows.get(p)
        if not row:
            continue
        raw = rom.data[E.FORMATIONS + 15 * f:E.FORMATIONS + 15 * f + 15]
        ids = [raw[2 + s] | ((raw[14] >> s & 1) << 8) for s in range(6)]
        pos = [(raw[8 + s] >> 4, raw[8 + s] & 15) for s in range(6)]
        shown = [s for s in range(6) if raw[1] >> s & 1]
        hidden = [s for s in range(6) if not raw[1] >> s & 1 and ids[s] not in (0x1FF, 0xFF)]
        if script_names.get(row.get("script_name")) in INTRO_SCRIPTS:
            # the PR's battle script plays the SNES intro event and the members it brings in are on screen
            # from the start (the Whelk's head: the mod's shell shows it after event 5, which the port leaves
            # to sc_b_0011); hidden at the start, nothing showed it again (Discord 2026-11-27: "the
            # Whelk's body isn't displayed", targetable all the same)
            shown, hidden = sorted(shown + hidden), []
        listed = {k: int(row[f"monster{k}"]) - 1 for k in range(1, 10) if row.get(f"monster{k}", "0") not in ("0", "")}
        free = dict(listed)
        m = [-1] * 10
        mem = [None] * 6

        def near(cells, s):
            x, y = pos[s]
            return min(cells, key=lambda c: (E.CELL_XY[c][0] - x) ** 2 + (E.CELL_XY[c][1] - y) ** 2)
        for s in sorted(shown, key=lambda t: (-pos[t][0], pos[t][1])):
            cand = [k for k, v in free.items() if v == ids[s]]
            if not cand:
                continue
            k = near(cand, s)
            m[k] = s
            mem[s] = [ids[s], k, 1, 1]
            del free[k]
        for s in sorted(hidden, key=lambda t: (-pos[t][0], pos[t][1])):
            cand = [k for k, v in free.items() if v == ids[s]]
            if cand:                               # the PR lists it (spawned at the start: hidden by the plugin)
                k = near(cand, s)
                del free[k]
                mem[s] = [ids[s], k, 0, 1]
            else:                                  # brought in when its script shows it
                empty = [c for c in range(1, 10) if c not in listed and m[c] < 0]
                if not empty:
                    continue
                k = near(empty, s)
                mem[s] = [ids[s], k, 0, 0]
            m[k] = s
        if any(x >= 0 for x in m):
            out[p] = m
            if members is not None:
                members[p] = mem
    return out


_AI_OPCODES = {v: k for k, v in A.NAMES.items()}


def _ai_bytes(ops):
    """A parsed AI section (snes_ai.parse) back to its bytes."""
    return b"".join(bytes(args) if name == "attack" else bytes([_AI_OPCODES[name]]) + bytes(args) for name, args in ops)


def insert_entry_events(ops, events):
    """Signal the PR's battle scene before a matching SNES enemy entry or exit."""
    for op, args in ops:
        if op == "enemies" and args in events:
            yield "event", (events[args],)
        yield op, args


def snes_ai_data(van, mod, ab, vmo, scripts, mp=None, resolver=None, battle_lines=None):
    """{scripts: {SNES id: hex of its main and counter sections}, battle/special: {SNES id: PR ability
    of its Battle (0xEE) / special (0xEF)}, attacks: [PR ability for each SNES attack index, 0 = none],
    messages: {message index: [PR text lines]} for every "message" (F3) a script shows}.
    battle_lines (battle_text.Messages, a mod that ships its battle text: the mod): every line a script shows
    as the mod's own (story_mes keys). The mod's engine: rules (SNES_AI_RULES), its attack ->
    command table where it differs from vanilla's (C2/1DD8), and with the mod's rules the monsters HP loss
    doesn't kill (boss_death: monster byte $12 bit 6, c2.asm BossDeath)."""
    import battle_text
    import idmap as M
    d = mod.data
    out = {"version": SNES_AI_VERSION, "scripts": {}, "battle": {}, "special": {}, "messages": {},
           "attacks": [M.spell(i) or 0 for i in range(256)],
           "items": [M.item_content(i) or 0 for i in range(256)]}   # SNES item -> PR content id (F6, "if item used")
    shown = set()
    entry_events = profile_setting("snes_ai_entry_events", {})
    for e in range(384):
        # through snes_ai.script, so a profile's own script source (the ROM-hack mod's scripts past 3 MB) is the one
        # exported; its ops back to bytes give the same main + counter sections as the ROM's table
        main, counter = A.script(mod, e)
        ops = main + counter
        if e in entry_events:
            exits = {args for op, args in ops if op == "enemies"}
            if missing := entry_events[e].keys() - exits:
                raise ValueError(f"Enemy {e}: missing entry or exit commands {sorted(missing)}")
            ops = insert_entry_events(ops, entry_events[e])
        raw = _ai_bytes(ops)
        out["scripts"][e] = raw.hex()
        i = 0
        while i < len(raw):
            if raw[i] == 0xF3 and i + 1 < len(raw):
                shown.add(raw[i + 1])
            i += A.SIZES.get(raw[i], 1)
        sid = int(vmo[e + 1]["script_id"])
        vname = scripts[sid]["script_name"] if sid in scripts.rows else None
        vdoc = ai_corpus.load_pr(vname) if vname else None
        battle = battle_ability(ab, vdoc)
        out["battle"][e] = battle
        out["special"][e] = port_specials.special_of(van, mod, e, battle) or battle
        if out["special"][e] == battle and any(port_specials.SPECIAL in args for part in A.script(mod, e)
                                               for name, args in part if name in ("attack", "random")):
            port_misses.REC.add_unknown("specials", {f"monster {e} (byte {S.enemies(mod)[e].raw[31]:02x}): a plain Fight": 1})
    cues = set()
    for e in monster_ids():   # (a mod's own monsters: their scripts join the data in port_monster_ext.snes_ai_extend)
        for op, args in (op for section in A.script(mod, e) for op in section):
            if op == "message" and e >= 384:
                shown.add(args[0])
            elif op == "animate" and args[0] == 9:
                cues.add(args[2])
    if cues:
        import event_translate as T
        ties = T.maps()["se"]      # what the events play for the same cues
        out["cues"] = {c: ties[c] for c in sorted(cues) if c in ties}
        if cues - ties.keys() - T.maps()["se_silent"]:
            out["unmapped_cues"] = sorted(cues - ties.keys() - T.maps()["se_silent"])
    # battle lines: the PR's own (its text, in the player's language) where it has the line, else the
    # few short ones of our own; none from the ROM (the ROM-free generator ships no dialogue)
    out["message_keys"], out["unmapped_messages"] = {}, []
    for k in sorted(shown):
        if battle_lines is not None:
            keys = battle_lines(k)
            if keys:
                out["message_keys"][k] = keys
            else:
                out["unmapped_messages"].append(k)
        elif k in battle_text.PR_KEYS:
            out["message_keys"][k] = battle_text.PR_KEYS[k]
        elif k in battle_text.OWN_TEXT:
            out["messages"][k] = battle_text.OWN_TEXT[k]
        else:
            out["unmapped_messages"].append(k)
    # monsters' weak elements (byte $19 of their data: "if weak to element", FC 1A) and the SNES
    # formation each PR party stands for ("if this battle is formation n", FC 1B)
    out["weak"] = {e: x.raw[0x19] for e, x in enumerate(S.enemies(mod)[:384]) if len(x.raw) > 0x19 and x.raw[0x19]}
    # each attack's SNES targeting byte (spell data byte 0), from the mod's own ROM: an attack its script gives
    # no target (no F1, no condition that sets one) goes where the SNES sends it, seen from the monster's side
    # (SnesAi.DefaultTargets): the mod renumbered its spells, and its Number 128's 0x25 (HasteX, $2A: all of its own
    # side) went to the PR's pick, a party member (the user's Deck, 2026-11-29)
    out["attack_targets"] = [s.targets for s in S.spells(mod)]
    out["formations"] = {p: f for p, f in M.party_formation().items() if p}
    if resolver:   # every party a formation's battles use (the PR's copies, the porter's own)
        for f in range(576):
            for p in resolver(f):
                out["formations"].setdefault(p, f)
    if profile_setting("snes_ai_event_formations", False):
        # the story's fights: the formation the mod's own event calls there (its scripts check it: FC 1B,
        # and its slots are what they aim at and bring in: the mod renumbered its boss formations)
        out["formations"].update(event_formations(van, mod, mp or P.Table("monster_party")))
    stale_formations(mod, mp or P.Table("monster_party"), out["formations"], resolver)
    out["formations"].update(profile_setting("snes_ai_formations", {}))
    modes = {e: {ev: m for ev, m in evs.items() if m} for e, evs in profile_setting("snes_ai_events", {}).items()}
    if any(modes.values()):
        out["event_modes"] = {e: m for e, m in modes.items() if m}
    # battle events whose whole turn the PR's battle script plays as the fight begins ({monster: [events]}: Wrexsoul's
    # line and first possession): the plugin goes on with the script's next turn instead of playing it again
    if opening := profile_setting("snes_ai_opening_events", {}):
        out["opening_events"] = opening
    # battle events with only talk the PR has no scene for: their battle dialogues' keys (the profile's key
    # format, e.g. "BTLD_{:03d}", whose text the mod's dialogue data adds), shown as the monster's
    # battle lines when its script triggers the event (the kit's SnesAiHost)
    talk = profile_setting("snes_ai_event_talk", {})
    if talk:
        import snes_battle_events as SBE
        fmt = profile_setting("snes_ai_event_talk_key")
        assert fmt, "snes_ai_event_talk needs the profile's snes_ai_event_talk_key"
        events = SBE.dialogues(d)
        out["event_lines"] = {e: {ev: [fmt.format(n) for n in events[ev]] for ev in evs if events.get(ev)}
                              for e, evs in talk.items()}
        confirm = profile_setting("snes_ai_event_talk_confirm", {})
        if confirm:
            out["confirm_lines"] = [key for enemy, evs in confirm.items() for ev in evs
                                    for key in out["event_lines"][enemy][ev]]
    # SNES attack effects that remove scripted members independently of the PR's status resistance.
    attack_exits = profile_setting("snes_ai_attack_exits", {})
    if attack_exits:
        out["attack_exits"] = attack_exits
    preloaded = profile_setting("snes_ai_new_fights_preload_hidden", ())
    if preloaded:
        out["preloaded_parties"] = sorted(NEW_FIGHT_BASE + formation for formation in preloaded)
    # formation_deaths: monsters whose formation change (F2) the fight's PR routine stages after their death
    for key in ("pr_ends", "zero_hp_wait", "start_shows", "formation_deaths", "scripted_defeats"):
        v = sorted(profile_setting("snes_ai_" + key, []))
        if v:
            out[key] = v
    # Deterministic player moves that finish a boss held at zero HP.
    zero_hp_player_moves = profile_setting("snes_ai_zero_hp_player_moves", {})
    if zero_hp_player_moves:
        out["zero_hp_player_moves"] = zero_hp_player_moves
    # the SNES's battle event bits a mod's scene reads after the fight (the mod's Dadaluma: fed Dried Meat, he
    # leaves a Hell Claw, CA/96A9 -> ED/8E09 "if battle bit 4F"): the battle's vars $04-$17 hold $1DC9-$1DDC
    # (C2/2437 copies them in, C2/49D7 back out), so bit n is var 4 + n / 8, mask 1 << n % 8. Each gets a PR
    # flag (the mod's FlagAlloc file, keyed 0x1000 + n: story bits stay below 0x1000) the host reads at the
    # fight's start and writes when a script changes it; the PR's after-battle script branches on it.
    bits = profile_setting("snes_ai_event_bits", ())
    if bits:
        import event_translate as T
        path = profile_setting("snes_event_alloc")
        assert path, "snes_ai_event_bits needs the profile's snes_event_alloc (its FlagAlloc file)"
        alloc = T.FlagAlloc(path if os.path.isabs(path) else os.path.join(P.ROOT, path))
        out["event_bits"] = [[4 + n // 8, 1 << n % 8, *alloc.get(0x1000 + n)] for n in sorted(bits)]
        alloc.save()
    out["party_members"] = {}
    out["party_slots"] = party_slots(mod, mp or P.Table("monster_party"), out["formations"], out["party_members"])
    if SNES_AI_RULES != "vanilla":
        out["rules"] = SNES_AI_RULES
    table = list(d[CMD_TABLE:CMD_TABLE + 22])
    if table != list(van.data[CMD_TABLE:CMD_TABLE + 22]):
        out["command_table"] = table
    if getattr(PROFILE, "marked_boss_death", False):
        out["boss_death"] = [e for e, x in enumerate(S.enemies(mod)[:384]) if len(x.raw) > 0x12 and x.raw[0x12] & 0x40]
        waits = sorted(set(out.get("zero_hp_wait", [])) | set(zero_hp_waits(mod, out["boss_death"])))
        if waits:
            out["zero_hp_wait"] = waits
    return out


def formation_monsters(rom, f):
    """The SNES monsters formation f shows from the start, sorted."""
    import port_encounters as E
    return sorted(e for e, _, _ in E.formation(rom, f) if e not in (0xFF, 0x1FF))


def routable(rom, ops, rows):
    """Whether the script changes the formation (F2), and only to formations the PR has a party for
    (profile snes_ai_formation_routes: the plugin stages them itself, SnesAiHostFormations.cs)."""
    if not profile_setting("snes_ai_formation_routes", False):
        return False
    targets = formation_targets(ops)
    return bool(targets) and not partyless(rom, targets, rows)


def partyless(rom, formations, rows):
    """Those of `formations` that no party in `rows` stands for."""
    import port_encounters as E
    import idmap as M
    fought = {f for p, f in M.party_formation().items() if p in rows}
    fought.update(profile_setting("snes_ai_formations", {}).values())
    return sorted(f for f in formations if not (E.party_ids(f, rows) or f in fought or party_like(rom, f, rows)))


def party_like(rom, f, rows):
    """A party of the game's with exactly formation f's monsters (a mod that moved the fight to another number), or None."""
    want = formation_monsters(rom, f)
    import idmap as M
    for p in sorted(P.Table("monster_party").rows):
        row = rows.get(p)
        if row and want and sorted(int(row[f"monster{k}"]) for k in range(1, 10) if row.get(f"monster{k}", "0") not in ("0", "")) \
                == sorted(M.monster(e) for e in want):
            return p
    return None


def formation_routes(rom, sa, monsters):
    """Adds to sa["formation_changes"] {formation: {the formation its monsters' scripts change to (F2): the PR party that
    comes in}}, for the monsters the plugin runs (profile snes_ai_formation_routes). A formation that no party with slots
    and the right monsters stands for is left out: the host then logs the change as not done. sa["formation_changes"]'s
    own rows (snes_ai_followups) win."""
    if not profile_setting("snes_ai_formation_routes", False):
        return
    import port_encounters as E
    parties = {}
    for p, f in sa["formations"].items():
        parties.setdefault(f, []).append(p)
    holders = {}
    for f in {*range(576), *sa["formations"].values()}:
        for e, _, _ in E.formation(rom, f, include_hidden=True):
            holders.setdefault(e, set()).add(f)
    routes = sa.setdefault("formation_changes", {})
    for e in monsters:
        for target in sorted(formation_targets(op for section in A.script(rom, e) for op in section)):
            want = formation_monsters(rom, target)
            fits = [p for p in parties.get(target, ()) if p in sa["party_slots"] and want ==
                    sorted(m[0] for m in sa["party_members"].get(p) or () if m and m[2] == 1)]
            if not fits:
                continue
            party = min(fits, key=lambda p: (p != E.first_party_id(target), p))
            for f in sorted(holders.get(e, ())):
                routes.setdefault(f, {}).setdefault(target, party)
    if not routes:
        del sa["formation_changes"]


ZERO_WAIT_HITS = {1, 2, 3}                         # FC 01/02/03: hit by a command, a spell, an item
ZERO_WAIT_ENDS = {"enemies", "event", "formation"}  # F5, F7, F2: what ends or changes the fight


def zero_hp_waits(rom, monsters):
    """The monsters (of those HP loss doesn't kill) that wait at 0 HP for a particular hit: their counter
    never tests their own HP (FC 06 on self), and only a block conditioned on what hit them (FC 01/02/03)
    ends or changes the fight. The host runs their counter on every hit at 0 HP and never kills them on
    a timer, as the SNES does (a boss that only one command, spell or item can finish)."""
    out = []
    for e in monsters:
        counter = A.script(rom, e)[1]
        if any(n == "if" and a[:2] == (6, 0x36) for n, a in counter):
            continue      # its own HP decides, at its first pass at 0
        guard = set()
        for n, a in counter:
            if n == "if":
                guard.add(a[0])
            elif n in ("endif", "end"):
                guard = set()
            elif n in ZERO_WAIT_ENDS and guard & ZERO_WAIT_HITS:
                out.append(e)
                break
    return out


CMD_TABLE = 0x021DD8   # GetCmdForAI's ranges: 11 first attacks, then their 11 commands


NEW_FIGHT_BASE = 8000


def new_fights(van, mod, tables, log):
    """Parties for the mod's fights the PR has none for (profile snes_ai_new_fights {formation: template
    party}): 8000 + formation, the formation's monsters on the template party's look (background, music,
    battle script, escape), so an event can start the fight (the mod's Kaiser, formation 0x19a, its
    post-game superboss: CB/52C5 calls pack 0x9A; Kefka with two Centurions, 0x179: CB/3ADC, pack 0x79,
    where vanilla had only an event battle). Which PR event starts them is the events' side."""
    import port_encounters as E
    plan = profile_setting("snes_ai_new_fights", {})
    if not plan:
        return set()
    # formations whose template is the same fight (its monsters in its slots): they keep the template's
    # battle routine and escape type (the mod's Stooges, 346 on 461: sc_b_2028's "dream brothers" system call
    # puts them on stage; without it they stood at 0 HP and the battle never left its opening)
    keep = set(profile_setting("snes_ai_new_fights_keep_routine", ()) or ())
    preload = set(profile_setting("snes_ai_new_fights_preload_hidden", ()) or ())
    # columns a fight takes from elsewhere than its template ({formation: {column: value}}): the mod's Sealed Gate Kefka
    # has vanilla's event battle's look (454) but a boss fight's battle flags, not that event battle's
    columns = profile_setting("snes_ai_new_fights_columns", {}) or {}
    mp = tables.setdefault("monster_party", P.Table("monster_party"))
    porter = E.EncounterPorter(van, mod, tables, log)
    made = set()
    for f, template in sorted(plan.items()):
        pid = NEW_FIGHT_BASE + f
        if pid in P.Table("monster_party").rows:
            raise ValueError(f"new fight party {pid} would overwrite one of the game's")
        row = porter.party_row(f, mp[template], pid, include_hidden=f in preload)
        if f not in keep:
            row["script_name"] = "0"   # the look only: none of the template fight's battle routine
            row["not_escape"] = "2" if any(mod.data[0x0F0000 + 32 * e + 19] & 0x08 for e, _, _ in E.formation(mod, f)) else row["not_escape"]
        for col, val in columns.get(f, {}).items():
            if col not in row:
                raise ValueError(f"new fight {f:#x}: monster_party has no column {col}")
            row[col] = str(val)
        mp.rows[pid] = row
        made.add(pid)
        log(f"  new fight: formation {f:#x} as party {pid} ({'party ' + str(template) + ', its routine kept' if f in keep else 'look of party ' + str(template)})")
    return made


def replace_fights(out_dir, log):
    """The new fights that take over a PR story fight (profile snes_ai_new_fights_replace: formations of
    snes_ai_new_fights): every PR map script that starts the template party starts 8000 + formation
    instead (the mod's Ultros in the Esper Cave, 0x17d on party 476; its Wrexsoul, 0x15c on 463: the mod's line-ups,
    with hidden members the PR's parties don't have). Returns the template parties (not fought any more)."""
    import port_events
    plan = profile_setting("snes_ai_new_fights", {})
    take = sorted(profile_setting("snes_ai_new_fights_replace", ()) or ())
    if not take:
        return set()
    battles = port_events.event_battles()
    remap = {}
    for f in take:
        template = plan[f]
        scripts = battles.get(template, [])
        if not scripts:
            raise ValueError(f"new fight {f:#x} replaces party {template}, which no PR map script starts")
        remap[template] = (NEW_FIGHT_BASE + f, scripts)
        log(f"  new fight {NEW_FIGHT_BASE + f} replaces party {template} in {', '.join(scripts)}")
    port_events.redirect(out_dir, remap, "bnw_new_fights.json")
    return set(remap)


def event_formations(van, mod, mp, log=None):
    """{PR party: the mod's formation for that story fight} where it isn't the party's own number - 1.
    The PR's event scripts start their battles by party (vanilla's formation + 1); the SNES events call
    two-formation packs, and the mod's pack entry at the same place (port_events' anchors) holds its
    formation there: the mod keeps Vargas and his bears but as formation 0x142 (vanilla's 435), the Whelk
    as 0x140... (their scripts check that number, FC 1B, and aim at its slots). A party port_events
    made for the mod's line-up (7000 + party) gets the same. Kept only when the party's monsters are all in
    it; then a boss party no event pack names gets the one formation holding exactly its monsters."""
    import port_events as EV
    from collections import defaultdict
    import idmap as M
    pf = M.party_formation()
    anchors = EV.anchored_packs(van, mod)
    entries = defaultdict(list)
    for p in range(256):
        for i, f in enumerate(EV.pack2(van, p)):
            entries[f].append((p, i))

    def ids(rom, f):
        return [e for e, _ in EV.slots(rom, f) if e != 0xFF]

    def members(row):
        return [int(row[f"monster{k}"]) - 1 for k in range(1, 10) if row.get(f"monster{k}", "0") not in ("0", "")]
    out = {}
    bindings = profile_setting("event_pack_bindings", {})
    for party in sorted(EV.event_battles()):
        fv, row = pf.get(party), mp.rows.get(party)
        if fv is None or row is None:
            continue
        replacement = EV.EVENT_PARTY_BASE + party
        if party in bindings:
            if replacement in mp.rows:
                pack, _ = bindings[party]
                out[replacement] = EV.bound_formation(van, mod, pack, fv)
            continue
        cands = sorted({EV.pack2(mod, p)[i] for p, i in entries.get(fv, []) if p in anchors})
        cands = [f for f in cands if ids(mod, f)]
        if len(cands) != 1 or cands[0] == fv:
            continue
        f = cands[0]
        if set(members(row)) <= set(ids(mod, f)):
            out[party] = f
        if replacement in mp.rows:
            out[replacement] = f
    vmo = P.Table("monster")
    for party, fv in pf.items():
        row = mp.rows.get(party)
        if party in out or row is None or party > 576:
            continue
        mem = members(row)
        if not mem or not any(m < 384 and vmo[m + 1]["boss"] != "0" for m in mem) or set(mem) <= set(ids(mod, fv)):
            continue
        exact = [f for f in range(576) if sorted(ids(mod, f)) == sorted(mem)]
        if len(exact) == 1:
            out[party] = exact[0]
    out.update({NEW_FIGHT_BASE + f: f for f in profile_setting("snes_ai_new_fights", {})})
    return out
