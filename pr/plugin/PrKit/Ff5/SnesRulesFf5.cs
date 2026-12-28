#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;
using Last.Systems;
using B = PrKit.Ff5.SnesBlowFf5;

namespace PrKit.Ff5
{
    // A port's battles by the SNES's own arithmetic, where the battle rules are the SNES's (CombatRules, asked at every
    // blow). Every hit of the remaster's battles is worked out in one place (CalcControllerProvider.GetUniqueStatus);
    // after it, the two fighters are written as the ROM's records, the ROM's attack is played on them (SnesBlowFf5)
    // and what it says takes the place of the remaster's answer: the hit or miss, the number, a critical, what a
    // weapon leaves behind. Under the PR's rules nothing is touched.
    //
    // The attacks' and the gear's records are the mod's, in the port's snes_battle.json (tools/ff5_battle.py). An attack
    // without a record, and one that isn't about a hit or a number (Left), stays the remaster's. What a hit does besides
    // (the states a spell gives, a command's steps) is the remaster's too. docs/ff5-battle-rules.md has the list.
    // Harness: `snesrules`; `calc` asks for single blows (HarnessCalc).
    static class SnesRulesFf5
    {
        const string File_ = "snes_battle.json";

        // attack types the remaster goes on with, beside those SnesBlowFf5 doesn't know: magic swords (their states are the
        // remaster's), cures of states, lives, a random state of several, changes of rows, what always works, songs
        static readonly HashSet<int> left = new HashSet<int> { 0x03, 0x04, 0x05, 0x19, 0x1A, 0x1C, 0x26, 0x27, 0x2C, 0x2F, 0x40, 0x43, 0x4F, 0x55, 0x57, 0x59, 0x5A, 0x5C, 0x5D, 0x63, 0x6B, 0x70, 0x74 };
        const int NoType = 0x7F, NamedBlow = 0x02, Sylph = 0x1B, SwitchesState = 0x15, Kills = 0x17, Thrown = 0x45, Coins = 0x46;
        const int Fight = 1, Throw = 17;
        // what strikes with the weapon in the hand: Fight, one nobody chose and one that strikes back; Focus, Jump and what they
        // do when their wait is over; Mug, Mineuchi, Aim, Rapid Fire and a bow's own of it
        static readonly HashSet<int> strikes = new HashSet<int> { Fight, 1090, 556, 8, 821, 13, 607, 12, 18, 22, 23, 1089 }, fights = new HashSet<int> { Fight, 1090, 556 };
        const int BareHand = 59;                      // what the game has in an empty hand

        // the remaster's conditions, the ROM's bits, and the row of conditions for a bit a blow may set (none for Dead: that is HP
        // here). Images aren't among them: the remaster lets a blow through one when it uses the answer, and takes the image away
        static readonly (ConditionType Type, int At, int Bit, int Row)[] states =
        {
            (ConditionType.Blind, B.Status1, B.Blind, 9), (ConditionType.Zombie, B.Status1, B.Zombie, 38), (ConditionType.Poison, B.Status1, B.Poison, 10),
            (ConditionType.Leviteto, B.Status1, B.Float, 19), (ConditionType.Child, B.Status1, B.Mini, 13), (ConditionType.Frog, B.Status1, B.Toad, 14),
            (ConditionType.Mineralization, B.Status1, B.Stone, 11), (ConditionType.UnableFight, B.Status1, B.Dead, 0),
            (ConditionType.Silence, B.Status2, B.Mute, 6), (ConditionType.Bersak, B.Status2, B.Berserk, 20), (ConditionType.Confusion, B.Status2, B.Charm, 12),
            (ConditionType.Paralysis, B.Status2, B.Paralyze, 8), (ConditionType.Sleep, B.Status2, B.Sleep, 7), (ConditionType.Aging, B.Status2, B.Old, 37),
            (ConditionType.Regeneration, B.Status3, B.Regen, 22), (ConditionType.Slow, B.Status3, B.Slow, 27), (ConditionType.Heist, B.Status3, B.Haste, 23),
            (ConditionType.Stop, B.Status3, B.Stop, 28), (ConditionType.Shell, B.Status3, B.Shell, 24), (ConditionType.Proteus, B.Status3, B.Protect, 25),
            (ConditionType.Reflex, B.Status3, B.Reflect, 26),
            (ConditionType.Slip, B.Status4, B.Leak, 17), (ConditionType.Doom, B.Status4, B.Countdown, 16), (ConditionType.Manipulate, B.Status4, B.Controlled, 0),
            (ConditionType.Song, B.Status4, B.Singing, 0),
            (ConditionType.Defend, B.CommandStatus, 0x80, 0), (ConditionType.PhysicalInvalidation, B.CommandStatus, 0x40, 0),
        };
        // the conditions somebody is proof against, the ROM's three bytes (port_ff5.py's IMMUNE_BITS)
        static readonly Dictionary<int, (int At, int Bit)> proofs = Proofs();
        static readonly int[] elements = { 1, 2, 3, 6, 7, 4, 8, 5 };        // the remaster's number of each of the ROM's bits
        static readonly int[] species = { 6, 0, 2, 3, 5, 0, 4, 1 };         // ... of creature types (none for toads and the heavy)
        static readonly EquipSlotType[] slots = { EquipSlotType.Slot1, EquipSlotType.Slot2, EquipSlotType.Slot3, EquipSlotType.Slot4, EquipSlotType.Slot5 };

