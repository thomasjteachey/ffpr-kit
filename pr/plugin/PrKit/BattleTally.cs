#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Battle;
using Last.Data.Master;
using Last.Management;

namespace PrKit
{
    // One number in the save that battles move, and weapons as strong as it: what a mod does with Brave Blade and Chicken Knife
    // on the SNES. A port's combat.json asks for it:
    //   "battle_tally": {"word": 0, "won": 1, "ran": -1, "least": 1, "most": 255, "attack": {"<weapon>": 1, "<weapon>": -1}}
    // word: which of the event state's words holds it (it is saved with the switches). A fight won adds `won`, one run from
    // `ran`, kept from `least` to `most`; at first it is 0. attack: the weapon's own is the tally (1), or 256 less it (-1), in
    // a byte. Harness: `tally [n]`.
    public static class BattleTally
    {
        public const string Setting = "battle_tally";

        static readonly PortRule rule = new PortRule("battle tally", Setting);
        static readonly Dictionary<int, int> weapons = new Dictionary<int, int>();
        static int word, won, ran, least, most, shown = -1;
        static bool on;

        public static string State => rule.State;

        public static void Start() => rule.Start(() =>
        {
            if (CombatRules.PortSetting(Setting) is not { ValueKind: JsonValueKind.Object } data) return $"{Setting} is no object";
            int N(string name) => data.TryGetProperty(name, out var v) ? v.GetInt32() : 0;
            (word, won, ran, least, most) = (N("word"), N("won"), N("ran"), N("least"), N("most"));
            weapons.Clear();
            if (data.TryGetProperty("attack", out var list)) foreach (var p in list.EnumerateObject()) weapons[int.Parse(p.Name)] = p.Value.GetInt32();
            BattleLifecycle.Exited += Count;
            on = true;
            Harness.Register("tally", a =>
            {
                if (a.Length > 0 && int.TryParse(a[0], out int n)) Set(n);
                Update();
                return $"tally: {Now}; " + string.Join(", ", weapons.Keys.Select(w => $"weapon {w} attack {Master.Get<Weapon>(w)?.Attack}"));
            }, "tally [n]: the count that won battles raise and escapes lower, and the weapons it makes strong");
            return null;
        });

        static ushort[] Words => Events.SnesEventRunner.State?.Words is { } w && word < w.Length ? w : null;
        static int Now => Words?[word] ?? 0;

        static void Set(int n)
        {
            if (Words is { } w) w[word] = (ushort)n;
        }

        // the counter's own arithmetic: a byte, and never under `least` once it was moved
        internal static int After(int tally, int by, int least, int most) => Math.Max(least, Math.Min(most, by < 0 ? (tally + by) & 0xFF : tally + by));

        static void Count(BattleEndJugment.ResultType how)
        {
            int by = how == BattleEndJugment.ResultType.Win ? won : how == BattleEndJugment.ResultType.Escape ? ran : 0;
            if (by == 0 || Words == null) return;
            int before = Now;
            Set(After(before, by, least, most));
            Kit.Info($"[tally] {how}: {before} -> {Now}");
        }

        // every frame, from the plugin's runner; a battle keeps the numbers it began with
        public static void Update()
        {
            if (!on) return;
            BattleLifecycle.Update();
            if (!Master.Ready || Words == null || Now == shown || BattlePlugManager.Instance()?.IsBattle() == true) return;
            shown = Now;
            foreach (var (id, sign) in weapons)
                if (Master.Get<Weapon>(id) is Weapon row) row.Attack = (shown * sign) & 0xFF;
            var party = UserDataManager.Instance()?.OwnedCharacterList;
            if (party == null) return;
            foreach (var c in party)
                if (c?.EquipmentData != null && Holds(c)) c.UpdateParameter();
        }

        static bool Holds(Last.Data.User.OwnedCharacterData c)
        {
            foreach (var e in c.EquipmentData)
                if (e.Value?.Weapon is Weapon w && weapons.ContainsKey(w.Id)) return true;
            return false;
        }
    }
}
#endif
