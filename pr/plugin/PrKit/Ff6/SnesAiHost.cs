using System;
using System.Collections.Generic;
using System.Linq;
using Last.Battle;
using Last.Defaine;
using UnityEngine;

namespace PrKit.Ff6
{
    // What a mod tells the host: its data (null: off), its log tag, and the few things mods do their own way.
    public abstract class SnesAiMod
    {
        public abstract SnesAiData Data { get; }
        public virtual bool Active => Data != null;
        public virtual string Tag => "kit";              // log lines "[tag] enemy AI ..."; own battle lines TAG_BTL_xx_n
        public virtual bool Verbose => TestRun.Running;   // a line per turn, counter, death and entry
        // SNES attack index -> PR ability for this monster (a mod with ability scaling: its scaling first)
        public virtual int AbilityFor(int snesMonster, int attack) => SnesAiHost.BaseAbility(Data, snesMonster, attack);
        // the party whose layout and formation a battle uses (a mod can use this for an event battle's look source)
        public virtual int PartySource(int party) => party;
        // a battle line of the mod's own text, shown under a key of its own
        public virtual void SetText(string key, string text) => GameText.Set(key, text);
        // FB 0B / 0C (set / clear a status on itself; 0B 07 = it dies) and FB 02 (the battle ends): a mod's
        // boss deaths use them (a mod can leave them off until its fights are tested with them)
        public virtual bool ScriptStatusEffects => true;
        // seconds of battle time this frame for the scripts' timers (battle timer, monster timers): the frame's time;
        // a mod whose battle clock stops and speeds up as the SNES's did answers SnesBattleClock.Dt() (Brave New
        // World: nATB, Quickfill). The host's own waits (holds, deferred entries) stay on the frame's time.
        public virtual float BattleClockDt() => Time.deltaTime;
    }

    // Every monster runs its mod's SNES AI script the way the SNES runs it: the mod's data carries each
    // monster's script (main and counter sections, tools/port_ai.py snes_ai_data), SnesAi.cs is FF6's
    // interpreter, and this host is the battle it looks at plus the hooks that turn its actions into the
    // PR's acts. Written first for a randomizer mod that wanted all enemies and bosses to behave
    // as on the SNES (2026-11-12..18); in the kit since 2026-11-19 so any other
    // mod can run its own scripts on the kit's AI interpreter too.
    // A mod calls SnesAiHost.Patch(harmony, its SnesAiMod) once and SnesAiHost.Update() every frame.
    //
    // This part: the battle as the interpreter sees it (ISnesAiBattle). Units 0-3 are the party slots
    // (BattlePlayerData.corpsIndex), 4-9 the monster slots in the formation's order; FF6's battle timer
    // and monster timers tick every 16 frames of battle time ($3A44, MonsterTimer: C2/5BFC); variables
    // $00-$23 are the battle's, shared by its monsters (each monster has its own byte for $24 and up).
    public static partial class SnesAiHost
    {
        const double SnesFps = 60.0988, TickSeconds = 16 / SnesFps;
        // every mod that called Patch; the latest that is Active runs (a mod that offers another mod's rules
        // per game registers both, that one last), else the first
        internal static readonly List<SnesAiMod> Mods = new List<SnesAiMod>();
        internal static SnesAiMod Mod
        {
            get
            {
                for (int i = Mods.Count - 1; i >= 0; i--) if (Mods[i].Active) return Mods[i];
                return Mods.Count > 0 ? Mods[0] : null;
            }
        }

        // SNES status bit (status 1-4, 0-31) -> PR ConditionType (-1: none; NearFatal is HP-based)
        static readonly int[] StatusCondition =
        {
            9, 34, 10, 607, 604, 601, 11, 5,           // Dark, Zombie, Poison, Magitek, Clear, Imp, Petrify, Wound
            404, -2, 14, 6, 410, 12, 407, 7,            // Condemned, Near Fatal, Image, Mute, Berserk, Muddle, Sap, Sleep
            619, 25, 16, 15, 17, 412, 19, 413,          // Dance, Regen, Slow, Haste, Stop, Shell, Safe, Reflect
            616, 603, 602, 621, 421, 416, -1, 409,      // Rage, Frozen, Reraise, Morph, Chant, Hidden, Interceptor, Float
        };