        static readonly PortRule rule = new PortRule("SNES battle arithmetic", "rules");
        static readonly Dictionary<string, int> tally = new Dictionary<string, int>();
        static readonly Dictionary<int, int> unknown = new Dictionary<int, int>();
        static readonly Dice dice = new Dice();
        static Records records;
        static string last = "nothing yet";
        static bool blowAnswered;                     // the last blow of a weapon's was the ROM's

        internal static void Start(Harmony harmony)
        {
            string path = CombatRules.PortFolder == null ? null : Path.Combine(CombatRules.PortFolder, File_);
            Harness.Register("snesrules", _ => $"snesrules: {CombatRules.Status()}; {rule.State}; {Count()}; last: {last}",
                             "snesrules: the SNES battle arithmetic of an installed port: hooked or not, what it answered so far");
            if (path == null || !File.Exists(path)) return;
            rule.Start(() =>
            {
                if (!Game.Require(PrGame.FF5)) return "not FF V";
                records = Records.Read(path);
                bool all = Hooks.Patch(harmony, typeof(CalcControllerProvider), "GetUniqueStatus", typeof(SnesRulesFf5), prefix: nameof(Blow_Prefix), postfix: nameof(Blow_Postfix));
                all &= Hooks.Patch(harmony, typeof(FightActFunctionFF5), "SetAdditionCondition", typeof(SnesRulesFf5), prefix: nameof(WeaponState_Prefix));
                all &= Hooks.Patch(harmony, typeof(AimActFunction), "SetAdditionCondition", typeof(SnesRulesFf5), prefix: nameof(WeaponState_Prefix));
                return all ? null : "the game's calculator isn't hooked";
            });
        }

        static string Count() => (tally.Count == 0 ? "no blow yet" : string.Join(", ", tally.OrderBy(t => t.Key).Select(t => $"{t.Key} {t.Value}"))) +
                                 (unknown.Count == 0 ? "" : "; no record for abilities " + string.Join(", ", unknown.OrderBy(u => u.Key).Select(u => $"{u.Key} (x{u.Value})")));

        static void Counts(string what) => tally[what] = tally.GetValueOrDefault(what) + 1;

        // --- the hook --------------------------------------------------------------------------------------------------
        // (Sylph's blow heals the party while the remaster works it out: what everybody had is kept, to heal what the ROM says)
        public static void Blow_Prefix(CalcControllerProvider __instance, out List<(CharacterParameterBase Who, int Hp)> __state)
        {
            __state = null;
            try
            {
                if (!CombatRules.Snes || !InBattle() || !(records.Ability(__instance.ability?.Id ?? 0) is { } r) || (r[4] & 0x7F) != Sylph) return;
                __state = new List<(CharacterParameterBase, int)>();
                foreach (var u in BattlePlugManager.Instance().GetPlayerUnits())
                    if (u?.BattleUnitDataInfo?.Parameter is { } p) __state.Add((p, p.CurrentHP));
            }
            catch (Exception e) { Hooks.WarnOnce("snesrules-before", e); }
        }

