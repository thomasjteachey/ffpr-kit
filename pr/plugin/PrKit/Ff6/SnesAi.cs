using System;
using System.Collections.Generic;

namespace PrKit.Ff6
{
    // FF6's monster AI script interpreter, ported from the SNES game's own code (bank C2 1A2F-2065:
    // everything8215/ff6 src/battle/ai_cmd.asm, ExecMonsterAction/ExecAIRetal in action_1/action_2.asm),
    // so a monster runs its SNES script exactly as the SNES does. Written for a mod (the user,
    // 2026-11-12: "please make all enemies/bosses behave like the SNES"; the mod's own enemy-AI code runs it
    // in the PR's battles); in the modding kit since 2026-11-19 so any FF6 mod's plugin can run its
    // ROM's scripts (the mod next; compiled into FF6 plugins only: PrKit.props, Ff6/). Pure logic: the battle comes in through
    // ISnesAiBattle and the result is the list of actions the monster queues, in order (attacks with their
    // targets, variable and switch changes, messages, entries/exits, misc effects).
    //
    // The turn model (ExecAI/DoNextAICmd): every turn starts at the top of the script. A condition (FC)
    // that fails resets the target and skips to the next FE (counting the skip in f5), or ends the turn if
    // FF comes first. The first command below FC the turn reaches jumps to the point the last wait saved
    // (f2) when the skip count equals the one saved with it (f4): a block that waits goes on next turn only
    // while the same conditions lead there. FD saves that point (f2) and ends the turn; FE and FF end it
    // and forget the count (f5 = $ff). Counter scripts run the same way with their own saved point/count.
    public enum SnesAiOp { Attack, Command, Item, Throw, ChangeVar, ChangeSwitch, Misc, Message, EntryExit, BattleEvent, Animation, ChangeBattle }

    public struct SnesAiAction
    {
        public SnesAiOp Op;
        public int Command;    // battle command for attacks (GetCmdForAI), items, or the F4 command
        public int Attack;     // attack index (spell/skill id) or item id
        public int Targets;    // FF6 target mask (bits 0-3 characters, 8-13 monsters); 0 = the attack's default
        public int B1, B2, B3; // the command's data bytes as written in the script
        public int UntargetableEntrySlots;  // FB 07 targeting a slot brought in earlier in the same pass
        public override string ToString() => Op switch
        {
            SnesAiOp.Attack => $"attack {Attack:x2} (cmd {Command:x2}) -> {Targets:x4}",
            SnesAiOp.Item or SnesAiOp.Throw => $"{Op} item {Attack:x2} -> {Targets:x4}",
            SnesAiOp.Command => $"command {Command:x2} -> {Targets:x4}",
            _ => $"{Op} {B1:x2} {B2:x2} {B3:x2}",
        };
    }

    // What a mod's battle engine changes in how scripts run (default: the SNES game's own). A mod's
    // data names its rules (SnesAiData "rules"); the porter also exports its attack -> command table.
    public sealed class SnesAiRules
    {
        public string Name = "vanilla";
        // mod (c2.asm C21BB7, Seibaby): FC 07 "MP low" compares MP with its value x 128, as FC 06 does HP
        public bool MpTimes128;
        // mod (c2.asm C21C3B, Bropedio's double-counter fix): FC 01-05 never match a hit by a
        // counterattack, and FC 05's second byte asks what hit it (Seibaby's melee counter: bit 0
        // melee = physical and respects row, bit 1 MP damage; ISnesAiBattle.RetalFlags)
        public bool CounterRules;
        // mod (C22002): target $45 (the last attacker) only when that's a character
        public bool VindictiveCharactersOnly;
        // mod (c2.asm C213A1 BossDeath): HP loss never kills a boss (its data's flag, SnesAiData.BossDeath);
        // its counter script's "if HP <= 0" block does (SnesAiHost)
        public bool BossDeathByScript;
        // GetCmdForAI (C2/1DD8): the first attack of each range and its command (mod: $65-$7C are Lore,
        // Lore from $84)
        public int[] AttackFirst = { 0x36, 0x51, 0x55, 0x5D, 0x65, 0x7D, 0x82, 0x83, 0x8B, 0xEE, 0xF0 };
        public int[] AttackCmd = { 0x19, 0x02, 0x07, 0x0A, 0x02, 0x09, 0x1B, 0x1D, 0x0C, 0x00, 0x02 };