        internal sealed class Fight
        {
            public readonly List<FormChange> Morphs = new List<FormChange>();
            public readonly List<EntryAnimation> EntryAnimations = new List<EntryAnimation>();
            public readonly Dictionary<int, SnesAiMonster> Monsters = new Dictionary<int, SnesAiMonster>();  // by UniqueId
            public readonly Dictionary<int, int> Slot = new Dictionary<int, int>();       // UniqueId -> SNES slot 0-5
            public readonly Dictionary<int, int> SnesId = new Dictionary<int, int>();     // UniqueId -> SNES monster id
            public readonly byte[] Vars = new byte[0x24];
            public readonly double[] MonsterTime = new double[6];
            public double BattleTime;   // the scripts' battle timer (FC 16, FB 04 resets it)
            // the host's own clock for its waits (holds, deferred entries, arrivals): never
            // reset. They ran on BattleTime until 2026-11-20, so a monster's timed attack (if timer >= n,
            // FB 04 reset, attack: ~110 of a mod's scripts, vanilla's pattern too) pushed them back each time
            public double Clock;
            // Clock, stopped while the battle is paused (the game's own pause, or another mod holding battle
            // time such as a Pause battle mode): the waits of monsters at 0 HP. On Clock, a pause longer than
            // those waits ran the host's fallback death before the monster's own turn could answer it.
            public double ZeroClock;
            public int Formation = -1;
            public NextFormation Next;   // its script asked for another formation (SnesAiHostFormations.cs)
            public readonly HashSet<IntPtr> RetiredWaveUnits = new HashSet<IntPtr>();
            public bool PrEntrances;   // its PR battle routine decides who is on screen (SnesAiData.PrEntrances)
            public int[] CellSlots;   // the data's SNES slot of each party cell (null: by cell order)
            public int[][] Members;   // the data's member of each SNES slot: {SNES id, cell, shown at start, listed} (null: unknown)
            public readonly HashSet<int> Hidden = new HashSet<int>();   // SNES slots hidden (F5 hide/kill, or hidden from the start)
            // slots a script hid (F5 modes 3/4): they keep taking turns out of sight, as the SNES's hidden monsters
            // do (SnesAiHostEntries.HiddenTurns); Dormant: dead in the PR, restored-and-hidden for the script (F5
            // restore then hide on a dead one: vanilla Number 128's arms), brought in when their script shows them
            public readonly HashSet<int> HiddenByScript = new HashSet<int>(), Dormant = new HashSet<int>();
            public readonly double[] HiddenTurnAt = new double[6];
            // UniqueIds hidden by another monster's script with only NotTargeting (their PR AI core kept): given
            // Escape when nothing shown is left, so the battle can end (SnesAiHostEntries.EndWithOnlyHidden)
            public readonly HashSet<int> HiddenKeepingCore = new HashSet<int>();
            public double OnlyHiddenSince = -1;   // Clock since when only those were left (-1: not now)
            public bool HoldEnd;   // F5 mode 4: the battle can't end until a monster is shown
            public double HoldUntil;   // a hold's safety limit (Clock): nothing keeps a battle open for good
            // a death's entries/exits, applied once the dying monster has left the field (the PR is still
            // running its death when FinalAttackAct asks): (the dying unit, its slot, its SNES id, the
            // entries, the battle time after which they apply anyway)
            public readonly List<(BattleEnemyData unit, int slot, int snesId, List<SnesAiAction> entries, double by)> Deferred =
                new List<(BattleEnemyData, int, int, List<SnesAiAction>, double)>();
            // members coming in, one at a time (InBattleEnemy keeps one pending load: a second call drops the first)
            public readonly Queue<(int prId, int cell, bool untargetable, int animation, int morphFrom)> Creating = new Queue<(int, int, bool, int, int)>();
            public float CreateWaits; // seconds the next one has waited for a blow on the one it replaces
            public double CreateAt;   // Clock: not before (the late half of a wave, SnesAiHostFormations.cs)
            public int InFlightCell, InFlightAnimation, InFlightMorphFrom;
            public bool InFlightUntargetable;
            // the last shown monster leaving while its replacements are still being made: out of sight now,
            // out of the battle once the first of them is on the field (dies: F5's kill, the game's death)
            public readonly List<(int uid, bool dies)> GoneOnArrival = new List<(int, bool)>();
            public double InFlightSince;
            // what last hit each monster slot (its counter script reads it)
            public readonly int[] Retal = Enumerable.Repeat(-1, 6).ToArray();
            public readonly int[] RetalCmdUnit = Enumerable.Repeat(-1, 6).ToArray();
            public readonly int[] RetalCmd = new int[6], RetalAtk = new int[6], RetalItm = new int[6];
            public readonly int[] RetalElemUnit = Enumerable.Repeat(-1, 6).ToArray();
            public readonly int[] RetalElem = new int[6];
            public readonly int[] RetalFlags = new int[6];
            public readonly int[] PrevAttacker = Enumerable.Repeat(-1, 6).ToArray();
            // a mod's bosses at 0 HP (kept at 1 by UpdateConditionHp_Prefix; their scripts see 0): UniqueId ->
            // the ZeroClock time they got there
            public readonly Dictionary<int, double> AtZero = new Dictionary<int, double>();
            public readonly HashSet<int> ZeroDropped = new HashSet<int>();   // its waiting act dropped since it got to 0 HP
            public readonly HashSet<int> Dying = new HashSet<int>();   // their script let them die
            public readonly HashSet<int> PendingKill = new HashSet<int>();   // FB 0B 07 this pass: dies next frame
            public bool EndBattleRequested;    // FB 02/09: finish after the current AI pass
            public double EndBattleAt;         // when it was asked for (its battle lines still showing hold it)
            public IntPtr EndingActUser;
            public int EndingActAbility;
            public double EndingActUntil;
            public bool EndingActStarted;
            public readonly Dictionary<(int Unit, int Ability), List<SnesAiAction>> EntriesAfterAttack = new();
            public IntPtr ScriptedPlayerFinish;
            public readonly HashSet<int> EraseOnDeath = new HashSet<int>();   // its death's final attack: the erase-all
            public readonly HashSet<int> RaiseFinalOnKill = new HashSet<int>();   // its kill raises that final attack itself
            public readonly Dictionary<int, List<string>> EraseLines = new Dictionary<int, List<string>>();   // the lines its script showed with it
            public readonly Dictionary<int, double> LinesBeforeDeath = new Dictionary<int, double>();   // its death waits for its last words (until)
            // "everyone dies like a boss": if the fight still has monsters standing at this Clock (the PR
            // raised no final attack for the erase-all), each dies the game's own way (0: none due)
            public double EraseAllAt;
            // a held boss's script decided "everyone dies like a boss" (its death and the erase-all still to come):
            // the SNES kills every monster in that one action, so from here no monster takes a turn, counters or
            // runs a death script of its own (a two-part boss whose second part, hit in that gap, countered and
            // brought the dead part back)
            public bool ErasingAll;
            public readonly HashSet<int> Erased = new HashSet<int>();   // killed by that: no death script of their own
            public readonly HashSet<int> ZeroCountered = new HashSet<int>(), ZeroForced = new HashSet<int>();   // at 0 HP: its death script ran / its counter pass was asked for
            // FB 01 (invincible: the SNES's $3A3C zeroes the damage it takes) by unit pointer, with the HP to
            // keep; FB 05 lifts it
            public readonly Dictionary<IntPtr, int> Invincible = new Dictionary<IntPtr, int>();
            public System.Random Rng = new System.Random();
        }

