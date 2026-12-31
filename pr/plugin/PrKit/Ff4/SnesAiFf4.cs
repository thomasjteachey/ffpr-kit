#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using PrKit.Ai;

namespace PrKit.Ff4
{
    // FF IV's SNES monster AI as a SnesAiPort dialect (battle/ai.asm, ai_cond.asm, retal.asm in the FF IV disassembly;
    // tools/ff4_ai.py writes the data). Per monster: a script of (condition script, action script) pairs; a turn takes the
    // first pair whose conditions hold (condition script 0: always) and plays its action script one chunk per turn
    // (a chunk ends at FE; FF ends the script and it starts over; changing pairs restarts the new one). A chunk's first
    // command is the act (attacks < C0 are C2 "magic" with the attack id, the last attack byte naming it); E8-EF change
    // stats (SnesMonsters does it), F3 the song, F4-F7 the battle's four shared variables, F9 the target, F1/F2 show a
    // battle line. FD .. FB .. FC is one turn of several acts: the next one comes as soon as the last is over (the SNES
    // sets the gauge to one tick), and nobody is countered until then. Counters: the counter script's first passing pair,
    // its whole action script at once, after every hit. Every hit a monster takes goes on its retaliation record
    // (attacker, command, element), which main and counter conditions read all battle. Without F9 the attack's own
    // target type decides (SetMonsterTarget). A monster ten levels under the whole party may run instead.
    // F0 is another picture of a boss: the PR has acts that change it, and one comes before what else the turn does.
    // "scenes" are attacks that put somebody on the screen (the last fight's helpers): they stay until "scene_over", for which the
    // same ability is played once more, as the PR's own scripts do (tools/ff4_helpers.py).
    public sealed class SnesAiFf4 : ISnesAiDialect
    {
        public static void Register() => SnesAiPort.Register("ff4", () => new SnesAiFf4());

        byte[][] scripts, condScripts, conds, actions, actionsMoon;
        int[] condHp;
        readonly Dictionary<int, (int Snes, int Main, int Counter)> monsters = new Dictionary<int, (int, int, int)>();
        readonly Dictionary<int, int> abilities = new Dictionary<int, int>();   // SNES attack -> PR ability
        readonly Dictionary<int, int> commands = new Dictionary<int, int>();    // SNES command byte -> PR ability
        readonly Dictionary<int, string> lines = new Dictionary<int, string>(); // battle dialog -> message key
        readonly Dictionary<int, int> charIds = new Dictionary<int, int>();     // SNES member number (the same person has several) -> PR character status
        readonly HashSet<int> runs = new HashSet<int>(), moonMaps = new HashSet<int>(), scenes = new HashSet<int>();
        int sceneOver = -1;
        readonly int[][] status = new int[4][];                                  // status byte, bit -> PR condition (-1)
        readonly Dictionary<int, int> songs = new Dictionary<int, int>(), species = new Dictionary<int, int>(), flees = new Dictionary<int, int>();
        byte[] targeting = Array.Empty<byte>();                                  // SNES attack -> the first byte of its record
        byte[][] stats = Array.Empty<byte[]>();                                  // E9-EB: hits, rate, base
        int nothing = 226, fight = 1, flee;
        readonly Dictionary<int, int> fights = new Dictionary<int, int>();       // the plain blow of a monster that has another
        readonly Dictionary<int, int> pictures = new Dictionary<int, int>();     // F0's number -> the PR ability that shows it
        readonly Dictionary<int, int> back = new Dictionary<int, int>();         // attack -> the ability that shows the usual picture after it
        // what a monster is told of the act that struck it: PR ability -> the command (0: a weapon's cast, part of its blow) and
        // the elements; PR item row -> the elements
        readonly Dictionary<int, (int Command, int Element)> told = new Dictionary<int, (int, int)>();
        readonly Dictionary<int, int> toldItems = new Dictionary<int, int>();
        public Func<int, int> ElementOf = _ => 0;                                // PR ability -> SNES element bits

        public string Game => "ff4";

        // Struck uses the SNES command and element tables. The remaster's attribute
        // lookup enumerates a player's weapons even when a monster struck its ally.
        public bool ReadsHitElements => false;

        static byte[] Hex(string h)
        {
            var b = new byte[h.Length / 2];
            for (int i = 0; i < b.Length; i++) b[i] = Convert.ToByte(h.Substring(2 * i, 2), 16);
            return b;
        }

        static byte[][] Rows(JsonElement d, string k) =>
            d.TryGetProperty(k, out var a) ? a.EnumerateArray().Select(x => Hex(x.GetString() ?? "")).ToArray() : Array.Empty<byte[]>();

        static int Condition(string name) =>
            Enum.TryParse<Last.Defaine.ConditionType>(name, true, out var c) ? (int)c : -1;