        public static void Blow_Postfix(CalcControllerProvider __instance, ICalcResult __result, List<(CharacterParameterBase Who, int Hp)> __state)
        {
            try
            {
                if (!CombatRules.Snes || !InBattle()) return;
                var result = __result?.TryCast<CalcResult>();
                if (result == null) return;
                var blow = Ask(__instance, out string what);
                if (blow == null) { Counts(what); return; }
                var before = (byte[])blow.On.Clone();
                blow.Strike(dice);
                Answer(blow, before, result, __instance.target);
                if (__state != null && blow.PartyHeal > 0) HealParty(__state, blow.PartyHeal);
                Counts(what);
            }
            catch (Exception e) { Hooks.WarnOnce("snesrules", e); }
        }

        // The remaster gives a weapon's paralysis, blindness ... on its own after a Fight and an Aim (battle_extra_data's
        // add_condition_weapon): the ROM's blow has them in it already.
        public static bool WeaponState_Prefix() => !(CombatRules.Snes && blowAnswered);

        static bool InBattle() => BattlePlugManager.Instance()?.IsBattle() == true;

        sealed class Dice : B.IDice
        {
            readonly Random random = new Random();
            public int Range(int low, int high) => high <= low ? low : random.Next(low, high + 1);
            public int Percent() => random.Next(100);
        }

        // --- what is asked ---------------------------------------------------------------------------------------------
        static B Ask(CalcControllerProvider p, out string what)
        {
            int ability = p.ability?.Id ?? 0, item = p.item?.ContentId ?? 0;
            var info = p.calcInfo;
            var me = p.attack;
            var them = p.target;
            var b = new B { Targets = info.targetSum };
            byte[] record = null, weapon = null, command = records.Command(ability);
            what = "left to the remaster";
            if (item > 0 && ability == Throw && records.Weapon(item) is { } thrown) { record = command; b.ThrownPower = thrown[7]; }
            else if (item > 0 && records.Item(item) is { } used) { record = used; command = null; }
            else if (command != null && (command[4] & 0x7F) != NoType) record = command;
            else if (command != null)
            {
                if (!strikes.Contains(ability)) return null;
                blowAnswered = false;
                weapon = Weapon(p.userCharaData, info.isDominantArm) ?? Weapon(p.userCharaData, !info.isDominantArm) ?? records.Weapon(0);
                if (fights.Contains(ability)) b.Targets = 0;            // (the ROM's Fight never says how many it is aimed at)
            }
            else if (ability > 0) record = records.Ability(ability);
            if (record == null && weapon == null)
            {
                if (ability > 0) unknown[ability] = unknown.GetValueOrDefault(ability) + 1;
                what = "no record";
                return null;
            }
            if (weapon != null) { b.Targetting = weapon[0]; b.Category = weapon[1]; b.Power = weapon[7]; b.Type = weapon[8] & 0x7F; b.P1 = weapon[9]; b.P2 = weapon[10]; b.P3 = weapon[11]; }
            else { b.Targetting = record[0]; b.Category = record[1]; b.Type = record[4] & 0x7F; b.P1 = record[5]; b.P2 = record[6]; b.P3 = record[7]; }
            if (left.Contains(b.Type) || !B.Knows(b.Type)) return null;

            var byUnit = BattleUtility.GetUnitData(me);
            var onUnit = me.Pointer == them.Pointer ? byUnit : BattleUtility.GetUnitData(them);
            b.By = Fighter(me, p.userCharaData, byUnit, info.userCorpsId, out b.ByPlace);
            b.On = me.Pointer == them.Pointer ? b.By : Fighter(them, p.targetCharaData, onUnit, info.targetCorpsId, out b.OnPlace);
            if (me.Pointer == them.Pointer) b.OnPlace = b.ByPlace;
            if (command != null) { b.By[B.CommandStatus] = command[2]; b.By[B.DamageMod] = command[3]; }
            if (((b.By[B.Status1] | b.On[B.Status1]) & (B.Mini | B.Toad)) != 0) b.First = First();
            b.CurrentHp = me.CurrentHP;
            b.OnIsHere = (b.On[B.Status1] & (B.Dead | B.Stone)) == 0;
            b.OnComesBack = b.OnPlace < B.Monsters;
            var party = UserDataManager.Instance();
            b.Escapes = b.Type == 0x6E ? party.BraveBladeEscapeCount : party.EscapeCount;
            if (b.Type == Coins) b.Gil = party.OwendGil;
            if (weapon != null) { blowAnswered = true; Sword(b, byUnit); }
            what = weapon != null ? "blows" : b.Type == NamedBlow || b.Type == 0x01 ? "monsters' blows" : item > 0 ? "items" : "spells";
            last = $"ability {ability}{(item > 0 ? $" item {item}" : "")} type {b.Type:X2}";
            return b;
        }