        internal static Fight Current;
        static SnesAiData D => Mod?.Data;
        static string Tag => Mod?.Tag ?? "kit";
        static bool Verbose => Mod != null && Mod.Verbose;
        static void Log(string line) => Kit.Info($"[{Tag}] enemy AI{line}");

        // the battle's units by SNES unit index (0-3 party slots, 4-9 monster slots); null where empty
        internal static BattleUnitData[] Units()
        {
            var u = new BattleUnitData[10];
            var bm = BattlePlugManager.Instance();
            if (bm == null) return u;
            try
            {
                foreach (var p in bm.GetPlayerUnits())
                {
                    var pd = p?.TryCast<BattlePlayerData>();
                    if (pd != null && pd.corpsIndex >= 0 && pd.corpsIndex < 4) u[pd.corpsIndex] = pd;
                }
                var f = Current;
                foreach (var e in bm.GetEnemyUnits())
                {
                    var ed = e?.TryCast<BattleEnemyData>();
                    if (ed == null || f == null || f.RetiredWaveUnits.Contains(ed.Pointer)) continue;
                    if (!f.Slot.ContainsKey(ed.UniqueId)) Join(f, ed);   // brought in since (F5)
                    if (!f.Slot.TryGetValue(ed.UniqueId, out int s)) continue;
                    u[4 + s] = ed;
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("enemy-ai-units", ex); }
            return u;
        }

        static bool HasCondition(BattleUnitData u, int type)
        {
            var list = u?.BattleUnitDataInfo?.Parameter?.CurrentConditionList;
            if (list == null) return false;
            foreach (var c in list)
                if (c != null && (int)c.ConditionType == type) return true;
            return false;
        }

        static bool IsDead(BattleUnitData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null) return true;
            return p.CurrentHP <= 0 || HasCondition(u, 5) || HasCondition(u, 11);   // Wound / Petrify
        }