        public void Load(JsonElement d)
        {
            scripts = Rows(d, "scripts"); condScripts = Rows(d, "cond_scripts"); conds = Rows(d, "conds");
            actions = Rows(d, "actions"); actionsMoon = Rows(d, "actions_moon");
            condHp = d.GetProperty("cond_hp").EnumerateArray().Select(x => x.GetInt32()).ToArray();
            foreach (var p in d.GetProperty("monsters").EnumerateObject())
                monsters[int.Parse(p.Name)] = (p.Value[0].GetInt32(), p.Value[1].GetInt32(), p.Value[2].GetInt32());
            foreach (var p in d.GetProperty("abilities").EnumerateObject()) abilities[int.Parse(p.Name)] = p.Value.GetInt32();
            if (d.TryGetProperty("commands", out var cm)) foreach (var p in cm.EnumerateObject()) commands[int.Parse(p.Name)] = p.Value.GetInt32();
            foreach (var p in d.GetProperty("lines").EnumerateObject()) lines[int.Parse(p.Name)] = p.Value.GetString();
            if (d.TryGetProperty("characters", out var ch)) foreach (var p in ch.EnumerateObject()) charIds[int.Parse(p.Name)] = p.Value.GetInt32();
            foreach (var x in d.GetProperty("run").EnumerateArray()) runs.Add(x.GetInt32());
            if (d.TryGetProperty("scenes", out var sn)) foreach (var x in sn.EnumerateArray()) scenes.Add(x.GetInt32());
            sceneOver = d.TryGetProperty("scene_over", out var so) ? so.GetInt32() : -1;
            if (d.TryGetProperty("moon_maps", out var mm)) foreach (var x in mm.EnumerateArray()) moonMaps.Add(x.GetInt32());
            foreach (var (table, name) in new[] { (songs, "songs"), (species, "species"), (flees, "flees"), (fights, "fights"), (pictures, "pictures"), (back, "pictures_after") })
                if (d.TryGetProperty(name, out var map)) foreach (var p in map.EnumerateObject()) table[int.Parse(p.Name)] = p.Value.GetInt32();
            if (d.TryGetProperty("targeting", out var tg)) targeting = Hex(tg.GetString() ?? "");
            stats = Rows(d, "stats");
            flee = d.TryGetProperty("flee", out var fl) ? fl.GetInt32() : 0;
            SnesAiPort.Changer = Change;
            if (d.TryGetProperty("struck", out var sk)) foreach (var p in sk.EnumerateObject()) told[int.Parse(p.Name)] = (p.Value[0].GetInt32(), p.Value[1].GetInt32());
            if (d.TryGetProperty("struck_items", out var si)) foreach (var p in si.EnumerateObject()) toldItems[int.Parse(p.Name)] = p.Value.GetInt32();
            nothing = d.TryGetProperty("nothing", out var n) ? n.GetInt32() : nothing;
            fight = d.TryGetProperty("fight", out var f) ? f.GetInt32() : fight;
            for (int k = 0; k < 4; k++) status[k] = Enumerable.Repeat(-1, 8).ToArray();
            if (d.TryGetProperty("status", out var st))
                foreach (var p in st.EnumerateObject())   // "byte.bit": condition name
                {
                    var parts = p.Name.Split('.');
                    if (parts.Length == 2 && int.TryParse(parts[0], out int sb) && int.TryParse(parts[1], out int bit) && sb >= 0 && sb < 4 && bit >= 0 && bit < 8)
                        status[sb][bit] = Condition(p.Value.GetString());
                }
            ElementOf = ability =>
            {
                try
                {
                    int attr = PrKit.Master.Get<Last.Data.Master.Ability>(ability)?.AttributeId ?? 0;
                    return attr is >= 1 and <= 6 ? 1 << (attr - 1) : 0;      // fire, ice, lightning, dark, holy, air
                }
                catch { return 0; }
            };
        }

        public bool Runs(int prMonster) => runs.Contains(prMonster);

        // ---- per battle ----------------------------------------------------------------------------------------
        sealed class Mon
        {
            public int Pair = -1, Ptr, ChainRest = -1;
            public byte[] AfterChain;
            public readonly List<(SnesAiUnit Attacker, int Command, int Element)> Retal = new List<(SnesAiUnit, int, int)>();
            public bool Damaged;
            public int Shown = -1, Back;     // where the chunk stands whose picture has just been shown; the picture to go back to
        }

        sealed class State
        {
            public readonly byte[] Vars = new byte[4];
            public readonly Dictionary<SnesAiUnit, Mon> Mons = new Dictionary<SnesAiUnit, Mon>();
            public bool Moon;
            public SnesAiUnit Chain;      // whose turn goes on
            public int Scene;             // the ability that shows who is on the screen now
        }

