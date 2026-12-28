#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using PrKit.Ai;

namespace PrKit.Ff5
{
    // FF V's SNES monster AI as a SnesAiPort dialect (battle-main.asm in the FF V disassembly: MonsterATB,
    // CheckAICondition, GetAITarget, ProcessAIScript, DispatchAICommands, CheckReactionConditions, AISpellTarget;
    // tools/ff5_ai.py writes the data; docs/ff5-monster-ai.md). Game-free: it sees SnesAiUnits, numbers and message keys.
    //  - A script is up to ten sets of conditions and actions for turns, and ten for reactions. A turn takes the first
    //    set whose conditions all hold, from its start when that is another set than last time, and plays one step of it:
    //    the FD commands up to and with the next attack, choice of three or F7 group. After the last step it starts over.
    //  - A reaction plays the first step of the first reaction set that holds. A monster that has fallen only passes the
    //    sets that begin with condition 0F.
    //  - The four variables and the sixteen event flags are the whole battle's.
    // What the SNES draws (F0, F1, F5, F8: effects, sounds, music) is not played; the trace names it.
    public sealed class SnesAiFf5 : ISnesAiDialect, ISnesAiShim
    {
        public static void Register() => SnesAiPort.Register("ff5", () => new SnesAiFf5());

        const int End = 0xFE, Stop = 0xFF, Op = 0xFD, Specialty = 0x81, Sets = 10;
        const int Jumping = 0x100;    // STATUS key of the jump (CharStruct::CmdStatus bit $10)

        sealed class Script { public byte[][][] Turns, Reactions; }   // [set][0 conditions, 1 actions]
        readonly Dictionary<int, Script> scripts = new Dictionary<int, Script>();
        readonly Dictionary<int, int> monsters = new Dictionary<int, int>(), aim = new Dictionary<int, int>(),
            attacks = new Dictionary<int, int>(), forms = new Dictionary<int, int>(), hits = new Dictionary<int, int>(),
            items = new Dictionary<int, int>(), commands = new Dictionary<int, int>(), elements = new Dictionary<int, int>(),
            people = new Dictionary<int, int>();
        readonly Dictionary<int, int[]> control = new Dictionary<int, int[]>(), special = new Dictionary<int, int[]>();
        readonly Dictionary<int, Dictionary<string, int[]>> own = new Dictionary<int, Dictionary<string, int[]>>();
        readonly Dictionary<int, Dictionary<string, int[][]>> stage = new Dictionary<int, Dictionary<string, int[][]>>();
        readonly Dictionary<int, int[][]> adds = new Dictionary<int, int[][]>();
        readonly Dictionary<int, string[]> lines = new Dictionary<int, string[]>();
        readonly Dictionary<int, (int[] Members, int Shown)> formations = new Dictionary<int, (int[], int)>();
        readonly Dictionary<int, int> status = new Dictionary<int, int>();      // byte * 8 + bit -> PR condition
        readonly HashSet<int> runs = new HashSet<int>(), leaves = new HashSet<int>(), held = new HashSet<int>();
        int nothing = 608, fight = 381, charmedFight = 721;

        public string Game => "ff5";
        public int Shim { get; private set; }           // the shim's monster_ai_script row (SnesAiPortHooks.ScriptId_Postfix)

        // ---- the package ---------------------------------------------------------------------------------------
        static byte[] Hex(string h) => Enumerable.Range(0, h.Length / 2).Select(i => Convert.ToByte(h.Substring(2 * i, 2), 16)).ToArray();
        static int[] Ints(JsonElement a) => a.EnumerateArray().Select(x => x.GetInt32()).ToArray();
        static IEnumerable<(int Key, JsonElement Value)> Rows(JsonElement d, string k) =>
            d.TryGetProperty(k, out var o) ? o.EnumerateObject().Select(p => (int.Parse(p.Name), p.Value)) : Array.Empty<(int, JsonElement)>();
        static void Fill(JsonElement d, string k, Dictionary<int, int> into) { foreach (var (key, v) in Rows(d, k)) into[key] = v.GetInt32(); }