        // the battle as FF6's AI sees it
        internal sealed class View : ISnesAiBattle
        {
            readonly Fight f;
            readonly BattleUnitData[] u;
            readonly int deathCounterSlot;
            public View(Fight fight, BattleUnitData[] units, int deathCounterSlot = -1)
            {
                f = fight;
                u = units;
                this.deathCounterSlot = deathCounterSlot;
            }

            public int Rand(int n) => n <= 1 ? 0 : f.Rng.Next(n);

            public int CharActor(int slot)
            {
                var pd = u[slot]?.TryCast<BattlePlayerData>();
                int id = pd?.ownedCharacterData?.characterStatusId ?? 0;
                // PR character 1-16 = SNES actor 0-15 (15 Banon = $0E, 16 Leo = $0F: a mod's Lete River Ultros aims
                // Tentacle at Banon with F1 0E; unshifted, Banon read as Leo and the Tentacle hit the whole party)
                return id >= 1 && id <= 16 ? id - 1 : (id > 0 ? id : -1);
            }

            // out of the battle: hidden by a script (F5), or by the PR's own ways of keeping a monster off the
            // field (Escape = the host's Gone, Chadarnook's NoSelectChad, a battle event's fade-out)
            bool Out(int unit) => unit >= 4 && (f.Hidden.Contains(unit - 4) ||
                (u[unit] != null && (HasCondition(u[unit], GoneCondition) || HasCondition(u[unit], 673) || HasCondition(u[unit], 675))));

            public bool MonsterPresent(int slot) => u[4 + slot] != null && !IsDead(f, u[4 + slot]) && !HasCondition(u[4 + slot], 416) && !Out(4 + slot);

            public int TargetableMask()
            {
                int m = 0;
                for (int i = 0; i < 10; i++)
                    if (u[i] != null && !IsDead(f, u[i]) && !HasCondition(u[i], 416) && !HasCondition(u[i], 420) && !Out(i)
                        && !HasCondition(u[i], NotTargeting) && !HasCondition(u[i], 625)) m |= SnesAi.MaskOf(i);   // FB 07 / the PR's NoSelect
                return m;
            }

            public bool Dead(int unit) => u[unit] != null && IsDead(f, u[unit]);

            public int Status(int unit, int word)
            {
                var x = u[unit];
                if (x == null) return 0;
                int w = 0;
                for (int b = 0; b < 16; b++)
                {
                    int bit = word * 16 + b, type = StatusCondition[bit];
                    bool on = type == -2 ? NearFatal(x) : type > 0 && HasCondition(x, type);
                    if (on) w |= 1 << b;
                }
                return w;
            }

            static bool NearFatal(BattleUnitData x)
            {
                var p = x?.BattleUnitDataInfo?.Parameter;
                return p != null && p.CurrentHP > 0 && p.CurrentHP * 8 <= p.ConfirmedMaxHp();
            }