        State S(SnesAiBattle b) => b.Get<State>("ff4");
        Mon M(SnesAiBattle b, SnesAiUnit u)
        {
            var s = S(b);
            if (!s.Mons.TryGetValue(u, out var m)) s.Mons[u] = m = new Mon();
            return m;
        }

        public void Start(SnesAiBattle b)
        {
            S(b).Moon = moonMaps.Contains(b.PrMap);
        }

        int SnesId(SnesAiUnit u) => monsters.TryGetValue(u.PrId, out var m) ? m.Snes : -1;
        SnesAiUnit Member(List<SnesAiUnit> chars, int number) => charIds.TryGetValue(number, out int id) ? chars.FirstOrDefault(u => u.PrId == id) : null;

        bool Status(SnesAiUnit u, int b, int mask)
        {
            for (int bit = 0; bit < 8; bit++)
            {
                if ((mask & (1 << bit)) == 0) continue;
                int c = status[b][bit];
                if (b == 3 && bit == 0 && u.Alive && u.Hp * 8 <= u.MaxHp) return true;   // Critical: low HP
                if (b == 0 && bit == 7 && !u.Alive) return true;                          // Swoon
                if (c >= 0 && u.Has(c)) return true;
            }
            return false;
        }

        bool Valid(SnesAiUnit u) => u != null && u.Present && u.Alive && !Status(u, 0, 0xC0) && !Status(u, 2, 0x82) && !Status(u, 3, 0x80);

        List<SnesAiUnit> Chars(SnesAiBattle b) => b.PartyUnits.Where(Valid).OrderBy(u => u.Slot).ToList();
        List<SnesAiUnit> Mons(SnesAiBattle b) => b.Monsters.Where(Valid).OrderBy(Seat).ToList();

        // where a monster sits in the SNES's formation; without one, as they came
        static int Seat(SnesAiUnit u) => SnesForms.Order(u.Cell) is int n and >= 0 ? n : u.Slot;

        // the battle's monster groups: the formation's three kinds; without one, each monster in the order it first appears
        int Group(SnesAiBattle b, SnesAiUnit u)
        {
            if (SnesForms.Kind(u.Cell) is int kind and >= 0) return kind;
            var ids = b.Monsters.OrderBy(x => x.Slot).Select(x => x.PrId).Distinct().ToList();
            return ids.IndexOf(u.PrId);
        }

        int LivingOfGroup(SnesAiBattle b, int g) => b.Monsters.Count(x => x.Alive && Group(b, x) == g);
        int Living(SnesAiBattle b) => b.Monsters.Count(x => x.Alive);

        // GetAICondTarget
        List<SnesAiUnit> CondTargets(SnesAiBattle b, SnesAiUnit self, int code)
        {
            int c = code & 0x7F;
            if (c <= 0x15)
            {
                if ((code & 0x80) != 0) return new List<SnesAiUnit>();
                var x = Member(Chars(b), code);
                return x == null ? new List<SnesAiUnit>() : new List<SnesAiUnit> { x };
            }
            switch (c)
            {
                case 0x16: return b.Monsters.Where(u => u.Alive && Group(b, u) == Group(b, self)).ToList();
                case 0x17: return new List<SnesAiUnit> { self };
                case 0x18: case 0x19: case 0x2E: return Chars(b);
                case 0x1A: case 0x25: return Mons(b).Where(u => Group(b, u) == 0).ToList();
                case 0x1B: case 0x26: return Mons(b).Where(u => Group(b, u) == 1).ToList();
                case 0x1C: case 0x27: return Mons(b).Where(u => Group(b, u) == 2).ToList();
                case 0x1D: return Chars(b).Concat(Mons(b)).ToList();
                case 0x1E: return Chars(b).Concat(Mons(b)).Where(u => u != self).ToList();
                case 0x1F: case 0x24: case 0x2F: return Mons(b);
                case 0x20: case 0x23: return Mons(b).Where(u => u != self).ToList();
                case 0x21: case 0x28: return Chars(b).Where(u => !u.BackRow).ToList();
                case 0x22: case 0x29: return Chars(b).Where(u => u.BackRow).ToList();
                default: return new List<SnesAiUnit>();
            }
        }