        public static readonly SnesAiRules Vanilla = new SnesAiRules();
        static readonly Dictionary<string, SnesAiRules> named = new Dictionary<string, SnesAiRules>(StringComparer.OrdinalIgnoreCase);

        // the mod's SNES targeting byte for each attack (spell data byte 0, from its own ROM: the porter's
        // attack_targets; -1 unknown): where an attack its script gives no target goes (SnesAi.DefaultTargets).
        // null: the PR picks, as before the porter exported them
        public int[] AttackTargets;

        public static void Register(string name, SnesAiRules rules)
        {
            if (!string.IsNullOrEmpty(name) && rules != null) named[name] = rules;
        }

        public static SnesAiRules ByName(string name) => name != null && named.TryGetValue(name, out var rules) ? rules : Vanilla;

        public SnesAiRules WithAttackTargets(int[] targets)
        {
            var r = (SnesAiRules)MemberwiseClone();
            r.AttackTargets = targets;
            return r;
        }

        public SnesAiRules WithCommandTable(int[] first, int[] cmd)
        {
            var r = (SnesAiRules)MemberwiseClone();
            r.AttackFirst = first;
            r.AttackCmd = cmd;
            return r;
        }
    }

    // What the interpreter asks about the battle. Units: 0-3 the character slots, 4-9 the monster slots;
    // masks as FF6's: bit u for a character slot, bit 8 + (u - 4) for a monster slot.
    public interface ISnesAiBattle
    {
        int Rand(int n);                 // 0..n-1 (C2 RandA)
        int CharActor(int slot);         // the character in a party slot ($3ED8), -1 if none
        bool MonsterPresent(int slot);   // the monster flag ($2001): in this battle's formation, not removed
        int TargetableMask();            // CheckTargetsPresent: who an action can target right now
        bool Dead(int unit);             // status 1 Wound
        int Status(int unit, int word);  // word 0 = status 1|2 ($3EE4), 1 = status 3|4 ($3EF8)
        int Hp(int unit);
        int Mp(int unit);
        int Level(int unit);
        int WeakElements(int unit);
        bool CharPresentFlag(int slot);  // $3AA0.0 for target codes $48-$4B
        int BattleTimer();
        int MonsterTimer(int unit);
        int Formation();                 // $11E0
        int CharsAlive();                // $3A76
        int MonstersAlive();             // $3A77
        int MonsterTypesAlive();         // $3EB0 + 26
        int MonstersInBattleMask();      // $3A73: monsters this battle has (alive or dead)
        int MonstersAliveMask();         // $3A74 high byte: monsters alive
        bool GauRecruited();             // $1EDF Gau bit
        byte BattleVar(int i);           // 0x00-0x23 ($3EB0): shared by the battle's monsters
        // what hit this monster last (the retaliation data its counter script reads)
        int RetalTarget(int unit);       // any action: the unit that used it, -1 if none
        int RetalCmdTarget(int unit);    // the unit, -1 if none
        int RetalCommand(int unit);      // $3D48
        int RetalAttack(int unit);       // $3D49
        int RetalItem(int unit);
        int RetalElemTarget(int unit);
        int RetalElements(int unit);
        int RetalFlags(int unit);        // the mod's $327D: what last hit it: $80 a counterattack, $02 MP damage, $01 melee
        int PrevAttacker(int unit);      // $32E0: unit that last attacked it (target $45), -1 if none
        int TargettingTarget(int unit);  // $32F5 (target $4D), -1 if none; the interpreter clears it
        void ClearTargettingTarget(int unit);
    }

    // One monster's AI state across turns ($3254/$3268 starts, $3D0C/$3D20 points, $3240/$3241 counts,
    // its own variable byte for variables $24 and up).
    public sealed class SnesAiMonster
    {
        public byte[] Script = Array.Empty<byte>();  // main section then counter section
        public int MainStart, CounterStart = -1;     // -1: no counter section
        public int MainLoop, MainCount = 0xFF, CounterLoop, CounterCount = 0xFF;
        public byte Var;
        public SnesAiRules Rules = SnesAiRules.Vanilla;

        public static SnesAiMonster FromScript(byte[] script, SnesAiRules rules = null)
        {
            var m = new SnesAiMonster { Script = script, MainStart = 0, Rules = rules ?? SnesAiRules.Vanilla };
            // InitAI: the counter section starts after the main section's FF, if it has anything
            int end = SnesAi.FindEnd(script, 0, out int term);
            while (term != 0xFF && end < script.Length) end = SnesAi.FindEnd(script, end, out term);
            if (end < script.Length && script[end] != 0xFF) m.CounterStart = end;
            m.MainLoop = 0;
            m.CounterLoop = m.CounterStart < 0 ? 0 : m.CounterStart;
            return m;
        }