            // a mod's boss held at 0 HP is at 0 for its script (the game keeps it at 1)
            public int Hp(int unit)
            {
                var ed = unit >= 4 ? u[unit]?.TryCast<BattleEnemyData>() : null;
                if (ed != null && f.AtZero.ContainsKey(ed.UniqueId)) return 0;
                return u[unit]?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0;
            }
            public int Mp(int unit) => u[unit]?.BattleUnitDataInfo?.Parameter?.CurrentMP ?? 0;
            public int Level(int unit) => u[unit]?.BattleUnitDataInfo?.Parameter?.ConfirmedLevel() ?? 0;
            public int WeakElements(int unit)
            {
                var parameter = u[unit]?.BattleUnitDataInfo?.Parameter;
                var resistance = parameter?.ConfirmedResistanceAttributeList();
                if (resistance == null) return 0;
                // Barrier Change and Weak Maker can change the target's weakness during battle.
                int mask = 0;
                for (int bit = 0; bit < ElemAttr.Length; bit++)
                    if (resistance.TryGetValue(ElemAttr[bit], out int kind)
                        && (ResistanceAttributeType)kind is ResistanceAttributeType.Weak or ResistanceAttributeType.DoubleWeak)
                        mask |= 1 << bit;
                return mask;
            }
            public bool CharPresentFlag(int slot) => u[slot] != null;
            public int BattleTimer() => (int)(f.BattleTime / TickSeconds);
            public int MonsterTimer(int unit) => unit >= 4 ? (int)(f.MonsterTime[unit - 4] / TickSeconds) : 0;
            public int Formation() => f.Formation;
            public int CharsAlive() => Enumerable.Range(0, 4).Count(s => u[s] != null && !IsDead(u[s]));
            public int MonstersAlive() => Enumerable.Range(4, 6).Count(s => u[s] != null && !IsDead(f, u[s]) && !Out(s));
            public int MonsterTypesAlive()
            {
                var kinds = new HashSet<int>();
                for (int s = 4; s < 10; s++)
                    if (u[s] != null && !IsDead(u[s]) && !Out(s)) kinds.Add(u[s].GetMonster()?.Id ?? 0);
                return kinds.Count;
            }
            public int MonstersInBattleMask()
            {
                int m = 0;
                for (int s = 0; s < 6; s++) if (u[4 + s] != null || (f.Members != null && s < f.Members.Length && f.Members[s] != null)) m |= 1 << s;
                return m;
            }
            public int MonstersAliveMask()
            {
                int m = 0;
                for (int s = 0; s < 6; s++)
                    if (s != deathCounterSlot && u[4 + s] != null && !IsDead(f, u[4 + s]) && !Out(4 + s)) m |= 1 << s;
                return m;
            }
            public bool GauRecruited()
            {
                try
                {
                    foreach (var c in Last.Management.UserDataManager.Instance().OwnedCharacterList)
                        if (c?.characterStatusId == 12) return true;
                }
                catch (Exception) { }
                return false;
            }
            public byte BattleVar(int i) => f.Vars[i];
            public int RetalTarget(int unit) => unit >= 4 ? f.Retal[unit - 4] : -1;
            public int RetalCmdTarget(int unit) => unit >= 4 ? f.RetalCmdUnit[unit - 4] : -1;
            public int RetalCommand(int unit) => unit >= 4 ? f.RetalCmd[unit - 4] : 0;
            public int RetalAttack(int unit) => unit >= 4 ? f.RetalAtk[unit - 4] : 0;
            public int RetalItem(int unit) => unit >= 4 ? f.RetalItm[unit - 4] : 0;
            public int RetalElemTarget(int unit) => unit >= 4 ? f.RetalElemUnit[unit - 4] : -1;
            public int RetalElements(int unit) => unit >= 4 ? f.RetalElem[unit - 4] : 0;
            public int RetalFlags(int unit) => unit >= 4 ? f.RetalFlags[unit - 4] : 0;
            public int PrevAttacker(int unit) => unit >= 4 ? f.PrevAttacker[unit - 4] : -1;
            public int TargettingTarget(int unit) => -1;
            public void ClearTargettingTarget(int unit) { }
        }

        // FF6's timers run on battle time: the frame's time by default (vanilla's clock runs through actions, as the
        // PR's does), the mod's battle clock where it has one (SnesAiMod.BattleClockDt)
        public static void Update()
        {
            if (Mod == null || !Mod.Active) return;
            var bm = BattlePlugManager.Instance();
            if (bm == null || !bm.IsBattle()) return;
            StartHides();
            if (Current == null || fightSerial != battleSerial) return;   // the last battle's fight: nothing of it carries over
            Tick(Time.deltaTime, Mod.BattleClockDt());
            UpdateFormChanges(Current);
            UpdateEntryAnimations(Current);
            KeepInvincible(Current);
            StartShows(Current);
            RunDeferred(Current);
            PumpCreations(Current);
            HiddenTurns(Current);
            Risen(Current);
            ZeroHpChecks(Current);
            RunFormationChange(Current, bm);
            EndWithOnlyHidden(Current);
        }

        // dt: the frame's time (the host's own clock); battleDt: the battle clock's (the scripts' timers)
        internal static void Tick(float dt, float battleDt)
        {
            var f = Current;
            if (f == null) return;
            f.BattleTime += battleDt;
            f.Clock += dt;
            if (!SnesBattleClock.Paused() && !SnesBattleClock.HeldByAnotherMod()) f.ZeroClock += dt;
            var u = Units();
            for (int s = 0; s < 6; s++)   // a member its script hid keeps its timer (vanilla Number 128's arms: FC 0B)
                if (f.HiddenByScript.Contains(s) || u[4 + s] != null && !IsDead(u[4 + s]) && !f.Hidden.Contains(s)) f.MonsterTime[s] += battleDt;
        }