        static int Held(OwnedCharacterData who, EquipSlotType slot)
        {
            var all = who?.EquipmentData;
            return all != null && all.TryGetValue(slot, out var held) && held != null ? held.ContentId : 0;
        }

        static byte[] Weapon(OwnedCharacterData who, bool right)
        {
            int held = Held(who, right ? EquipSlotType.Slot1 : EquipSlotType.Slot2);
            return held is 0 or BareHand ? null : records.Weapon(held);
        }

        static byte Low(int v, int most = 0xFF) => (byte)Math.Clamp(v, 0, most);
        static void Word(byte[] f, int at, int v) { v = Math.Clamp(v, 0, 0xFFFF); f[at] = (byte)v; f[at + 1] = (byte)(v >> 8); }

        static byte[] First()
        {
            var u = BattlePlugManager.Instance().GetPlayerUnits()[0];
            return u?.BattleUnitDataInfo?.Parameter == null ? null : Fighter(u.BattleUnitDataInfo.Parameter, u.TryCast<BattlePlayerData>()?.ownedCharacterData, u, default, out _);
        }

        // Somebody as the ROM keeps them. The numbers are the remaster's own, gear and songs and all.
        static byte[] Fighter(CharacterParameterBase p, OwnedCharacterData own, BattleUnitData unit, Last.Defaine.User.CorpsId row, out int place)
        {
            var f = new byte[B.Size];
            f[B.Row] = (byte)(own != null && row == Last.Defaine.User.CorpsId.Back ? 0x80 : 0);
            f[B.Level] = Low(p.ConfirmedLevel());
            Word(f, B.Hp, p.CurrentHP); Word(f, B.MaxHp, p.ConfirmedMaxHp());
            Word(f, B.Mp, p.CurrentMP); Word(f, B.MaxMp, p.ConfirmedMaxMp());
            f[B.Strength] = Low(p.ConfirmedPower()); f[B.Agility] = Low(p.ConfirmedAgility());
            f[B.Vitality] = Low(p.ConfirmedVitality()); f[B.Magic] = Low(p.ConfirmedMagic());
            f[B.Evade] = Low(p.ConfirmedEvasionRate()); f[B.Defense] = Low(p.ConfirmedDefense());
            f[B.MagicEvade] = Low(p.ConfirmedAbilityEvasionRate()); f[B.MagicDefense] = Low(p.ConfirmedAbilityDefense());
            foreach (var x in p.ConfirmedResistanceAttributeList())
            {
                int bit = Array.IndexOf(elements, x.Key);
                int at = x.Value switch { 1 => B.Weak, 2 => B.Half, 3 => B.Immune, 4 => B.Absorb, _ => 0 };
                if (bit >= 0 && at > 0) f[at] |= (byte)(1 << bit);
            }
            // (what a member's gear makes stronger is the ROM's to say: the remaster's rows have more)
            void Raised(Il2CppSystem.Collections.Generic.List<int> all)
            {
                if (all == null) return;
                foreach (int a in all)
                    if (Array.IndexOf(elements, a) is var bit and >= 0) f[B.ElementUp] |= (byte)(1 << bit);
            }
            if (own == null) Raised(p.ConfirmedActiveAttributeList());
            else
            {
                if (p.BaseActiveAttributeList is { } born) Raised(new Il2CppSystem.Collections.Generic.List<int>(born.Cast<Il2CppSystem.Collections.Generic.IEnumerable<int>>()));
                Raised(p.TemporaryActiveAttributeList);
            }
            foreach (var x in p.ConfirmedResistanceCondtionList())
                if (x.Value == 1 && proofs.TryGetValue(x.Key, out var proof)) f[proof.At] |= (byte)proof.Bit;
            foreach (int kind in p.ConfirmedRaceList())
                if (kind > 0 && Array.IndexOf(species, kind) is var bit and >= 0) f[B.Kind] |= (byte)(1 << bit);
            foreach (var c in p.CurrentConditionList)
                foreach (var s in states)
                    if (c != null && s.Type == (ConditionType)c.ConditionType) f[s.At] |= (byte)s.Bit;
            if (own == null) Monster(f, p, unit, out place);
            else Member(f, own, unit, out place);
            return f;
        }