        // its state as of now, to run ahead on without changing it (the script is shared, read only)
        public SnesAiMonster Copy() => (SnesAiMonster)MemberwiseClone();
    }

    public static class SnesAi
    {
        static readonly int[] CmdSize = { 4, 2, 4, 3, 4, 4, 4, 2, 3, 4, 4, 3, 4, 1, 1, 1 };  // F0..FF (AICmdSizeTbl)

        public const int CmdItem = 0x01, CmdThrow = 0x08, CmdMagic = 0x02;

        // attack index -> battle command (GetCmdForAI: first attack of each range, from the top)
        public static int CommandFor(int attack, SnesAiRules rules = null)
        {
            rules ??= SnesAiRules.Vanilla;
            for (int i = rules.AttackFirst.Length - 1; i >= 0; i--)
                if (attack >= rules.AttackFirst[i]) return rules.AttackCmd[i];
            return CmdMagic;
        }

        public static int MaskOf(int unit) => unit < 4 ? 1 << unit : 1 << (8 + unit - 4);

        static int UnitOf(int mask)
        {
            for (int u = 0; u < 10; u++) if ((mask & MaskOf(u)) != 0) return u;
            return -1;
        }

        static int RandBit(ISnesAiBattle b, int mask)
        {
            int n = 0;
            for (int i = 0; i < 16; i++) if ((mask >> i & 1) != 0) n++;
            if (n == 0) return 0;
            int k = b.Rand(n);
            for (int i = 0; i < 16; i++)
                if ((mask >> i & 1) != 0 && k-- == 0) return 1 << i;
            return 0;
        }

        // FindAIScriptEnd: from pos, the position after the next FE/FF; term = that byte
        public static int FindEnd(byte[] s, int pos, out int term)
        {
            while (pos < s.Length)
            {
                int c = s[pos++];
                if (c >= 0xFE) { term = c; return pos; }
                if (c >= 0xF0) pos += CmdSize[c - 0xF0] - 1;
            }
            term = 0xFF;
            return pos;
        }

        internal const int MorphAnimation = 0x0E;

        internal static bool IsMorphPair(int enterMode, int incoming, int exitMode, int outgoing)
        {
            return (enterMode == 0 || enterMode == 2) && (exitMode == 1 || exitMode == 3) &&
                incoming > 0 && incoming < 64 && (incoming & (incoming - 1)) == 0 &&
                outgoing > 0 && outgoing < 64 && (outgoing & (outgoing - 1)) == 0 && incoming != outgoing;
        }

        // Find the forms worth keeping on the native AI interpreter before their first reveal.
        // Advance by command size so a literal F5 in an operand cannot be mistaken for an opcode.
        internal static int MorphReveals(byte[] script, int selfSlot)
        {
            int reveals = 0;
            for (int pos = 0; pos < script.Length;)
            {
                int op = script[pos];
                int size = op >= 0xF0 ? CmdSize[op - 0xF0] : 1;
                if (pos + size > script.Length) break;
                if (op == 0xF5 && script[pos + 1] == MorphAnimation && (script[pos + 2] == 0 || script[pos + 2] == 2))
                    reveals |= script[pos + 3] == 0 ? 1 << selfSlot : script[pos + 3] & 0x3F;
                pos += size;
            }
            return reveals;
        }

        // Whether the counter section can ask for another formation (F2).
        internal static bool CounterChangesFormation(byte[] script)
        {
            for (int pos = SnesAiMonster.FromScript(script).CounterStart; pos >= 0 && pos < script.Length;)
            {
                int op = script[pos];
                if (op == 0xF2) return true;
                pos += op >= 0xF0 ? CmdSize[op - 0xF0] : 1;
            }
            return false;
        }

        // FA's own movements and flashes -> the PR's monster ability that plays the same (Square's monster AI casts them):
        // the effect alone, no damage. 0: none. 05/06 (the party runs), 09 (a sound) and 0D (the last boss's death, the
        // PR's own scene) are the host's or the PR's.
        internal static int AnimationAbility(int code) => code switch
        {
            0x00 => 1180,   // turns red and back
            0x01 => 1184,   // slides 8 px away from the party
            0x02 => 1183,   // ... and toward it
            0x03 => 1139,   // a step back
            0x04 => 1138,   // a step forward
            0x07 => 1541,   // far back
            0x0A => 1109,   // the laughing face
            0x0B => 1325,   // yellow, shimmering
            0x0C => 1324,   // a pale yellow flash
            _ => 0,
        };
        internal const int AnimationPartyRunsPast = 0x06, AnimationSound = 0x09;