        // the scripts' battle timer this fight (seconds of battle time; -1: no fight on the host), for tests
        public static double BattleTimerSeconds => Current?.BattleTime ?? -1;

        // ---- what the interpreter's actions become in the PR --------------------------------------------
        const int Nothing = 696;   // the PR AIs' idle ability

        // SNES attack index -> PR ability: its Battle (EE) and special (EF), else the spell/skill map; its
        // Battle when there's nothing to cast
        public static int BaseAbility(SnesAiData d, int snesMonster, int attack)
        {
            if (d == null) return 0;
            int battle = d.Battle.TryGetValue(snesMonster, out int bb) ? bb : 1;
            if (attack == 0xEE) return battle;
            if (attack == 0xEF) return d.Special.TryGetValue(snesMonster, out int sp) ? sp : battle;
            int a = attack < d.Attacks.Length ? d.Attacks[attack] : 0;
            return a > 0 ? a : battle;
        }

        // an FF6 target mask -> the PR units (null: the ability's default targets)
        internal static Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<BattleUnitData> TargetsOf(int mask, BattleUnitData[] units)
        {
            if (mask == 0) return null;
            var list = new List<BattleUnitData>();
            for (int i = 0; i < 10; i++)
                if ((mask & SnesAi.MaskOf(i)) != 0 && units[i] != null && !IsDead(units[i])) list.Add(units[i]);
            return list.Count == 0 ? null : new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<BattleUnitData>(list.ToArray());
        }

        // variable / switch changes: $00-$23 the battle's, from $24 the monster's own byte
        static void ApplyVars(Fight f, SnesAiMonster m, SnesAiAction a)
        {
            if (a.Op == SnesAiOp.ChangeVar)
            {
                if (SnesAi.IsBattleVar(a.B1)) f.Vars[a.B1] = SnesAi.ChangeVar(f.Vars[a.B1], a.B2);
                else m.Var = SnesAi.ChangeVar(m.Var, a.B2);
            }
            else if (a.Op == SnesAiOp.ChangeSwitch)
            {
                if (SnesAi.IsBattleVar(a.B2)) f.Vars[a.B2] = SnesAi.ChangeSwitch(f.Vars[a.B2], a.B1, a.B3);
                else m.Var = SnesAi.ChangeSwitch(m.Var, a.B1, a.B3);
            }
            SaveEventBits(f, a.Op == SnesAiOp.ChangeVar ? a.B1 : a.B2);
        }