        public void Load(JsonElement d)
        {
            Shim = d.GetProperty("script").GetInt32();
            nothing = d.GetProperty("nothing").GetInt32();
            fight = d.GetProperty("fight").GetInt32();
            charmedFight = d.GetProperty("charmed_fight").GetInt32();
            Fill(d, "monsters", monsters); Fill(d, "aim", aim); Fill(d, "attacks", attacks); Fill(d, "forms", forms);
            Fill(d, "hits", hits); Fill(d, "items", items); Fill(d, "commands", commands); Fill(d, "elements", elements); Fill(d, "people", people);
            foreach (int m in Ints(d.GetProperty("run"))) runs.Add(m);
            foreach (int a in Ints(d.GetProperty("leaves"))) leaves.Add(a);
            if (d.TryGetProperty("held", out var kept)) foreach (int m in Ints(kept)) held.Add(m);
            foreach (var (k, v) in Rows(d, "scripts"))
            {
                byte[][][] Part(string p) => v.GetProperty(p).EnumerateArray().Select(s => s.EnumerateArray().Select(x => Hex(x.GetString())).ToArray()).ToArray();
                scripts[k] = new Script { Turns = Part("t"), Reactions = Part("r") };
            }
            foreach (var (k, v) in Rows(d, "control")) control[k] = Ints(v);
            foreach (var (k, v) in Rows(d, "special")) special[k] = Ints(v);
            foreach (var (k, v) in Rows(d, "own")) own[k] = v.EnumerateObject().ToDictionary(p => p.Name, p => Ints(p.Value));
            foreach (var (k, v) in Rows(d, "stage")) stage[k] = v.EnumerateObject().ToDictionary(p => p.Name, p => p.Value.EnumerateArray().Select(Ints).ToArray());
            foreach (var (k, v) in Rows(d, "adds")) adds[k] = v.EnumerateArray().Select(Ints).ToArray();
            foreach (var (k, v) in Rows(d, "lines")) lines[k] = v.EnumerateArray().Select(x => x.GetString()).ToArray();
            foreach (var (k, v) in Rows(d, "formations")) formations[k] = (Ints(v[0]), v[1].GetInt32());
            foreach (var p in d.GetProperty("status").EnumerateObject())
            {
                var at = p.Name.Split('.');
                status[at[0] == "jump" ? Jumping : int.Parse(at[0]) * 8 + int.Parse(at[1])] = p.Value.GetInt32();
            }
        }

        public bool Runs(int prMonster) => runs.Contains(prMonster);

        // ---- a battle --------------------------------------------------------------------------------------------
        internal sealed class Mon { public int Set, At, First; }
        internal sealed class State
        {
            public readonly byte[] Vars = new byte[4], Flags = new byte[16];
            public readonly Dictionary<SnesAiUnit, Mon> Mons = new Dictionary<SnesAiUnit, Mon>();
            public readonly Dictionary<SnesAiUnit, int> Places = new Dictionary<SnesAiUnit, int>();
            public int[] Members = Enumerable.Repeat(-1, 8).ToArray();
            public int Revealed = -1;       // the monster F2 last brought in (target 27)
        }

        internal static State S(SnesAiBattle b) => b.Get<State>("ff5");
        internal static Mon M(SnesAiBattle b, SnesAiUnit u)
        {
            var s = S(b);
            if (!s.Mons.TryGetValue(u, out var m)) s.Mons[u] = m = new Mon { First = u.PrId };
            return m;
        }

        int Snes(SnesAiUnit u) => monsters.TryGetValue(u.PrId, out int id) ? id : -1;

        public void Start(SnesAiBattle b)
        {
            var s = S(b);
            if (formations.TryGetValue(b.Party, out var f)) s.Members = f.Members;
            foreach (var u in b.Monsters.OrderBy(x => x.Slot)) { M(b, u); Place(b, u, f.Members == null ? 0xFF : f.Shown); }
        }

        // the SNES battle slot (0-7) a monster stands in: its formation's first free one that holds it
        int Place(SnesAiBattle b, SnesAiUnit u, int among = 0xFF)
        {
            var s = S(b);
            if (s.Places.TryGetValue(u, out int at)) return at;
            var taken = s.Places.Where(p => p.Key.Present && p.Key.Alive).Select(p => p.Value).ToHashSet();
            int id = Snes(u);
            for (int pass = 0; pass < 3; pass++)
                for (int k = 0; k < 8; k++)
                    if (!taken.Contains(k) && (pass == 2 || s.Members[k] == id && (pass == 1 || (among >> (7 - k) & 1) != 0))) return s.Places[u] = k;
            return s.Places[u] = 7;
        }