        // The free cell nearest `wanted` in the PR's 3 x 3 grid (1-3 the front column, top to bottom; 4-6; 7-9); 0: none.
        // A step across is a little shorter than a step up or down (2.5 against 3 SNES tiles).
        internal static int NearestCell(int wanted, Func<int, bool> free)
        {
            int best = 0;
            double nearest = double.MaxValue;
            for (int cell = 1; cell <= 9; cell++)
            {
                double across = 2.5 * ((cell - 1) / 3 - (wanted - 1) / 3), down = 3.0 * ((cell - 1) % 3 - (wanted - 1) % 3);
                double distance = across * across + down * down;
                if (distance < nearest && free(cell)) { best = cell; nearest = distance; }
            }
            return best;
        }

        // CheckAITarget: the mask for target code `code` as monster `self` sees it, 0 if nobody valid.
        // filterPresent: actions filter by who can be targeted now (CheckTargetsPresent); conditions don't.
        public static int Target(ISnesAiBattle b, int self, int code, bool filterPresent, SnesAiRules rules = null)
        {
            rules ??= SnesAiRules.Vanilla;
            int z = 0;
            for (int s = 0; s < 4; s++) if (b.CharActor(s) >= 0) z |= MaskOf(s);
            for (int s = 0; s < 6; s++) if (b.MonsterPresent(s)) z |= MaskOf(4 + s);
            if (filterPresent) z &= b.TargetableMask();
            int lo = z & 0xFF, hi = z & 0xFF00;
            int selfMask = MaskOf(self);
            int Dead()
            {
                int m = 0;
                for (int u = 0; u < 10; u++) if (b.Dead(u)) m |= MaskOf(u);
                return m;
            }
            int Reflect()
            {
                int m = 0;
                for (int u = 0; u < 10; u++) if ((b.Status(u, 1) & 0x0080) != 0) m |= MaskOf(u);   // status 3 bit 7: Reflect
                return m;
            }
            if (code < 0x30)                              // a specific character, wherever it stands
            {
                for (int s = 0; s < 4; s++)
                    if (b.CharActor(s) == code) return MaskOf(s);
                return 0;
            }
            if (code < 0x36)                              // monster slot 1-6
                return b.MonsterPresent(code - 0x30) ? MaskOf(4 + code - 0x30) : 0;
            switch (code)
            {
                case 0x36: return selfMask;
                case 0x37: return hi & ~selfMask;
                case 0x38: return hi;
                case 0x39: return RandBit(b, hi & ~selfMask);
                case 0x3A: return RandBit(b, hi);
                case 0x3B: return Dead() & 0xFF;
                case 0x3C: return RandBit(b, Dead() & 0xFF);
                case 0x3D: return Dead() & 0xFF00;
                case 0x3E: return RandBit(b, Dead() & 0xFF00);
                case 0x3F: return Reflect() & 0xFF;
                case 0x40: return RandBit(b, Reflect() & 0xFF);
                case 0x41: return Reflect() & 0xFF00;
                case 0x42: return RandBit(b, Reflect() & 0xFF00);
                case 0x43: return lo;
                case 0x44: return RandBit(b, lo);
                case 0x45:   // C2/1FFF: CMP #$0A (modded ROM)
                    {
                        int u = b.PrevAttacker(self);
                        return u >= 0 && u < (rules.VindictiveCharactersOnly ? 4 : 10) ? MaskOf(u) : 0;
                    }
                case 0x46: return z;
                case 0x47: return 0;
                case 0x48: case 0x49: case 0x4A: case 0x4B:
                    return b.CharPresentFlag(code - 0x48) ? MaskOf(code - 0x48) : 0;
                case 0x4C:
                    {
                        int others = z & ~selfMask;
                        return b.Rand(2) == 0 ? RandBit(b, others) : others;
                    }
                case 0x4D:
                    {
                        int u = b.TargettingTarget(self);
                        if (u < 0) return 0;
                        b.ClearTargettingTarget(self);
                        return MaskOf(u) & b.TargetableMask();
                    }
            }
            return 0;
        }