        bool Check(SnesAiBattle b, SnesAiUnit self, byte[] r, List<string> why)
        {
            int t = r[0], tgt = r[1], b2 = r[2], b3 = r[3];
            bool all = (tgt & 0x80) != 0;
            bool Set(Func<SnesAiUnit, bool> match)
            {
                var set = CondTargets(b, self, tgt);
                if (set.Count == 0) return false;
                return all ? set.All(match) : set.Any(match);
            }
            var me = M(b, self);
            bool ok;
            switch (t)
            {
                case 0: ok = b2 < 4 && Set(u => Status(u, b2, b3)); break;
                case 1:
                    {
                        int thr = b3 < condHp.Length ? condHp[b3] : 0;
                        ok = Set(u => thr == 0xFFFF ? u.Hp != u.MaxHp : u.Hp <= thr);
                        break;
                    }
                case 2: ok = b2 < 4 && S(b).Vars[b2] == b3; break;
                case 3:
                    {
                        var set = CondTargets(b, self, tgt);
                        ok = b2 == 0 ? set.Count > 0 : b2 == 1 ? set.Count == 0 : set.Count > 0 && Chars(b).Count == 1;
                        break;
                    }
                case 4:
                    {
                        var of = b.Monsters.Where(u => u.Alive && SnesId(u) == b3).ToList();
                        int rr = of.Count == 0 ? 1 : of.Count == Living(b) ? 2 : 0;
                        ok = b2 == rr;
                        break;
                    }
                case 5: ok = b.Party - 1 == (b2 << 8 | b3); break;
                case 6: ok = LivingOfGroup(b, Group(b, self)) == Living(b); break;
                case 7:
                    {
                        if (me.Retal.Count == 0) { ok = false; break; }
                        var e = me.Retal[me.Retal.Count - 1];
                        var set = CondTargets(b, self, tgt);
                        ok = e.Attacker != null && set.Contains(e.Attacker) && e.Command == b2 && (b3 == 0 || (e.Element & b3) != 0);
                        break;
                    }
                case 8:
                    {
                        int first = me.Retal.FindIndex(e => e.Command == b2);
                        ok = first >= 0 && (b3 == 0 || me.Retal.Skip(first).Any(e => (e.Element & b3) != 0));
                        break;
                    }
                case 9: ok = false; break;
                case 10: ok = me.Damaged; break;
                case 11: ok = Living(b) == 1; break;
                default: ok = false; break;
            }
            why.Add($"c{t}:{tgt:X2},{b2:X2},{b3:X2}={(ok ? 1 : 0)}");
            return ok;
        }

        // the first pair of a script whose conditions all hold (main: condition script 0 always holds)
        int Choose(SnesAiBattle b, SnesAiUnit self, int script, bool main, List<string> why)
        {
            var s = script < scripts.Length ? scripts[script] : Array.Empty<byte>();
            for (int k = 0; 2 * k + 1 < s.Length && s[2 * k] != 0xFF; k++)
            {
                int cs = s[2 * k];
                if (main && cs == 0) return k;
                var list = cs < condScripts.Length ? condScripts[cs] : Array.Empty<byte>();
                bool pass = true;
                int n = 0;
                for (; n < 4 && n < list.Length && list[n] != 0xFF; n++)
                {
                    int id = list[n];
                    if (id >= conds.Length || !Check(b, self, conds[id], why)) { pass = false; break; }
                }
                if (pass && n > 0) return k;
            }
            return -1;
        }

        int ActionOf(int script, int pair) => scripts[script][2 * pair + 1];

        byte[] Action(SnesAiBattle b, int id)
        {
            var t = S(b).Moon ? actionsMoon : actions;
            return id < t.Length ? t[id] : new byte[] { 0xFF };
        }

        int Ability(int attack)
        {
            if (attack >= 0x31 && attack < 0x5F) attack -= 0x30;   // the all-target forms of spells 1-0x2E
            return abilities.TryGetValue(attack, out int a) ? a : -1;
        }

        int Blow(SnesAiUnit u) => fights.TryGetValue(u.PrId, out int own) ? own : fight;

        SnesAiUnit Pick(SnesAiBattle b, List<SnesAiUnit> l) => l.Count == 0 ? null : l[b.Rng.Next(l.Count)];

        // SetMonsterTarget: an attack without an F9. The record's bits: 80 meant for the enemy, 40 all of them, none of
        // 80 40 20 the monster itself. The attacks 31-5E are the spells 1-2E at everyone.
        List<SnesAiUnit> Default(SnesAiBattle b, SnesAiUnit self, int attack, out int mask)
        {
            mask = 0;
            List<SnesAiUnit> chars = Chars(b), mons = Mons(b);
            List<SnesAiUnit> One(SnesAiUnit u) => u == null ? null : new List<SnesAiUnit> { u };
            bool all = attack >= 0x31 && attack < 0x5F;
            int spell = all ? attack - 0x30 : attack;
            if (attack < 0) return One(Pick(b, chars));
            if (spell >= targeting.Length) return null;
            int how = targeting[spell];
            if (attack >= 0x5F)
            {
                if ((how & 0xE0) == 0) return One(self);
                all = (how & 0x40) != 0;
            }
            var side = (how & 0x80) != 0 ? chars : mons;
            if (all) mask = side == chars ? Party : Foes;
            return all ? side : One(Pick(b, side));
        }