        SnesAiUnit At(SnesAiBattle b, int place) =>
            b.Monsters.Where(u => Place(b, u) == place).OrderByDescending(u => u.Present && u.Alive).FirstOrDefault();

        // MonstersVisible: the slots of the monsters still standing, slot 0 in bit 7. One that falls is there until its
        // reaction is over (CheckMonsterDeath comes after), so a monster always counts itself.
        int Visible(SnesAiBattle b, SnesAiUnit self) => Up(b, self).Aggregate(0, (m, u) => m | 0x80 >> Place(b, u));
        IEnumerable<SnesAiUnit> Up(SnesAiBattle b, SnesAiUnit self) => b.Monsters.Where(u => Standing(u) || u == self);

        bool Status(SnesAiUnit u, int bits, int mask)
        {
            for (int bit = 0; bit < 8; bit++)
            {
                if ((mask & 1 << bit) == 0) continue;
                if (bits == 0 && bit == 7 && u.Hp <= 0) return true;
                if (bits == 3 && bit == 1 && u.Hp > 0 && u.Hp * 8 <= u.MaxHp) return true;      // critical
                if (status.TryGetValue(bits * 8 + bit, out int c) && u.Has(c)) return true;
            }
            return false;
        }

        bool Jumps(SnesAiUnit u) => status.TryGetValue(Jumping, out int c) && u.Has(c);
        bool Standing(SnesAiUnit u) => u.Present && u.Alive;
        bool Valid(SnesAiUnit u) => Standing(u) && !Status(u, 0, 0xC0) && !Status(u, 3, 0x81) && !Jumps(u);      // CheckTargetValid
        int Person(SnesAiUnit u) => people.TryGetValue(u.PrId, out int c) ? c : -1;
        static bool Woman(int person) => person == 1 || person == 3 || person == 4;       // Lenna, Faris, Krile

        // ---- GetAITarget: the units a target code names, and whether it means all of them -------------------------
        (List<SnesAiUnit> Units, bool All) Targets(SnesAiBattle b, SnesAiUnit self, int code, SnesAiUnit actor)
        {
            var party = b.PartyUnits.Where(Valid).OrderBy(u => u.Slot).ToList();
            var mons = b.Monsters.Where(Valid).OrderBy(u => Place(b, u)).ToList();
            List<SnesAiUnit> One(SnesAiUnit u) => u == null ? new List<SnesAiUnit>() : new List<SnesAiUnit> { u };
            List<SnesAiUnit> Who(IEnumerable<SnesAiUnit> of, Func<SnesAiUnit, bool> which) => of.Where(which).ToList();
            var fallen = Who(b.PartyUnits, u => u.Present && Status(u, 0, 0x80));
            if (code <= 4) return (One(party.FirstOrDefault(u => Person(u) == code)), false);
            if (code <= 0x0C) return (Who(mons, u => Place(b, u) == code - 5), false);
            switch (code)
            {
                case 0x0D: return (One(self), false);
                case 0x0E: return (Who(mons, u => u != self), true);
                case 0x0F: return (mons, true);
                case 0x10: return (Who(mons, u => u != self), false);
                case 0x11: return (mons, false);
                case 0x12: case 0x14: return (Who(party, u => !u.BackRow), code == 0x12);
                case 0x13: case 0x15: return (Who(party, u => u.BackRow), code == 0x13);
                case 0x16: case 0x18: return (Who(party, u => Woman(Person(u))), code == 0x16);
                case 0x17: case 0x19: return (Who(party, u => !Woman(Person(u))), code == 0x17);
                case 0x1A: case 0x1B: return (fallen, code == 0x1A);
                case 0x1C: case 0x1D: return (Who(mons, u => Status(u, 2, 0x80)), code == 0x1C);
                case 0x1E: case 0x1F: return (Who(mons, u => Status(u, 3, 0x02)), code == 0x1E);
                case 0x20: case 0x21: return (Who(mons, u => u.Hp <= u.MaxHp / 2), code == 0x20);
                case 0x22: return (Who(party, u => Status(u, 2, 0x80)), false);
                case 0x23: case 0x24: return (party, code == 0x23);
                case 0x25: case 0x26: return (Who(b.Monsters, u => u.Hp <= 0 && !Status(u, 0, 0x40) && !Status(u, 3, 0x81)), code == 0x25);
                case 0x27: return (Who(mons, u => u != self && (S(b).Revealed < 0 || Place(b, u) == S(b).Revealed)).Take(1).ToList(), false);
                case 0x28: case 0x29: case 0x2A: case 0x2B: case 0x2C:
                    return (Who(b.PartyUnits, u => Standing(u) && Jumps(u) && Person(u) == code - 0x28), false);
                case 0x2D: return (One(actor), false);
                case 0x2E: return (Who(b.PartyUnits, u => u.Present && (S(b).Flags[3] >> (7 - u.Slot) & 1) != 0), true);
                case 0x2F: case 0x30: case 0x31: case 0x32: return (Who(fallen, u => Person(u) == code - 0x2F), false);
                default: return (new List<SnesAiUnit>(), false);
            }
        }