        sealed class Run
        {
            public ISnesAiBattle B;
            public SnesAiMonster M;
            public int Self;
            public int Fc, Fe;            // the current and the default target ($fc/$fe)
            public int Revealed;          // slots brought in by this run, before its actions are staged
            public bool Unresponsive;     // $3A98 copy ($f8)
            public readonly List<SnesAiAction> Out = new List<SnesAiAction>();
        }

        // A normal turn (ExecMonsterAction). confused: the monster is muddled (its attacks get no target).
        public static List<SnesAiAction> RunMain(SnesAiMonster m, int self, ISnesAiBattle b, bool confused = false)
        {
            var r = new Run { B = b, M = m, Self = self };
            Exec(r, m.MainStart, ref m.MainLoop, ref m.MainCount, confused);
            return r.Out;
        }

        // A counter (ExecAIRetal). unresponsive: asleep, confused, berserk, frozen, stopped, charmed, or
        // died having targeted itself: only blocks with "if dead" / "if always" act ($3A98).
        public static List<SnesAiAction> RunCounter(SnesAiMonster m, int self, ISnesAiBattle b, bool unresponsive, bool confused = false, int targets = 0)
        {
            var r = new Run { B = b, M = m, Self = self, Unresponsive = unresponsive, Fc = targets, Fe = targets };
            if (m.CounterStart < 0) return r.Out;
            Exec(r, m.CounterStart, ref m.CounterLoop, ref m.CounterCount, confused);
            return r.Out;
        }

        static void Exec(Run r, int start, ref int loopAddr, ref int loopCount, bool confused)
        {
            var s = r.M.Script;
            int f0 = start, f2 = loopAddr, f4 = loopCount, f5 = 0;
            bool f8 = r.Unresponsive;
            for (int guard = 0; guard < 4096; guard++)
            {
                if (f0 >= s.Length) { f5 = 0xFF; break; }
                int c = s[f0];
                if (c < 0xFC && f5 == f4)
                {
                    f4 = 0xFF;            // resume where the last wait left off
                    f0 = f2;
                    if (f0 >= s.Length) { f5 = 0xFF; break; }
                    c = s[f0];
                }
                int size = c >= 0xF0 ? CmdSize[c - 0xF0] : 1;
                int b1 = f0 + 1 < s.Length ? s[f0 + 1] : 0, b2 = f0 + 2 < s.Length ? s[f0 + 2] : 0, b3 = f0 + 3 < s.Length ? s[f0 + 3] : 0;
                f0 += size;
                bool failed = false;
                if (f8 && c < 0xFC)
                    failed = true;        // unresponsive: actions only in blocks a dead/always check opened
                else if (c < 0xF0)
                    Queue(r, c, confused);
                else
                {
                    switch (c)
                    {
                        case 0xF0:
                            {
                                int a = Rand3(r, b1, b2, b3);
                                if (a != 0xFE) Queue(r, a, confused);
                                break;
                            }
                        case 0xF1:
                            // An earlier F5 has not reached the battle host yet. A direct slot target
                            // can still name that member (a mod's Wrexsoul reveals Shemp, then targets him).
                            r.Fc = b1 >= 0x30 && b1 < 0x36 && (r.Revealed & (1 << (b1 - 0x30))) != 0
                                ? MaskOf(4 + b1 - 0x30)
                                : Target(r.B, r.Self, b1, false, r.M.Rules);
                            break;
                        case 0xF4:
                            {
                                int cmd = Rand3(r, b1, b2, b3);
                                if (cmd != 0xFE) r.Out.Add(new SnesAiAction { Op = SnesAiOp.Command, Command = cmd, Targets = confused ? 0 : r.Fc, B1 = b1, B2 = b2, B3 = b3 });
                                break;
                            }
                        case 0xF6:
                            {
                                int item = Rand3(r, b2, b2, b3);       // the first item is twice as likely
                                if (item != 0xFE)
                                    r.Out.Add(new SnesAiAction { Op = b1 == 0 ? SnesAiOp.Item : SnesAiOp.Throw, Command = b1 == 0 ? CmdItem : CmdThrow, Attack = item, Targets = confused ? 0 : r.Fc, B1 = b1, B2 = b2, B3 = b3 });
                                break;
                            }
                        case 0xF2: r.Out.Add(new SnesAiAction { Op = SnesAiOp.ChangeBattle, B1 = b1, B2 = b2, B3 = b3 }); break;
                        case 0xF3: r.Out.Add(new SnesAiAction { Op = SnesAiOp.Message, B1 = b1, B2 = b2 }); break;
                        case 0xF5:
                            int slots = b3 != 0 ? b3 : MaskOf(r.Self) >> 8;
                            if (b2 == 0 || b2 == 2) r.Revealed |= slots & r.B.MonstersInBattleMask();
                            else r.Revealed &= ~slots;
                            r.Out.Add(new SnesAiAction { Op = SnesAiOp.EntryExit, B1 = b1, B2 = b2, B3 = slots });
                            break;
                        case 0xF7: r.Out.Add(new SnesAiAction { Op = SnesAiOp.BattleEvent, B1 = b1 }); break;
                        case 0xF8: r.Out.Add(new SnesAiAction { Op = SnesAiOp.ChangeVar, B1 = b1, B2 = b2 }); break;
                        case 0xF9: r.Out.Add(new SnesAiAction { Op = SnesAiOp.ChangeSwitch, B1 = b1, B2 = b2, B3 = b3 }); break;
                        case 0xFA: r.Out.Add(new SnesAiAction { Op = SnesAiOp.Animation, B1 = b1, B2 = b2, B3 = b3 }); break;
                        case 0xFB: r.Out.Add(new SnesAiAction { Op = SnesAiOp.Misc, B1 = b1, B2 = b2 }); break;
                        case 0xFC:
                            if (!Condition(r, b1, b2, b3, ref f8)) failed = true;
                            break;
                        case 0xFD:
                            f2 = f0;              // wait: go on from here next time
                            loopAddr = f2;
                            loopCount = f5;
                            return;
                        default:                  // FE/FF: end of this turn's block / script
                            f5 = 0xFF;
                            loopAddr = f2;
                            loopCount = f5;
                            return;
                    }
                }
                if (failed)
                {
                    r.Fc = r.Fe;                  // AICondFailed: back to the default target
                    int after = FindEnd(s, f0, out int term);
                    if (term == 0xFF) { f5 = 0xFF; break; }
                    f0 = after;
                    f5 = (f5 + 1) & 0xFF;
                    f8 = r.Unresponsive;          // ExecAICmd copies the unresponsive indicator again
                }
            }
            loopAddr = f2;
            loopCount = f5;
        }

