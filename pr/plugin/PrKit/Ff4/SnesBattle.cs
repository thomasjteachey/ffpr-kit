#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data;

namespace PrKit.Ff4
{
    // The battle rules an installed port asks for in its combat.json under "ff4_battle", written by tools/ff4_battle.py from
    // the mod's ROM. The rules are FF IV's SNES ones; every number, item and ability is the port's. Without that block
    // nothing here is hooked. Each rule stands in a file of its own (Snes*.cs) and takes its part of the block:
    //   hit_limit         the most one hit does (SnesFight)
    //   fight             the SNES's own arithmetic for a weapon's hit (SnesFight)
    //   blows             {monster: {"elements", "conditions"}}: what a monster's plain blow carries; "weak", "very_weak": elements a
    //                     blow finds it weak to though its row resists them (SnesFight)
    //   opposites         the elements that armor against one lays its wearer open to (SnesWards)
    //   arms              what the held weapons, fists and a bow with its arrows add up to (SnesArms)
    //   sweeps            {ability: {...}}: the attacks on every monster at once
    //   monsters, mixed   how the monsters evade blows and spells; battles whose monsters are put together anew (SnesMonsters)
    //   spells            what spells, attacks, casts and items do, by their records (SnesRecords)
    //   swings            how many swings a hand shows (SnesSwings)
    //   acts              what an act brings with it: a weapon's cast, a price, a status, a change of numbers (SnesActs)
    //   steal             the chance, the thief's penalty, which item, and the hits that steal (SnesThief)
    //   rewards           drops, gil and EXP by what is worn (SnesRewards)
    //   salve             a used-up item for everyone (SnesSalve)
    //   regen             the party-wide healing over time (SnesRegen)
    //   opening, late     an act before anyone's, battles the party starts late in (SnesOpening)
    //   pass_turn         a key that lets a fighter's turn go by (SnesPassTurn)
    //   magnetism         the maps where metal gear stops its wearer (SnesMagnet)
    //   grounds           the background of each map's fights (SnesGrounds)
    //   growth            items that raise several numbers for good (SnesGrowth)
    //   arrivals          a party member who comes in the middle (SnesArrivals)
    //   held              battles in which the party gets no turn before a monster has done an act: {"<monster party>": [ability..]} (SnesHeld)
    //   auto              battles that play themselves (SnesAuto)
    //   forms             monsters that come, turn into others or can't be touched (SnesForms)
    // Harness: `ff4battle` (what is on), `ff4calc` (every calculated hit with its inputs).
    public static class SnesBattle
    {
        public const string Setting = "ff4_battle";

        static readonly PortRule rule = new PortRule("FF IV battle rules", Setting);
        static readonly List<string> parts = new List<string>();
        static JsonElement data;

        public static bool On { get; private set; }

        public static void Start(Harmony h)
        {
            if (!Game.Is(PrGame.FF4)) return;
            rule.Start(() =>
            {
                data = CombatRules.PortSetting(Setting) ?? default;
                if (data.ValueKind != JsonValueKind.Object) return $"{Setting} is no object";
                On = true;
                Harness.Register("ff4battle", _ => $"ff4 battle: {rule.State}; {string.Join("; ", parts)}", "ff4battle: the port's SNES battle rules and what each hooked");
                Part("hit limit", () => SnesHitLimit.Apply(Number("hit_limit")));
                Part("fight", () => SnesFight.Apply(h, data));
                Part("spells", () => SnesSpells.Apply(h));
                Part("wards", () => SnesWards.Apply(h));
                Part("arms", () => SnesArms.Apply(h));
                Part("monsters", () => SnesMonsters.Apply(h));
                Part("records", () => SnesRecords.Apply(h));
                Part("swings", () => SnesSwings.Apply(h));
                Part("acts", () => SnesActs.Apply(h));
                Part("steal", () => SnesThief.Apply(h));
                Part("rewards", () => SnesRewards.Apply(h));
                Part("opening", () => SnesOpening.Apply(h));
                Part("regen", () => SnesRegen.Apply(h));
                Part("salve", () => SnesSalve.Apply(h));
                Part("pass turn", () => SnesPassTurn.Apply(h));
                Part("forms", () => SnesForms.Apply(h));
                Part("rows", SnesRanks.Apply);
                Part("auto", () => SnesAuto.Apply(h));
                Part("arrivals", () => SnesArrivals.Apply(h));
                Part("held", SnesHeld.Apply);
                Part("magnetism", () => SnesMagnet.Apply(h));
                Part("grounds", () => SnesGrounds.Apply(h));
                Part("growth", () => SnesGrowth.Apply(h));
                Part("helpers", SnesHelpers.Apply);
                return null;
            });
        }