        static int Place(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<BattlePlayerData> units, BattleUnitData unit)
        {
            for (int i = 0; i < units.Length; i++) if (units[i] != null && units[i].Pointer == unit?.Pointer) return i;
            return 0;
        }

        static void Monster(byte[] f, CharacterParameterBase p, BattleUnitData unit, out int place)
        {
            var units = BattlePlugManager.Instance().GetEnemyUnits();
            place = B.Monsters;
            for (int i = 0; i < units.Length; i++) if (units[i] != null && units[i].Pointer == unit?.Pointer) place = B.Monsters + i;
            f[B.Attack1] = Low(p.ConfirmedAttack());
            f[B.Multiplier] = Low(p.ConfirmedDamageDiemeter());
            if (!(records.Monster(unit?.TryCast<BattleEnemyData>()?.GetMonster()?.Id ?? 0) is { } own)) return;
            f[B.CantEvade] = own[0]; f[B.Specialty] = own[1]; f[B.Kind] = own[3];
        }

        static void Member(byte[] f, OwnedCharacterData own, BattleUnitData unit, out int place)
        {
            place = Place(BattlePlugManager.Instance().GetPlayerUnits(), unit);
            // skills: the job's own, the equipped ones, and what the remaster lists as somebody's (a Freelancer's from mastered jobs)
            void Has(byte[] skill) { if (skill != null) { f[B.Passives1] |= skill[0]; f[B.Passives2] |= skill[1]; } }
            Has(records.Job(own.JobId));
            if (own.EquipmentAbilitys != null) foreach (int s in own.EquipmentAbilitys) Has(records.Skill(s));
            if (own.OwnedAbilityList != null) foreach (var s in own.OwnedAbilityList) Has(records.Skill(s?.Content?.Id ?? 0));
            int right = Held(own, EquipSlotType.Slot1), leftHand = Held(own, EquipSlotType.Slot2);
            void Hand(int item, int weaponAt, int shieldAt, int attackAt)
            {
                if (item == 0 || item == BareHand) return;
                if (records.Weapon(item) is { } w) { f[weaponAt] = 1; f[attackAt] = w[7]; f[B.WeaponProperties] |= w[5]; f[B.ElementUp] |= Raises(w); }
                else if (records.Armor(item) != null) f[shieldAt] = 1;
            }
            Hand(right, B.RightWeapon, B.RightShield, B.Attack1);
            Hand(leftHand, B.LeftWeapon, B.LeftShield, B.Attack2);
            if ((f[B.RightWeapon] | f[B.LeftWeapon]) == 0) f[B.RightWeapon] = 1;                 // the fists are one
            foreach (var slot in slots)
                if (records.Armor(Held(own, slot)) is { } a) { f[B.ArmorProperties] |= a[5]; f[B.ElementUp] |= Raises(a); }
        }

        // the elements a piece of gear makes stronger (the byte's high bit: it gives numbers)
        static byte Raises(byte[] gear) => (byte)((gear[3] & 0x80) != 0 ? 0 : gear[3] & 0x7F);

        // the magic sword somebody holds: the ROM's own spell of it, played on them
        static void Sword(B b, BattleUnitData unit)
        {
            var on = unit?.BattleUnitDataInfo?.BattleConditionFunction;
            if (on == null) return;
            foreach (var c in on)
            {
                var spell = c?.TryCast<MagicSwordConditionFunction>()?.GetAbility();
                if (spell == null || !(records.Ability(spell.Id) is { } r) || (r[4] & 0x7F) is < 0x03 or > 0x05) continue;
                new B { By = b.By, On = b.By, Type = r[4] & 0x7F, P1 = r[5], P2 = r[6], P3 = r[7] }.Strike(dice);
            }
        }