        static int Rand3(Run r, int b1, int b2, int b3)
        {
            int k = r.B.Rand(3);
            return k == 0 ? b1 : k == 1 ? b2 : b3;
        }

        static void Queue(Run r, int attack, bool confused)
        {
            int targets = confused ? 0 : r.Fc != 0 ? r.Fc : DefaultTargets(r.B, r.Self, attack, r.M.Rules);
            r.Out.Add(new SnesAiAction { Op = SnesAiOp.Attack, Attack = attack, Command = CommandFor(attack, r.M.Rules), Targets = targets });
        }

        // An attack the script gave no target ($FC empty): the SNES aims it by the attack's targeting byte, seen
        // from the caster's side, so "enemy by default" ($40) is the party for a monster and anything else its own
        // side; $08 (all of one side) takes everyone there who can be targeted, otherwise one of them at random;
        // $00 is the caster itself. Battle and Special (EE/EF) aim as a Fight does: one opponent at random. Whole
        // field ($04), random ($80) and a mod without the porter's table stay 0: the PR's own pick. The PR's pick is
        // its ability range from its own side, which sent the mod's Number 128's HasteX ($2A) to a party member, and
        // the mod's Chaser's Hyper Beam (a status-only Special: Berserk) at Chaser itself, its FC 09 44 0C ("a party
        // member isn't Berserk") leaving no target when nobody is (the user's Deck, 2026-11-29).
        public static int DefaultTargets(ISnesAiBattle b, int self, int attack, SnesAiRules rules)
        {
            var table = rules?.AttackTargets;
            if (table == null || attack < 0 || attack > 0xEF || attack < 0xEE && attack >= table.Length) return 0;
            int t = attack >= 0xEE ? 0x41 : table[attack];
            if (t < 0 || (t & 0x84) != 0) return 0;
            // C2/5883: targeting byte exactly $02 (Escape, Wallchange) is the caster itself, not one of its side
            // (a mod's Larry fled the Stooges fight as Moe or Curly; a Lv.8 Mage sent a Lv.7 Mage away)
            if (t == 0 || t == 0x02) return MaskOf(self);
            int z = 0;
            for (int s = 0; s < 4; s++) if (b.CharActor(s) >= 0) z |= MaskOf(s);
            for (int s = 0; s < 6; s++) if (b.MonsterPresent(s)) z |= MaskOf(4 + s);
            z &= b.TargetableMask();
            bool monster = self >= 4;
            int own = monster ? z & 0xFF00 : z & 0xFF, other = monster ? z & 0xFF : z & 0xFF00;
            int side = (t & 0x40) != 0 ? other : own;
            if (side == 0) return 0;
            return (t & 0x08) != 0 ? side : RandBit(b, side);
        }