        // How many places the target mask of a monster's act covers, by (monster, PR ability): F8 is the whole party and FF all
        // monsters, whoever is there. 0: the act singled out who it is for
        const int Party = 5, Foes = 8;
        static readonly Dictionary<(IntPtr, int), int> masks = new Dictionary<(IntPtr, int), int>();
        internal static int Places(Last.Battle.BattleUnitData who, int ability) => who != null && masks.TryGetValue((who.Pointer, ability), out int n) ? n : 0;
        internal static bool Planned(Last.Battle.BattleUnitData who, int ability) => masks.ContainsKey((who.Pointer, ability));
        internal static void Forget() => masks.Clear();

        // E8-EF: ChangeMonsterStat
        static readonly string[] Changed = { "species", "attack", "defense", "magic defense", "speed", "strong", "magic", "weak" };

        SnesAiChange? Stat(int op, int p)
        {
            string what = Changed[op - 0xE8];
            if (op == 0xE8) return new SnesAiChange(what, species.Where(s => (p & s.Key) != 0).Select(s => s.Value).ToArray());
            if (op < 0xE9 || op > 0xEB) return new SnesAiChange(what, p);
            return p < stats.Length && stats[p].Length == 3 ? new SnesAiChange(what, stats[p].Select(x => (int)x).ToArray()) : null;
        }

        static void Change(Last.Battle.BattleUnitData u, SnesAiChange change)
        {
            var v = change.Values;
            switch (change.What)
            {
                case "species": SnesMonsters.Species(u, v); break;
                case "attack": SnesMonsters.Triple(u, 0, v); break;
                case "defense": SnesMonsters.Triple(u, 1, v); break;
                // the SNES writes the evasion rate over with the defence (03/B7C2): it stays what it was
                case "magic defense": SnesMonsters.Triple(u, 2, new[] { v[0], SnesMonsters.Of(u)?.MagicRate ?? v[1], v[2] }); break;
                case "speed":   // v tenths of the turn's length are added; from 80 on nothing is left of it but a tick
                    int agility = FighterStats.Get(u, "Agility");
                    FighterStats.Set(u, "Agility", v[0] < 0x80 ? Math.Max(1, agility * 10 / (10 + v[0])) : 255);
                    break;
                case "strong": SnesMonsters.Element(u, false, v[0]); break;
                case "weak": SnesMonsters.Element(u, true, v[0]); break;
                case "magic": FighterStats.Set(u, "Magic", v[0]); FighterStats.Set(u, "Intelligence", v[0]); break;
            }
        }

        // F9: GetAITarget (null: nothing is done instead)
        List<SnesAiUnit> AiTarget(SnesAiBattle b, SnesAiUnit self, int p)
        {
            var chars = Chars(b);
            var mons = Mons(b);
            SnesAiUnit Pick(List<SnesAiUnit> l) => l.Count == 0 ? null : l[b.Rng.Next(l.Count)];
            List<SnesAiUnit> One(SnesAiUnit u) => u == null ? null : new List<SnesAiUnit> { u };
            List<SnesAiUnit> NonEmpty(List<SnesAiUnit> l) => l.Count == 0 ? null : l;
            if (p == 0) return null;
            if (p <= 0x15) return One(Member(chars, p));
            switch (p)
            {
                case 0x16: return One(self);
                case 0x17: return mons;
                case 0x18: return Living(b) <= 1 ? null : NonEmpty(mons.Where(u => u != self).ToList());
                case 0x19: case 0x1A: case 0x1B: return NonEmpty(b.Monsters.Where(u => u.Alive && Group(b, u) == p - 0x19).ToList());
                case 0x1C: return NonEmpty(chars.Where(u => !u.BackRow).ToList());
                case 0x1D: return NonEmpty(chars.Where(u => u.BackRow).ToList());
                case 0x1E: return One(mons.FirstOrDefault(u => Status(u, 1, 0x20)));
                case 0x1F: return One(mons.FirstOrDefault(u => Status(u, 1, 0x10)));
                case 0x20: return One(mons.FirstOrDefault(u => Status(u, 1, 0x08)));
                case 0x21: return One(mons.FirstOrDefault(u => Status(u, 3, 0x01)));
                case 0x22: return One(Pick(chars.Concat(mons).ToList()));
                case 0x23: return One(Pick(chars.Concat(mons).Where(u => u != self).ToList()));
                case 0x24: return One(Pick(mons));
                case 0x25: return Living(b) <= 1 ? null : One(Pick(mons.Where(u => u != self).ToList()));
                case 0x26: return One(Pick(chars.Where(u => !u.BackRow).ToList()));
                case 0x27: return One(Pick(chars.Where(u => u.BackRow).ToList()));
                case 0x28: return chars;
                case 0x29: return NonEmpty(b.Monsters.Where(u => u.Present && !u.Alive).ToList());
                default: return null;
            }
        }