        // --- what is answered ------------------------------------------------------------------------------------------
        static void Answer(B b, byte[] before, CalcResult r, CharacterParameterBase target)
        {
            var was = r.GetHitType();
            var given = r.GetConditions();
            bool blow = b.Type >= 0x30 && b.Type <= 0x3C || b.Type is 0x01 or 0x02 or 0x64 or 0x6E or 0x72 or 0x73;
            void Say(int value, HitType type, HitType also = HitType.Non, int more = 0, CalcResult.MissType miss = CalcResult.MissType.Normal)
            {
                r.SetStatus(value, type, Math.Max(r.GetHitCount(), 1), given, false);
                r.SetSubStatus(more, also, false);
                r.SetMissType(miss);
            }
            if (b.Missed != 0)
            {
                given = new Il2CppSystem.Collections.Generic.List<Condition>();
                Say(0, HitType.Miss, miss: b.StoppedBy == B.ByGrasp ? CalcResult.MissType.Shiradori : CalcResult.MissType.Normal);
                r.SetIsDefend(b.StoppedBy is B.BySword or B.ByKnife or B.ByCape or B.ByAegis);
                r.SetIsProgCritical(false);
                return;
            }
            r.SetIsDefend(false);
            if (blow) given = Left(before, b.On);
            int hp = before[B.Hp] | before[B.Hp + 1] << 8, now = b.On[B.Hp] | b.On[B.Hp + 1] << 8, most = b.On[B.MaxHp] | b.On[B.MaxHp + 1] << 8;
            var hit = was == HitType.Golem ? HitType.Golem : b.Crit ? HitType.Critical : HitType.Hit;
            bool dies = b.OnDied || blow && (b.On[B.Status1] & ~before[B.Status1] & B.Dead) != 0;
            if (b.NoEffect) Say(0, HitType.Zero);
            else if (dies && blow) Say(hp, hit);
            else if (b.Damage >= 0 && b.OwnHeal >= 0) Say(b.Damage, hit, HitType.HpAbs, b.OwnHeal);
            else if (b.Heal >= 0 && b.OwnLoss >= 0) Say(-b.Heal, HitType.Hit, HitType.HpAbs, -b.OwnLoss);           // the undead drink it back
            else if (b.MpDamage >= 0 && b.OwnMpHeal >= 0) Say(b.MpDamage, HitType.MPHit, HitType.MpAbs, b.OwnMpHeal);
            else if (b.MpHeal >= 0 && b.OwnMpLoss >= 0) Say(-b.MpHeal, HitType.MPHit, HitType.MpAbs, -b.OwnMpLoss);
            else if (b.MpDamage >= 0) Say(b.MpDamage, HitType.MPHit);
            else if (b.MpHeal >= 0) Say(0, HitType.Recovery, HitType.MPRecovery, b.MpHeal);
            // a cure is the remaster's kind of number even where it hurts: it turns it around by itself for the undead
            else if (was == HitType.Recovery && (b.Damage >= 0 || b.Heal >= 0)) Say(Math.Max(b.Damage, b.Heal), HitType.Recovery);
            else if (b.Heal >= 0) Say(-b.Heal, HitType.Hit);
            else if (b.Damage > 0) Say(b.Damage, hit);
            else if (b.Damage == 0) Say(0, blow && given.Count > 0 ? HitType.Hit : HitType.Zero);
            else if (now > hp || b.Type == Kills && B.IsUndead(before) || was == HitType.Recovery && now == most) Say(most, HitType.Recovery);
            else if (now < hp) Say(hp - now, HitType.Hit, miss: CalcResult.MissType.NonView);
            else if (was == HitType.Miss) Stands(b, before, Say, ref given);
            else if (was is HitType.Hit or HitType.Critical && r.GetValue() != 0) Say(0, HitType.Hit);                 // a state alone, on the SNES
            r.SetIsProgCritical(b.Crit);
        }

        delegate void Words(int value, HitType type, HitType also = HitType.Non, int more = 0, CalcResult.MissType miss = CalcResult.MissType.Normal);

        // a state the ROM gives where the remaster missed: a hit, and the remaster adds what the spell's row says; Mini and
        // Toad on somebody who has it take it away
        static void Stands(B b, byte[] before, Words say, ref Il2CppSystem.Collections.Generic.List<Condition> given)
        {
            int gone = b.Type == SwitchesState ? before[B.Status1] & ~b.On[B.Status1] : 0;
            given = new Il2CppSystem.Collections.Generic.List<Condition>();
            foreach (var s in states)
                if (s.At == B.Status1 && (gone & s.Bit) != 0) given.Add(MasterManager.Instance.GetData<Condition>(s.Row));
            say(0, gone != 0 ? HitType.RecoveryCondition : HitType.Hit);
        }