        // ---- CheckAICondition ------------------------------------------------------------------------------------
        // hit: what the monster reacts to; null on its turn. fallen: it has none of its HP left (a reaction)
        bool Holds(SnesAiBattle b, SnesAiUnit self, byte[] c, int at, SnesAiHit hit, bool fallen, ref bool seen)
        {
            int B(int k) => at + k < c.Length ? c[at + k] : 0;
            int what = c[at] >= 0x13 ? 0 : c[at], p1 = B(1), p2 = B(2), p3 = B(3);
            if (hit != null && !seen && fallen != (what == 0x0F)) return false;
            bool Of(Func<SnesAiUnit, bool> match)
            {
                var (units, all) = Targets(b, self, p1, hit?.Attacker);
                int n = units.Count(match);
                return n > 0 && (!all || n == units.Count);
            }
            bool Is(bool match) => match != (p1 != 0);         // operand 1 turns the test round
            bool By(int bits)       // hit by the command operand 2 names (7: any), with one of operand 3's bits
            {
                if (p2 != 7)
                {
                    if (p1 != 0) return hit.Command != p2;
                    if (hit.Command != p2) return false;
                }
                return p1 != 0 ? (bits & p3) == 0 : p3 == 0 || (bits & p3) != 0;
            }
            switch (what)
            {
                case 0x00: return true;
                case 0x01: return p2 > 3 || Of(u => Status(u, p2, p3));
                case 0x02: return Of(u => u.Hp < (p2 | p3 << 8));
                case 0x03: return p2 < 4 && S(b).Vars[p2] == p3;
                case 0x04:
                    {
                        var up = Up(b, self).ToList();
                        return p2 == 0 ? up.Count == 1 : up.All(u => Snes(u) == Snes(self));
                    }
                case 0x05: return Is(Visible(b, self) == p3);
                case 0x06: return hit != null && By(Element(hit));
                case 0x07: return hit != null && By(0);         // the attack's category: no script asks for one
                case 0x08: return hit != null && Is(Attack(hit) == p2);
                case 0x09: return hit != null && Is(items.TryGetValue(hit.Item, out int item) && item == p2);
                case 0x0A: return false;                        // how many it was made at: no script asks (ff5_ai.py: problems)
                case 0x0B: return p2 == 0x1E && Of(u => Jumps(u) == ((p3 & 0x10) != 0));     // CmdStatus: the one byte scripts ask for
                case 0x0C: return true;
                case 0x0D:
                    {
                        if (p2 > 15) return false;
                        if (p2 != 3) return (S(b).Flags[p2] & p3) != 0;
                        int who = b.PartyUnits.Where(u => (S(b).Flags[3] >> (7 - u.Slot) & 1) != 0 && Person(u) >= 0).Aggregate(0, (m, u) => m | 0x80 >> Person(u));
                        return (who & p3) != 0;
                    }
                case 0x0E: return hit != null && hit.Damaged;
                case 0x0F: seen = true; return true;
                case 0x10: return b.PartyUnits.Count(u => Standing(u) && !Status(u, 0, 0xC2)) == 1;
                case 0x11: { int a = hit == null ? -1 : Attack(hit); return hit != null && hit.Command == 0x2B && a >= 0x48 && a < 0x57; }
                case 0x12: return !b.PartyUnits.Any(u => Woman(Person(u)) && Standing(u) && !Status(u, 3, 0x81) && !Jumps(u));
                default: return false;
            }
        }