        // a chunk of action bytes -> the plan (ops applied now, as the SNES does at choose time)
        // false: its target is missing, so nothing is done in its place (a counter is off altogether)
        bool Play(SnesAiBattle b, SnesAiUnit self, byte[] chunk, SnesAiPlan plan, List<string> why, bool counter)
        {
            int cmd = -1, attack = -1;
            List<SnesAiUnit> target = null;
            bool skipped = false;
            int picture = 0, mask = 0;
            for (int i = 0; i < chunk.Length; i++)
            {
                int x = chunk[i];
                if (x == 0xFF || (!counter && x == 0xFE)) break;
                if (x < 0xC0) { attack = x; if (cmd < 0 || counter) cmd = 0xC2; continue; }
                if (x < 0xE8) { if (cmd < 0 || counter) cmd = x; continue; }
                if (x >= 0xFA) continue;   // FA, FB-FD (chain marks), FE in a counter
                int p = i + 1 < chunk.Length ? chunk[i + 1] : 0;
                i++;
                if (x >= 0xF4 && x <= 0xF7)
                {
                    var v = S(b).Vars;
                    int k = x - 0xF4, val = p & 0x3F;
                    v[k] = (byte)((p & 0xC0) == 0 ? v[k] + val : (p & 0xC0) == 0x40 ? v[k] - val : val);
                    why.Add($"var{k + 1}={v[k]}");
                }
                else if (x == 0xF9)
                {
                    target = AiTarget(b, self, p);
                    mask = p == 0x17 ? Foes : p == 0x18 ? Foes - 1 : p == 0x28 ? Party : 0;
                    if (target == null || target.Count == 0) { skipped = true; why.Add($"target {p:X2}: none, nothing instead"); break; }
                }
                else if (x == 0xF1 || x == 0xF2)
                {
                    if (lines.TryGetValue(p, out var key) && !string.IsNullOrEmpty(key)) plan.Lines.Add(key);
                }
                else if (x <= 0xEF) { if (Stat(x, p) is SnesAiChange change) plan.Changes.Add(change); }
                else if (x == 0xF3) plan.Song = songs.TryGetValue(p, out int bgm) ? bgm : -1;
                else if (pictures.TryGetValue(p, out int shows)) picture = shows;
                else why.Add($"{x:X2} {p:X2} not applied");
            }
            if (picture > 0 && !skipped && (cmd < 0 || cmd == 0xE1))
            {
                plan.Acts.Add(new SnesAiAct { Ability = picture, Targets = new List<SnesAiUnit> { self } });
                return true;
            }
            if (skipped || cmd < 0 || cmd == 0xE1) { plan.Acts.Add(new SnesAiAct { Ability = nothing }); return !skipped; }
            if (cmd == 0xC2 && (scenes.Contains(attack) || attack == sceneOver))
            {
                var s = S(b);
                int shown = attack == sceneOver ? s.Scene : Ability(attack);
                s.Scene = attack == sceneOver ? 0 : shown;
                plan.Acts.Add(new SnesAiAct { Ability = shown > 0 ? shown : nothing, Targets = new List<SnesAiUnit> { self } });
                why.Add($"scene {attack:X2} -> {shown}");
                return true;
            }
            if (cmd == 0xC5 || cmd == 0xCE) target = Chars(b);   // Dark and Kick strike everyone
            // whom a "targeting" act singled out comes before everything else (03/B68F)
            if (SnesForms.Aimed(self.Pr) is List<Last.Battle.BattleUnitData> aimed)
                (target, mask) = (b.Units.Where(u => u.Pr != null && aimed.Any(x => x.Pointer == u.Pr.Pointer)).ToList(), 0);
            if (target == null || target.Count == 0)
            {
                target = Default(b, self, cmd == 0xC2 ? attack : -1, out mask);
                if (target != null && target.Count == 0) target = null;
            }
            int ability;
            if (cmd == 0xC2) ability = Ability(attack);
            else if (cmd == 0xC0) ability = Blow(self);
            else ability = commands.TryGetValue(cmd, out int a) ? a : fight;
            if (ability < 0) { why.Add($"attack {attack:X2}: no PR ability"); ability = fight; }
            plan.Acts.Add(new SnesAiAct { Ability = ability, Targets = target });
            if (self.Pr != null) masks[(self.Pr.Pointer, ability)] = mask;
            why.Add(cmd == 0xC2 ? $"attack {attack:X2} -> {ability}" : $"command {cmd:X2} -> {ability}");
            return true;
        }