        internal static void Update()
        {
            if (!On) return;
            BattleLifecycle.Update();
            SnesThief.Update();
        }

        static void Part(string name, Func<string> start)
        {
            string state;
            try { state = start() ?? "on"; }
            catch (Exception e) { state = "failed: " + e.Message; Kit.Error($"[ff4battle] {name}: {e}"); }
            parts.Add($"{name}: {state}");
            Kit.Info($"[ff4battle] {name}: {state}");
        }

        internal static bool Has(string name) => data.ValueKind == JsonValueKind.Object && data.TryGetProperty(name, out _);
        internal static JsonElement? Part(string name) => data.ValueKind == JsonValueKind.Object && data.TryGetProperty(name, out var v) ? v : null;
        internal static int Number(string name, int otherwise = 0) => Number(data, name, otherwise);

        internal static int Number(JsonElement e, string name, int otherwise = 0) =>
            e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out int n) ? n : otherwise;

        internal static bool Flag(JsonElement e, string name) =>
            e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.True;

        internal static HashSet<int> Numbers(JsonElement e, string name) =>
            e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Array
                ? v.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.Number).Select(x => x.GetInt32()).ToHashSet() : new HashSet<int>();

        // the same in the order they stand
        internal static int[] NumberList(string name) => NumberList(data, name);
        internal static int[] NumberList(JsonElement of, string name) => List(of, name).Where(x => x.ValueKind == JsonValueKind.Number).Select(x => x.GetInt32()).ToArray();

        // {"<id>": {...}}: a table of rows by a PR id
        internal static Dictionary<int, JsonElement> Rows(string name) => Rows(data, name);

        internal static Dictionary<int, JsonElement> Rows(JsonElement of, string name)
        {
            var rows = new Dictionary<int, JsonElement>();
            if (of.ValueKind == JsonValueKind.Object && of.TryGetProperty(name, out var e) && e.ValueKind == JsonValueKind.Object)
                foreach (var p in e.EnumerateObject()) if (int.TryParse(p.Name, out int id)) rows[id] = p.Value;
            return rows;
        }

        internal static IEnumerable<JsonElement> List(JsonElement of, string name) =>
            of.ValueKind == JsonValueKind.Object && of.TryGetProperty(name, out var e) && e.ValueKind == JsonValueKind.Array ? e.EnumerateArray() : Enumerable.Empty<JsonElement>();

        internal static string Text(JsonElement of, string name) =>
            of.ValueKind == JsonValueKind.Object && of.TryGetProperty(name, out var e) && e.ValueKind == JsonValueKind.String ? e.GetString() : null;

        internal static string[] Texts(JsonElement of, string name) =>
            List(of, name).Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString()).ToArray();

        // an event switch of the mod's story, as the event VM holds it
        internal static bool Switch(int number) => Events.SnesEventRunner.State?.Bit(number) == true;

        // the fighter a set of numbers belongs to: a calculation is handed the numbers alone
        internal static BattleUnitData UnitOf(CharacterParameterBase p)
        {
            var battle = p == null ? null : BattlePlugManager.Instance();
            if (battle == null) return null;
            foreach (var u in battle.GetPlayerUnits()) if (u?.BattleUnitDataInfo?.Parameter?.Pointer == p.Pointer) return u;
            foreach (var u in battle.GetEnemyUnits()) if (u?.BattleUnitDataInfo?.Parameter?.Pointer == p.Pointer) return u;
            return null;
        }

        // the battle's dice: a to b, both included, as the SNES's RandXA
        static readonly Random random = new Random();
        internal static Func<int, int, int> Dice = (a, b) => b <= a ? a : random.Next(a, b + 1);

        // Every calculated hit with its inputs, for tests: `ff4calc on`, then the lines in the battle log and the plugin's log
        static bool tell;

        internal static void Tell(Func<string> line)
        {
            if (!tell) return;
            string text = "[ff4calc] " + line();
            Kit.Info(text);
            Harness.Note(text);
        }

        internal static void RegisterTell() => Harness.Register("ff4calc", a =>
        {
            if (a.Length > 0) tell = a[0] == "on";
            if (a.Length > 1)
                Dice = a[1] switch
                {
                    "low" => (from, to) => from,
                    "high" => (from, to) => Math.Max(from, to),
                    _ => (from, to) => to <= from ? from : random.Next(from, to + 1),
                };
            return $"ff4calc {(tell ? "on" : "off")}{(a.Length > 1 ? ", dice " + a[1] : "")}";
        }, "ff4calc on|off [low|high|free]: every calculated hit with its inputs in the log; the dice always the lowest or highest, or free");
    }
}
#endif