        int Attack(SnesAiHit hit) => hits.TryGetValue(hit.Ability, out int a) ? a : -1;
        int Element(SnesAiHit hit) => hit.Elements == null ? 0 : hit.Elements.Aggregate(0, (m, e) => m | (elements.TryGetValue(e, out int x) ? x : 0));

        // the first set whose conditions all hold, or -1. A set of no conditions holds on a turn, and ends the search for
        // a reaction (CheckReactionConditions returns before it notes anything as met)
        int Choose(SnesAiBattle b, SnesAiUnit self, byte[][][] sets, SnesAiHit hit, bool fallen, List<string> why)
        {
            bool seen = false;          // AISkipDeadCheck: a 0F condition was met, in this set or one before it
            for (int k = 0; k < sets.Length; k++)
            {
                var c = sets[k][0];
                if (hit != null && (c[0] == 0 || c[0] == End)) return -1;
                bool ok = true;
                for (int at = 0; ok && at < c.Length && c[at] != 0 && c[at] != End; at += 4) ok = Holds(b, self, c, at, hit, fallen, ref seen);
                if (ok) { why.Add($"set {k} [{BitConverter.ToString(c)}]"); return k; }
            }
            return -1;
        }

        // ---- the script's bytes: one step ------------------------------------------------------------------------
        // ProcessAIScript: the bytes from `at` to the end of the step, and where the next begins (0: the script's start)
        static (byte[] Step, int Next) Step(byte[] acts, int at)
        {
            var s = new List<byte>();
            byte B(int k) => k < acts.Length ? acts[k] : (byte)Stop;
            while (true)
            {
                byte x = B(at++);
                s.Add(x);
                if (x == End || x == Stop) return (s.ToArray(), 0);
                if (x != Op) break;
                byte op = B(at++);
                s.Add(op); s.Add(B(at)); s.Add(B(at + 1));
                at += 2;
                if (op == 0xF7)
                {
                    int n = Math.Max(1, (int)s[s.Count - 2]);
                    for (int k = 0; k < n; k++) s.Add(B(at++));
                    byte last = s[s.Count - 1];
                    if (last == End || last == Stop) return (s.ToArray(), 0);
                    return (s.ToArray(), at);
                }
                if (op < 0xF0) break;
            }
            return (s.ToArray(), B(at) == End || B(at) == Stop ? 0 : at);
        }

        // ---- DispatchAICommands: a step as acts ------------------------------------------------------------------
        void Play(SnesAiBattle b, SnesAiUnit self, byte[] step, string where, SnesAiUnit actor, bool charmed, SnesAiPlan plan, List<string> why)
        {
            var s = S(b);
            List<SnesAiUnit> target = null;
            var said = new List<string>();
            void Add(int ability, List<SnesAiUnit> at)
            {
                plan.Acts.Add(new SnesAiAct { Ability = ability, Targets = at, Lines = said.Count > 0 ? said : null });
                said = new List<string>();
            }
            for (int i = 0; i < step.Length && step[i] != End && step[i] != Stop;)
            {
                int attack = step[i];
                if (attack == Op)
                {
                    int op = i + 1 < step.Length ? step[i + 1] : Stop, p1 = i + 2 < step.Length ? step[i + 2] : 0, p2 = i + 3 < step.Length ? step[i + 3] : 0;
                    i += 4;
                    if (op < 0xF0) attack = b.Rng.Next(3) switch { 0 => op, 1 => p1, _ => p2 };
                    else
                    {
                        switch (op)
                        {
                            case 0xF2: Show(b, self, p1, p2, Add, why); break;
                            case 0xF3:
                                {
                                    var (units, all) = Targets(b, self, p1, actor);
                                    if (units.Count == 0) why.Add($"target {p1:X2}: none");      // the one before stands
                                    else target = all ? units : new List<SnesAiUnit> { units[b.Rng.Next(units.Count)] };
                                    break;
                                }
                            case 0xF4: if (p1 < 4) { s.Vars[p1] = (byte)p2; why.Add($"var{p1}={p2}"); } break;
                            case 0xF6: if (lines.TryGetValue(p2, out var keys)) said.AddRange(keys); break;
                            case 0xF9: if (p1 < 16) { s.Flags[p1] |= (byte)p2; why.Add($"flag {p1}|={p2:X2}"); } break;
                            case 0xF7: break;
                            default: why.Add($"{op:X2} {p1:X2} {p2:X2} not played"); break;
                        }
                        continue;
                    }
                }
                else i++;
                foreach (int ability in Abilities(self, where, attack, charmed))
                {
                    if (ability == 0) continue;
                    var at = target ?? Aim(b, self, attack, charmed);
                    Add(ability, at);
                    why.Add($"{attack:X2}={ability}" + (at == null ? "" : ">" + string.Join("+", at)));
                }
                target = null;
            }
            if (said.Count > 0) Add(nothing, null);       // lines with no attack after them
            if (plan.Acts.Count == 0) plan.Acts.Add(new SnesAiAct { Ability = nothing });
        }