        // the SNES's own way out for a monster the party has outgrown: every member ten levels above it, by the rate it
        // evades with (of 256), not while berserk or charmed, never a boss, nor where the party can't run either
        bool Flees(SnesAiBattle b, SnesAiUnit self)
        {
            if (flee == 0 || !flees.TryGetValue(self.PrId, out int rate) || Status(self, 1, 0x0C)) return false;
            var party = b.PartyUnits.Where(u => u.Present).ToList();
            return party.Count > 0 && party.Min(u => u.Level) >= self.Level + 10 && !SnesMonsters.NoEscape && b.Rng.Next(256) < rate;
        }

        public SnesAiPlan Turn(SnesAiBattle b, SnesAiUnit self)
        {
            if (!monsters.TryGetValue(self.PrId, out var mon) || !runs.Contains(self.PrId)) return null;
            var plan = new SnesAiPlan();
            var why = new List<string>();
            var me = M(b, self);
            if (Status(self, 1, 0x04))   // Berserk: Fight a random character
            {
                plan.Acts.Add(new SnesAiAct { Ability = Blow(self) });
                plan.Trace = "berserk";
                return plan;
            }
            if (me.Back > 0)
            {
                plan.Acts.Add(new SnesAiAct { Ability = me.Back, Targets = new List<SnesAiUnit> { self } });
                me.Back = 0;
                plan.Again = me.AfterChain != null;
                S(b).Chain = plan.Again ? self : null;
                plan.Trace = "the usual picture";
                return plan;
            }
            if (me.ChainRest < 0 && me.AfterChain is byte[] response)
            {
                me.AfterChain = null;
                S(b).Chain = null;
                Play(b, self, response, plan, why, true);
                plan.Trace = $"monster {mon.Snes} counter after chain: {BitConverter.ToString(response)} | {string.Join(" ", why)}";
                return plan;
            }
            if (me.ChainRest < 0 && Flees(b, self))
            {
                plan.Acts.Add(new SnesAiAct { Ability = flee, Targets = new List<SnesAiUnit> { self } });
                plan.Trace = "runs";
                return plan;
            }
            int script = SnesMonsters.Of(self.Pr) is SnesMonsters.Monster own && own.Script >= 0 ? own.Script : mon.Main;
            byte[] act;
            if (me.ChainRest >= 0 && me.Pair >= 0)   // an FD..FC chain's next segment
            {
                act = Action(b, ActionOf(script, me.Pair));
                me.Ptr = me.ChainRest;
                me.ChainRest = -1;
            }
            else
            {
                int k = Choose(b, self, script, true, why);
                if (k < 0) { plan.Trace = "no pair: " + string.Join(" ", why); plan.Acts.Add(new SnesAiAct { Ability = nothing }); return plan; }
                if (k != me.Pair) { me.Pair = k; me.Ptr = 0; why.Add($"pair {k}"); }
                act = Action(b, ActionOf(script, k));
            }
            if (me.Ptr >= act.Length || act[me.Ptr] == 0xFF)   // the script's end: a "nothing" turn, then it starts over
            {
                me.Ptr = 0;
                plan.Acts.Add(new SnesAiAct { Ability = nothing });
                plan.Trace = $"monster {mon.Snes} script {script} pair {me.Pair}: end, starts over";
                return plan;
            }
            int start = me.Ptr, end = start;
            while (end < act.Length && act[end] != 0xFE && act[end] != 0xFF && act[end] != 0xFB && act[end] != 0xFC)
                end += act[end] >= 0xE8 && act[end] <= 0xF9 ? 2 : 1;
            int stop = Math.Min(end, act.Length - 1);
            var chunk = act.Skip(start).Take(stop - start).ToArray();
            int mark = stop < act.Length ? act[stop] : 0xFF;
            // a picture and an act in one: the picture is an act of its own, right before
            if (me.Shown != start && Picture(chunk) is int first && first > 0)
            {
                (me.Shown, me.ChainRest, plan.Again) = (start, start, true);
                S(b).Chain = self;
                plan.Acts.Add(new SnesAiAct { Ability = first, Targets = new List<SnesAiUnit> { self } });
                plan.Trace = $"monster {mon.Snes} script {script} pair {me.Pair} @{start}: picture {first}";
                return plan;
            }
            me.Shown = -1;
            if (mark == 0xFE) me.Ptr = stop + 1;
            else if (mark == 0xFF) me.Ptr = 0;
            else if (mark == 0xFB) me.ChainRest = me.Ptr = stop + 1;
            else After(act, stop + 1, me);          // FC: the last act of the turn
            Play(b, self, chunk, plan, why, false);   // a missing target costs this act only: the chain goes on (03/BB89 leaves its counter $3877 alone)
            if (me.ChainRest < 0 && chunk.LastOrDefault(x => x < 0xC0) is byte last && last > 0 && back.TryGetValue(last, out int usual)) me.Back = usual;
            plan.Again = me.ChainRest >= 0 || me.Back > 0 || me.AfterChain != null;
            S(b).Chain = plan.Again ? self : null;
            plan.Trace = $"monster {mon.Snes} script {script} pair {me.Pair} @{start}: {BitConverter.ToString(chunk)} | {string.Join(" ", why)}";
            return plan;
        }