        // the conditions a blow leaves
        static Il2CppSystem.Collections.Generic.List<Condition> Left(byte[] before, byte[] after)
        {
            var all = new Il2CppSystem.Collections.Generic.List<Condition>();
            foreach (var s in states)
                if (s.Row > 0 && (after[s.At] & ~before[s.At] & s.Bit) != 0 && MasterManager.Instance.GetData<Condition>(s.Row) is { } c) all.Add(c);
            return all;
        }

        static void HealParty(List<(CharacterParameterBase Who, int Hp)> before, int heal)
        {
            foreach (var (who, hp) in before)
            {
                if (hp <= 0 || BattleUtility.CheckHaveCondition(who.CurrentConditionList, ConditionType.UnableFight)) continue;
                int should = Math.Min(hp + heal, who.ConfirmedMaxHp());
                if (should != who.CurrentHP) BattleUtility.ChangeTemporaryParameter(who, ParameterType.HP, should - who.CurrentHP);
            }
        }

        static Dictionary<int, (int, int)> Proofs()
        {
            var all = new Dictionary<int, (int, int)>();
            var bytes = new[]
            {
                new[] { new[] { 9 }, new[] { 38 }, new[] { 10 }, new[] { 19 }, new[] { 13 }, new[] { 14 }, new[] { 11 }, new[] { 5 } },
                new[] { new[] { 21 }, new[] { 21 }, new[] { 6, 99, 100, 112 }, new[] { 20 }, new[] { 12 }, new[] { 8, 101 }, new[] { 7 }, new[] { 37 } },
                new[] { new[] { 22 }, new int[0], new[] { 27 }, new int[0], new[] { 28, 104, 105 }, new int[0], new[] { 26, 106 }, new[] { 26, 106 } },
            };
            for (int i = 0; i < bytes.Length; i++)
                for (int bit = 0; bit < 8; bit++)
                    foreach (int c in bytes[i][bit]) all[c] = (B.Proof1 + i, (all.TryGetValue(c, out var o) ? o.Item2 : 0) | 1 << bit);
            return all;
        }

        // --- the port's records ----------------------------------------------------------------------------------------
        sealed class Records
        {
            readonly Dictionary<int, byte[]> abilities, commands, weapons, armor, items, monsters, jobs, skills;

            Records(JsonElement d)
            {
                abilities = Hex(d, "abilities"); commands = Hex(d, "commands"); weapons = Hex(d, "weapons"); armor = Hex(d, "armor"); items = Hex(d, "items");
                jobs = Hex(d, "jobs"); skills = Hex(d, "skills");
                foreach (var (list, blow) in new[] { ("blows", "monster fight"), ("named", "named blow") })
                {
                    var record = Convert.FromHexString(d.GetProperty(blow).GetString());
                    foreach (var a in d.GetProperty(list).EnumerateArray()) abilities[a.GetInt32()] = record;
                }
                monsters = d.GetProperty("monsters").EnumerateObject().ToDictionary(m => int.Parse(m.Name), m => m.Value.EnumerateArray().Select(n => (byte)n.GetInt32()).ToArray());
            }

            static Dictionary<int, byte[]> Hex(JsonElement d, string table) =>
                d.GetProperty(table).EnumerateObject().ToDictionary(x => int.Parse(x.Name), x => Convert.FromHexString(x.Value.GetString()));

            internal static Records Read(string path)
            {
                using var doc = JsonDocument.Parse(File.ReadAllBytes(path));
                return new Records(doc.RootElement);
            }

            internal byte[] Ability(int id) => abilities.GetValueOrDefault(id);
            internal byte[] Job(int id) => jobs.GetValueOrDefault(id);
            internal byte[] Skill(int content) => skills.GetValueOrDefault(content);
            internal byte[] Command(int ability) => commands.GetValueOrDefault(ability);
            internal byte[] Weapon(int content) => weapons.GetValueOrDefault(content);
            internal byte[] Armor(int content) => armor.GetValueOrDefault(content);
            internal byte[] Item(int content) => items.GetValueOrDefault(content);
            internal byte[] Monster(int id) => monsters.GetValueOrDefault(id);
        }
    }
}
#endif