        // IF_TARGET_VALID: sets the target to `code`'s (except self: no forced target); the unit tested
        static bool TargetValid(Run r, int code, out int unit)
        {
            int mask = Target(r.B, r.Self, code, false, r.M.Rules);
            unit = -1;
            if (mask == 0) return false;
            r.Fc = mask;
            unit = UnitOf(mask);
            // C2/1D4F-1D52: "self" was meant to leave no forced target, but STZ $FC runs twice with an 8-bit A,
            // so only $FC (the characters' byte) is cleared and a monster's own bit in $FD stays: its "if itself
            // has / lacks status" checks work (a mod's Clyde, Hidon's, stops recasting Safeguard once Safe), and an
            // attack after an "if itself" check with no F1 goes at itself (Flame Eater's Fire off its own Reflect)
            if (code == 0x36) r.Fc &= ~0xFF;
            return true;
        }

        static bool Condition(Run r, int kind, int a, int v, ref bool f8)
        {
            var b = r.B;
            var rules = r.M.Rules;
            // mod: a hit by a counterattack never matches a counter condition (CounterCheck: $327D bit 7)
            if (rules.CounterRules && kind >= 0x01 && kind <= 0x05 && (b.RetalFlags(r.Self) & 0x80) != 0) return false;
            switch (kind)
            {
                case 0x01: // IF_CMD: a command (a or v) was used against it
                    {
                        int u = b.RetalCmdTarget(r.Self);
                        if (u < 0) return false;
                        int cmd = b.RetalCommand(r.Self);
                        if (cmd != a && cmd != v) return false;
                        r.Fc = MaskOf(u);
                        return true;
                    }
                case 0x02: // IF_ATTACK
                    {
                        int u = b.RetalCmdTarget(r.Self);
                        if (u < 0) return false;
                        int at = b.RetalAttack(r.Self);
                        if (at != a && at != v) return false;
                        r.Fc = MaskOf(u);
                        return true;
                    }
                case 0x03: // IF_ITEM
                    {
                        int u = b.RetalCmdTarget(r.Self);
                        if (u < 0) return false;
                        int it = b.RetalItem(r.Self);
                        if (it != a && it != v) return false;
                        r.Fc = MaskOf(u);
                        return true;
                    }
                case 0x04: // IF_ELEMENT
                    {
                        int u = b.RetalElemTarget(r.Self);
                        if (u < 0 || (b.RetalElements(r.Self) & a) == 0) return false;
                        r.Fc = MaskOf(u);
                        return true;
                    }
                case 0x05: // IF_HIT: by anything (mod TargetMelee: v = what it must have been, $01 melee, $02 MP damage)
                    {
                        int u = b.RetalTarget(r.Self);
                        if (u < 0) return false;
                        if (rules.CounterRules && (b.RetalFlags(r.Self) & v) != v) return false;
                        r.Fc = MaskOf(u);
                        return true;
                    }
                case 0x06: // IF_HP: target's HP <= v * 128
                    return TargetValid(r, a, out int hu) && v * 128 >= b.Hp(hu);
                case 0x07: // IF_MP: MP <= v (mod MPLowCounter: v * 128)
                    return TargetValid(r, a, out int mu) && (rules.MpTimes128 ? v * 128 : v) >= b.Mp(mu);
                case 0x08: // IF_STATUS_SET: a random one of the targets with status v becomes the target
                    return StatusSet(r, a, v);
                case 0x09: // IF_STATUS_CLR
                    return !StatusSet(r, a, v);
                case 0x0B: // IF_MONSTER_TIMER: timer / 2 >= a | v << 8
                    return b.MonsterTimer(r.Self) / 2 >= (a | v << 8);
                case 0x0C: // IF_BATTLE_VAR_LESS
                    return GetVar(r, a) < v;
                case 0x0D: // IF_BATTLE_VAR_GREATER (>=)
                    return GetVar(r, a) >= v;
                case 0x0E: // IF_LEVEL_LESS (also true when no target is valid)
                    return !(TargetValid(r, a, out int lu) && b.Level(lu) >= v);
                case 0x0F: // IF_LEVEL_GREATER (>=)
                    return TargetValid(r, a, out int gu) && b.Level(gu) >= v;
                case 0x10: // IF_ONE_MONSTER_TYPE
                    return b.MonsterTypesAlive() <= 1;
                case 0x11: // IF_ALIVE: every monster in mask a (0: itself) is alive
                    {
                        int mask = a != 0 ? a : MaskOf(r.Self) >> 8;
                        return (b.MonstersAliveMask() & mask) == mask;
                    }
                case 0x12: // IF_DEAD: every monster in mask a (0: itself) is dead; allowed when unresponsive
                    {
                        f8 = false;
                        int mask = a != 0 ? a : MaskOf(r.Self) >> 8;
                        return ((b.MonstersInBattleMask() ^ b.MonstersAliveMask()) & mask) == mask;
                    }
                case 0x13: // IF_NUM_TARGETS: a = 0: characters alive >= v; else monsters alive <= v
                    return a == 0 ? b.CharsAlive() >= v : v >= b.MonstersAlive();
                case 0x14: // IF_SWITCH_SET: bit v of variable a (AIGetBit: bits past 7 never match)
                    return v < 8 && (GetVar(r, a) >> v & 1) != 0;
                case 0x15: // IF_SWITCH_CLR
                    return !(v < 8 && (GetVar(r, a) >> v & 1) != 0);
                case 0x16: // IF_BATTLE_TIMER
                    return b.BattleTimer() / 2 >= (a | v << 8);
                case 0x17: // IF_TARGET_VALID
                    return TargetValid(r, a, out _);
                case 0x18: // IF_GAU_PRESENT (the SNES leaves the carry as it was when Gau is recruited: false)
                    return !b.GauRecruited();
                case 0x19: // IF_SELF_IN_SLOT
                    return ((MaskOf(r.Self) >> 8) & a) != 0;
                case 0x1A: // IF_WEAK_ELEMENT
                    return TargetValid(r, a, out int wu) && (b.WeakElements(wu) & v) != 0;
                case 0x1B: // IF_BATTLE_ID
                    return b.Formation() == (a | v << 8);
                case 0x1C: // IF_ALWAYS: allowed when unresponsive
                    f8 = false;
                    return true;
                default:   // $00 never, $0A unused
                    return false;
            }
        }