        // the ability that shows a chunk's picture, when the chunk has an act of its own besides
        int Picture(byte[] chunk)
        {
            int shows = 0, does = -1;
            for (int i = 0; i < chunk.Length; i++)
            {
                if (chunk[i] < 0xE8) { if (does < 0) does = chunk[i]; continue; }
                if (chunk[i] > 0xF9) continue;
                if (chunk[i] == 0xF0 && i + 1 < chunk.Length && pictures.TryGetValue(chunk[i + 1], out int p)) shows = p;
                i++;
            }
            return does < 0 || does == 0xE1 ? 0 : shows;
        }

        // the script goes on behind the next FE, or from its start at its end
        static void After(byte[] act, int from, Mon me)
        {
            int i = from;
            while (i < act.Length && act[i] != 0xFE && act[i] != 0xFF) i += act[i] >= 0xE8 && act[i] <= 0xF9 ? 2 : 1;
            me.Ptr = i < act.Length && act[i] == 0xFE ? i + 1 : 0;
        }

        // a monster's own act is a blow or magic, whichever command brings the same ability for the party; an item is magic
        (int Command, int Element) Struck(SnesAiHit hit)
        {
            if (hit.Ability <= 0) return hit.Item > 0 ? (0xC2, toldItems.TryGetValue(hit.Item, out int of) ? of : 0) : (0xC0, 0);
            bool theirs = hit.Attacker?.Party == false;
            if (hit.Ability == fight || theirs && hit.Ability == Blow(hit.Attacker)) return (0xC0, 0);
            var known = told.TryGetValue(hit.Ability, out var t) ? t : (Command: 0xC2, Element: ElementOf(hit.Ability));
            return theirs ? (0xC2, known.Element) : known;
        }

        // Only the first of the monsters an act struck is told its element: the SNES clears it once it is written (AddRetal)
        bool First(SnesAiBattle b, SnesAiUnit self, SnesAiHit hit)
        {
            var struck = SnesActs.TargetsOf(hit.Attacker?.Pr);
            return struck == null || !b.Monsters.Any(m => Seat(m) < Seat(self) && m.Pr != null && struck.Contains(m.Pr.Pointer));
        }

        public SnesAiPlan Counter(SnesAiBattle b, SnesAiUnit self, SnesAiHit hit)
        {
            if (!monsters.TryGetValue(self.PrId, out var mon) || !runs.Contains(self.PrId)) return null;
            var me = M(b, self);
            // the hit goes on the record first (counters see "this attack")
            var (command, element) = Struck(hit);
            if (!First(b, self, hit)) element = 0;
            if (command == 0)
            {
                int last = me.Retal.Count - 1;
                if (last >= 0 && me.Retal[last].Attacker is SnesAiUnit by && by.Party == hit.Attacker?.Party && by.Slot == hit.Attacker?.Slot)
                {
                    me.Retal[last] = (hit.Attacker, me.Retal[last].Command, element);
                    me.Damaged |= hit.Damaged;
                    return null;                    // the blow has had its answer
                }
                command = 0xC0;
            }
            me.Retal.Add((hit.Attacker, command, element));
            if (me.Retal.Count > 4) me.Retal.RemoveAt(0);
            me.Damaged = hit.Damaged;
            int counters = SnesMonsters.Of(self.Pr) is SnesMonsters.Monster own && own.Counter >= 0 ? own.Counter : mon.Counter;
            // The remaster can release the party while a scripted turn is still running.
            // Preserve a guard-breaking item's response without interrupting the turn
            // or replaying the hit. Ordinary counters stay suppressed during chains.
            var busy = S(b).Chain;
            bool chained = busy != null && busy.Alive;
            if (chained && (busy != self || me.AfterChain != null || hit.Attacker?.Party != true ||
                            !SnesForms.PiercesGuard(hit.Item))) return null;
            if (counters == 0 || Status(self, 0, 0xC0) || Status(self, 1, 0x3C) || Status(self, 2, 0x40)) return null;
            var why = new List<string>();
            int k = Choose(b, self, counters, false, why);
            if (k < 0) return null;
            var plan = new SnesAiPlan();
            var act = Action(b, ActionOf(counters, k));
            if (chained)
            {
                me.AfterChain = act;
                SnesBattle.Tell(() => $"monster {mon.Snes} deferred counter {counters} pair {k} until chain ends");
                return null;
            }
            Play(b, self, act, plan, why, true);
            plan.Trace = $"monster {mon.Snes} counter {counters} pair {k}: {BitConverter.ToString(act)} | {string.Join(" ", why)}";
            return plan;
        }
    }
}
#endif