        int[] Abilities(SnesAiUnit self, string where, int attack, bool charmed)
        {
            int id = Snes(self);
            if (own.TryGetValue(id, out var mine) && mine.TryGetValue($"{where}:{attack}", out var a)) return a;
            if (attack == Specialty) return new[] { special.TryGetValue(id, out var sp) ? sp[charmed ? 1 : 0] : charmed ? charmedFight : fight };
            if (!attacks.TryGetValue(attack, out int ability)) return new[] { nothing };
            return new[] { ability == fight && charmed ? charmedFight : ability };
        }

        // AISpellTarget: who an attack is made at when the script names nobody
        List<SnesAiUnit> Aim(SnesAiBattle b, SnesAiUnit self, int attack, bool charmed)
        {
            if (!aim.TryGetValue(attack, out int t)) return null;
            var party = b.PartyUnits.Where(Valid).ToList();
            var mons = b.Monsters.Where(Valid).ToList();
            if (attack == 0xEC) return party;
            if (t == 0) return new List<SnesAiUnit> { self };
            List<SnesAiUnit> side;
            if ((t & 0x04) != 0) side = party.Concat(mons).ToList();
            else
            {
                side = (t & 0x08) != 0 != charmed ? party : mons;
                if ((t & 0x40) != 0) return side.Count == 0 ? null : side;
            }
            return side.Count == 0 ? null : new List<SnesAiUnit> { side[b.Rng.Next(side.Count)] };
        }

        // F2: the monsters its operands show, by the PR ability that stages it
        void Show(SnesAiBattle b, SnesAiUnit self, int p1, int p2, Action<int, List<SnesAiUnit>> add, List<string> why)
        {
            int now = Visible(b, self), me = Place(b, self);
            if (!stage.TryGetValue(self.PrId, out var mine) || !mine.TryGetValue($"{p1:x2}{p2:x2}", out var ways))
            {
                why.Add($"F2 {p1:X2} {p2:X2}: nothing to show");
                return;
            }
            // back to the form it had, when the ways differ by that; the monsters missing now, when they differ by those
            int first = M(b, self).First;
            var back = ways.Where(w => w.Any(a => forms.TryGetValue(a, out int f) && f == first && first != self.PrId)).ToArray();
            var missing = b.Monsters.Where(u => !Standing(u)).Select(u => (u.PrId, u.Cell)).ToHashSet();
            var fill = ways.Where(w => w.SelectMany(a => adds.TryGetValue(a, out var x) ? x : Array.Empty<int[]>()) is var on && on.Any()
                                       && on.All(x => missing.Contains((x[0], x[1]))) && on.Select(x => (x[0], x[1])).Distinct().Count() == missing.Count).ToArray();
            var pick = back.Length > 0 ? back : fill.Length > 0 ? fill : ways;
            var way = pick[b.Rng.Next(pick.Length)];
            bool alone = b.Monsters.Count(Standing) <= 1;
            foreach (int a in way)
            {
                if (alone && leaves.Contains(a)) continue;      // nobody to send away
                add(a, null);
                if (adds.TryGetValue(a, out var on) && monsters.TryGetValue(on[0][0], out int id)) S(b).Revealed = Array.FindIndex(S(b).Members, x => x == id);
            }
            why.Add($"F2 {p1:X2} {p2:X2}: {string.Join("+", way)} (slot {me}, shown {now:X2})");
        }