        // the SNES's battle event bits on their PR flags (SnesAiData.EventBits): read into the battle's vars
        // when the fight starts (C2/2437), written back as a script changes them (the SNES at the battle's
        // end, C2/49D7: the scene after the fight reads them either way)
        static void LoadEventBits(Fight f)
        {
            var bits = D?.EventBits;
            if (bits == null || bits.Count == 0) return;
            try
            {
                var ds = Last.Interpreter.DataStorage.Instance;
                if (ds == null) return;
                foreach (var (v, mask, cat, index) in bits)
                    f.Vars[v] = (byte)(ds.Get(cat, index) != 0 ? f.Vars[v] | mask : f.Vars[v] & ~mask);
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-event-bits", e); }
        }

        static void SaveEventBits(Fight f, int var)
        {
            var bits = D?.EventBits;
            if (bits == null || bits.Count == 0 || !SnesAi.IsBattleVar(var)) return;
            try
            {
                var ds = Last.Interpreter.DataStorage.Instance;
                if (ds == null) return;
                foreach (var (v, mask, cat, index) in bits)
                    if (v == var)
                    {
                        int on = (f.Vars[v] & mask) != 0 ? 1 : 0;
                        if (ds.Get(cat, index) != on)
                        {
                            ds.Set(cat, index, on);
                            Log($": battle event bit (var {v:x2} mask {mask:x2}) -> {cat} {index} = {on}");
                        }
                    }
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-event-bits", e); }
        }

        // FB misc effects the battle can do here (C2/1E5E MiscAIEffectTbl, read off the ROM 2026-11-20): timers;
        // with the mod's ScriptStatusEffects a status set/cleared on itself (0B/0C: status index 0-31, 0B 07
        // = Wound: it dies), the battle's end (02, 09: as "everyone dies like a boss"), a target made
        // invincible / vulnerable (01/05: $3A3C, the SNES zeroes its damage: C2/13B0), monsters made
        // targetable / untargetable (06/07: $2F46, what CheckTargetsPresent allows: the PR's NotTargeting)
        // and itself hidden (0D: status 4 bit 5, removed from battle: as F5's hide); the rest is logged
        static void ApplyMisc(Fight f, int slot, SnesAiAction a, BattleUnitData me, List<SnesAiAction> entries, BattleUnitData[] units)
        {
            bool status = Mod != null && Mod.ScriptStatusEffects;
            var ed = me?.TryCast<BattleEnemyData>();
            var ec = BattlePlugManager.Instance()?.EventCommand;
            switch (a.B1)
            {
                case 0x00: f.MonsterTime[slot] = 0; return;   // reset this monster's timer
                case 0x04: f.BattleTime = 0; return;          // reset the battle timer
                case 0x02 when status:
                case 0x09 when status:
                    // Keep this distinct from F5's animated erase-all, but let the same scene filters apply.
                    entries.Add(new SnesAiAction { Op = SnesAiOp.Misc, B1 = a.B1, B2 = 5, B3 = 0xFF });
                    return;
                case 0x0B when status && ed != null && a.B2 == 7:
                    f.PendingKill.Add(ed.UniqueId);            // after this pass (Update): the game's death
                    return;
                case 0x0B when status && ed != null && a.B2 < 32 && StatusCondition[a.B2] > 0:
                    ec?.AddConditionEnemy(ed.UniqueId, StatusCondition[a.B2]);
                    return;
                case 0x0C when status && ed != null && a.B2 < 32 && StatusCondition[a.B2] > 0:
                    Lift(ec, ed, StatusCondition[a.B2]);
                    return;
                case 0x01 when status:
                case 0x05 when status:
                    {
                        int mask = SnesAi.Target(new View(f, units), 4 + slot, a.B2, false, D?.Rules);
                        var did = new List<string>();
                        for (int u = 0; u < 10; u++)
                        {
                            if ((mask & SnesAi.MaskOf(u)) == 0 || units[u] == null) continue;
                            var p = units[u].BattleUnitDataInfo?.Parameter;
                            if (a.B1 == 0x01 && p != null) f.Invincible[units[u].Pointer] = Math.Max(1, p.CurrentHP);
                            else f.Invincible.Remove(units[u].Pointer);
                            did.Add(u.ToString());
                        }
                        if (Verbose) Log($": units [{string.Join(" ", did)}] {(a.B1 == 0x01 ? "invincible" : "vulnerable again")} (FB {a.B1:x2} {a.B2:x2})");
                        return;
                    }
                case 0x06 when status:
                case 0x07 when status:
                    {
                        // An explicit slot restored earlier this pass may not have a PR entity yet.
                        int entrySlot = a.B2 - 0x30;
                        if ((uint)entrySlot < 6 && units[4 + entrySlot] == null)
                        {
                            int bit = 1 << entrySlot;
                            int index = entries.FindLastIndex(entry =>
                                entry.Op == SnesAiOp.EntryExit && (entry.B2 == 0 || entry.B2 == 2) && (entry.B3 & bit) != 0);
                            if (index >= 0)
                            {
                                var entry = entries[index];
                                if (a.B1 == 0x07) entry.UntargetableEntrySlots |= bit;
                                else entry.UntargetableEntrySlots &= ~bit;
                                entries[index] = entry;
                                return;
                            }
                        }
                        int mask = SnesAi.Target(new View(f, units), 4 + slot, a.B2, false, D?.Rules);
                        var did = new List<string>();
                        for (int u = 4; u < 10; u++)
                        {
                            var x = units[u]?.TryCast<BattleEnemyData>();
                            if ((mask & SnesAi.MaskOf(u)) == 0 || x == null || ec == null) continue;
                            if (a.B1 == 0x07) { if (!HasCondition(x, NotTargeting)) ec.AddConditionEnemy(x.UniqueId, NotTargeting); }
                            else
                            {
                                Lift(ec, x, NotTargeting);
                                Lift(ec, x, 625);
                                // Give the queued recovery time to land after the script re-enables the unit.
                                if (f.AtZero.ContainsKey(x.UniqueId)) f.AtZero[x.UniqueId] = f.ZeroClock;
                            }
                            did.Add((u - 4).ToString());
                        }
                        if (Verbose) Log($": monster slots [{string.Join(" ", did)}] {(a.B1 == 0x06 ? "targetable" : "untargetable")} (FB {a.B1:x2} {a.B2:x2})");
                        return;
                    }
                case 0x0D when status:
                    entries.Add(new SnesAiAction { Op = SnesAiOp.EntryExit, B1 = 0, B2 = 3, B3 = 1 << slot });
                    return;
            }
            if (Seen.Add($"misc {a.B1:x2} {a.B2:x2}")) Log($": misc effect {a.B1:x2} {a.B2:x2} not done yet");
        }

        internal const int NotTargeting = 667;   // ConditionType.NotTargeting (condition 76: attack_target 1)

        // EventCommand.RecoveryConditionEnemy takes a condition's id (its master Condition row), not its type
        // as AddConditionEnemy does (decompiled 2026-11-20; Escape is 3 both ways): ids by type from the master
        static Dictionary<int, int> conditionIds;
        internal static int ConditionId(int type)
        {
            if (conditionIds == null)
            {
                var map = new Dictionary<int, int>();
                try
                {
                    var all = Last.Data.Master.MasterManager.Instance?.GetList<Last.Data.Master.Condition>();
                    if (all != null)
                        foreach (var kv in all)
                            if (kv.Value != null && !map.ContainsKey(kv.Value.ConditionType)) map[kv.Value.ConditionType] = kv.Value.Id;
                }
                catch (Exception e) { Hooks.WarnOnce("enemy-ai-condition-ids", e); }
                if (map.Count == 0) return type;   // not loaded yet: try the type
                conditionIds = map;
            }
            return conditionIds.TryGetValue(type, out int id) ? id : type;
        }

        internal static void Lift(EventCommand ec, BattleEnemyData unit, int type)
        {
            if (ec != null && unit != null && HasCondition(unit, type)) ec.RecoveryConditionEnemy(unit.UniqueId, ConditionId(type));
        }

        // FB 01's invincible units keep their HP (UpdateConditionHp_Prefix puts back what a hit took); a heal
        // raises what they keep
        static void KeepInvincible(Fight f)
        {
            if (f.Invincible.Count == 0) return;
            foreach (var u in Units())
            {
                if (u == null || !f.Invincible.TryGetValue(u.Pointer, out int keep)) continue;
                var p = u.BattleUnitDataInfo?.Parameter;
                if (p != null && p.CurrentHP > keep) f.Invincible[u.Pointer] = p.CurrentHP;
            }
        }

        // a SNES battle event (F7) the mod answers with the PR monster mode its battle script reads
        // (GetEnemyMode: EnemyCharacterParameter.CurrentMode, what the PR AI's ModeSet writes). GetEnemyMode
        // reads the monster in one formation cell (its operand); a mod's fight with copies of the monster that
        // move among slots (an Ultros in the Esper Cave, 4 slots) may have another copy there, so every
        // copy of it in the fight takes the mode
        static void BattleEvent(Fight f, int snesId, int ev, BattleUnitData me, BattleUnitData[] units)
        {
            var d = D;
            if (d != null && d.EventModes.TryGetValue(snesId, out var modes) && modes.TryGetValue(ev, out int mode))
            {
                var ep = me?.BattleUnitDataInfo?.Parameter?.TryCast<Last.Data.EnemyCharacterParameter>();
                if (ep != null) ep.CurrentMode = mode;
                int copies = 0;
                for (int u = 4; u < units.Length; u++)
                {
                    var x = units[u]?.TryCast<BattleEnemyData>();
                    if (x == null || x.Pointer == me?.Pointer || !f.SnesId.TryGetValue(x.UniqueId, out int sid) || sid != snesId) continue;
                    var xp = x.BattleUnitDataInfo?.Parameter?.TryCast<Last.Data.EnemyCharacterParameter>();
                    if (xp != null) { xp.CurrentMode = mode; copies++; }
                }
                if (Verbose) Log($": monster {snesId}: battle event {ev:x2} -> its PR mode {mode}{(ep == null ? " (no enemy parameter!)" : "")}" +
                                 (copies > 0 ? $" (and {copies} copies of it)" : ""));
                return;
            }
            if (Seen.Add($"event {snesId} {ev}")) Log($": monster {snesId}: battle event {ev:x2} left to the PR's battle script");
        }

        internal static readonly HashSet<string> Seen = new HashSet<string>();
    }
}