        static bool StatusSet(Run r, int code, int status)
        {
            var b = r.B;
            if (!TargetValid(r, code, out _)) return false;
            int word = status >= 0x10 ? 1 : 0, bit = 1 << (status & 0x0F);
            if (word == 1)                // status 3/4: only the living ($3A74)
                for (int u = 0; u < 10; u++) if (b.Dead(u)) r.Fc &= ~MaskOf(u);
            int keep = 0;
            for (int u = 0; u < 10; u++)
                if ((r.Fc & MaskOf(u)) != 0 && (b.Status(u, word) & bit) != 0) keep |= MaskOf(u);
            r.Fc = keep;
            if (keep == 0) return false;
            r.Fc = RandBit(b, keep);
            return true;
        }

        // GetBattleVar: $00-$23 the battle's ($3EB0), from $24 the monster's own byte
        static int GetVar(Run r, int i) => i < 0x24 ? r.B.BattleVar(i) : r.M.Var;
        public static bool IsBattleVar(int i) => i < 0x24;

        // CHANGE_VAR (command $2E): b1 = variable, b2: bit 7 clear = set to the low 6 bits,
        // bit 7 set = add (bit 6 clear) or subtract (bit 6 set) the low 6 bits. Returns the new value.
        public static byte ChangeVar(byte value, int op)
        {
            int x = op & 0xFF;
            if ((x & 0x80) == 0) return (byte)(x & 0x3F);
            int n = x & 0x3F;
            return (byte)((x & 0x40) == 0 ? value + n : value - n);
        }

        // CHANGE_SWITCH (command $2F): b1 = 0 toggle, 1 set, 2 clear bit b3 of variable b2
        public static byte ChangeSwitch(byte value, int kind, int bit)
        {
            int m = 1 << (bit & 7);
            return kind switch { 0 => (byte)(value ^ m), 1 => (byte)(value | m), _ => (byte)(value & ~m) };
        }
    }
}