        // ---- a turn, a reaction ----------------------------------------------------------------------------------
        public SnesAiPlan Turn(SnesAiBattle b, SnesAiUnit self)
        {
            int id = Snes(self);
            if (!Runs(self.PrId) || !scripts.TryGetValue(id, out var script)) return null;
            Place(b, self);
            var plan = new SnesAiPlan();
            var why = new List<string>();
            var me = M(b, self);
            if (Status(self, 1, 0x08))
            {
                Play(b, self, new byte[] { 0x80, Stop }, "", null, false, plan, why);
                plan.Trace = $"monster {id} berserk";
                return plan;
            }
            if (Status(self, 1, 0x10))
            {
                var any = control.TryGetValue(id, out var c) ? c.Where(x => x != 0xFF).ToArray() : Array.Empty<int>();
                int a = any.Length == 0 ? 0x80 : any[b.Rng.Next(any.Length)];
                Play(b, self, new[] { (byte)a, (byte)Stop }, "", null, true, plan, why);
                plan.Trace = $"monster {id} confused: {string.Join(" ", why)}";
                return plan;
            }
            int set = Choose(b, self, script.Turns, null, false, why);
            if (set < 0) { plan.Trace = $"monster {id}: no set holds"; plan.Acts.Add(new SnesAiAct { Ability = nothing }); return plan; }
            if (set != me.Set) { me.Set = set; me.At = 0; }
            int from = me.At;
            var (step, next) = Step(script.Turns[set][1], from);
            me.At = next;
            Play(b, self, step, "t" + set, null, false, plan, why);
            plan.Trace = $"monster {id} turn @{from} {BitConverter.ToString(step)} | {string.Join(" ", why)}";
            return plan;
        }

        public SnesAiPlan Counter(SnesAiBattle b, SnesAiUnit self, SnesAiHit hit)
        {
            int id = Snes(self);
            if (!Runs(self.PrId) || !scripts.TryGetValue(id, out var script) || script.Reactions.Length == 0) return null;
            Place(b, self);
            if (hit.Command < 0) hit.Command = commands.TryGetValue(hit.Ability, out int c) ? c : -1;
            bool fallen = Fallen(self);
            // asleep, paralyzed, confused, berserk, controlled, being caught: no reaction
            if (!fallen && (Status(self, 1, 0x78) || Status(self, 2, 0x40) || Status(self, 3, 0xA1))) return null;
            var why = new List<string>();
            int set = Reacts(b, self, hit, why);
            if (set < 0) return null;
            var plan = new SnesAiPlan();
            var (step, _) = Step(script.Reactions[set][1], 0);
            // a form that comes in as this one falls: the PR's battle script does that (ff5_battle_forms, BattleForms)
            if (fallen && Reveals(self, step)) return null;
            Play(b, self, step, "r" + set, hit.Attacker, false, plan, why);
            plan.Trace = $"monster {id} {(fallen ? "falls" : "reacts")}: {BitConverter.ToString(step)} | {string.Join(" ", why)}";
            return plan;
        }

        // felled: out, or one the PR keeps at its last point until its script says it goes (Gilgamesh, 315)
        bool Fallen(SnesAiUnit u) => !u.Alive || Held(u);
        bool Held(SnesAiUnit u) => u.Alive && u.Hp <= 1 && held.Contains(u.PrId);

        // CheckReactionConditions: the reaction set that holds, or -1. The SNES would take away a monster that falls with
        // no word for it; one the PR keeps at its last point stands on, and reacts as such
        internal int Reacts(SnesAiBattle b, SnesAiUnit self, SnesAiHit hit, List<string> why)
        {
            var sets = scripts[Snes(self)].Reactions;
            int set = Choose(b, self, sets, hit, Fallen(self), why);
            return set < 0 && Held(self) ? Choose(b, self, sets, hit, false, why) : set;
        }

        // the step shows other monsters and no ability of the PR's does that for this one
        bool Reveals(SnesAiUnit self, byte[] step)
        {
            for (int i = 0; i + 3 < step.Length; i += step[i] == Op ? 4 : 1)
                if (step[i] == Op && step[i + 1] == 0xF2 && !(stage.TryGetValue(self.PrId, out var s) && s.ContainsKey($"{step[i + 2]:x2}{step[i + 3]:x2}"))) return true;
            return false;
        }
    }
}
#endif
