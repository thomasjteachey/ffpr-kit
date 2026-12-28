#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using System.Collections.Generic;
using System.Reflection;
using Last.Battle;
using Last.Data;
using Last.Data.User;
using Last.Management;

namespace PrKit
{
    // A fighter's numbers by name, as the battle's formulas read them (what is worn, jobs and statuses counted in), and
    // writes to them that last the battle: the base moves by the difference, everything counted on top stays. A party member's
    // numbers are the character's own, so their bases go back when the battle is over.
    public static class FighterStats
    {
        public static readonly string[] Names =
        {
            "Level", "Power", "Vitality", "Agility", "Intelligence", "Spirit", "Attack", "Defense", "AbilityDefense", "Magic",
            "AccuracyRate", "AccuracyCount", "EvasionRate", "EvasionCount", "DefenseCount", "MagicDefenseCount", "AbilityDefenseRate",
            "AbilityEvasionRate", "CriticalRate", "DamageDiameter",
        };

        sealed class Accessor { public MethodInfo Read; public object[] Args; public PropertyInfo Base; }
        static readonly Dictionary<string, Accessor> known = new Dictionary<string, Accessor>(StringComparer.OrdinalIgnoreCase);

        static Accessor Of(string name)
        {
            if (known.TryGetValue(name, out var a)) return a;
            string exact = Array.Find(Names, n => n.Equals(name, StringComparison.OrdinalIgnoreCase));
            var t = typeof(CharacterParameterBase);
            // the PR's own spelling of one reader differs from its field's
            var read = exact == null ? null : t.GetMethod(exact == "DamageDiameter" ? "ConfirmedDamageDiemeter" : "Confirmed" + exact);
            a = read == null ? null : new Accessor
            {
                Read = read, Args = read.GetParameters().Length == 0 ? null : new object[] { false }, Base = t.GetProperty("Base" + exact),
            };
            return known[name] = a;
        }

        public static bool Has(string name) => Of(name) != null;
        public static bool CanSet(string name) => Of(name)?.Base != null;

        public static int Get(CharacterParameterBase p, string name) => p != null && Of(name) is Accessor a ? (int)a.Read.Invoke(p, a.Args) : 0;
        public static int Get(BattleUnitData u, string name) => Get(u?.BattleUnitDataInfo?.Parameter, name);

        // returns the number as it reads afterwards (the game's own caps hold)
        public static int Set(CharacterParameterBase p, string name, int value)
        {
            if (p == null || Of(name) is not Accessor a) return 0;
            if (a.Base == null) return Get(p, name);
            int was = (int)a.Base.GetValue(p), now = was + value - Get(p, name);
            a.Base.SetValue(p, now);
            if (p.TryCast<PlayerCharacterParameter>() != null && Owner(p) is int id)
            {
                if (moved.Count == 0) { BattleLifecycle.Exited -= Restore; BattleLifecycle.Exited += Restore; }
                moved[(id, a.Base)] = (moved.TryGetValue((id, a.Base), out var m) ? m.From : was, now);
            }
            return Get(p, name);
        }

        static readonly Dictionary<(int Character, PropertyInfo Number), (int From, int To)> moved = new();

        static int? Owner(CharacterParameterBase p)
        {
            foreach (var u in BattleProbes.Players())
                if (u.BattleUnitDataInfo?.Parameter?.Pointer == p.Pointer) return u.TryCast<BattlePlayerData>()?.ownedCharacterData?.Id;
            return null;
        }

        // on the characters as they are now: the one who gained a level is a new object
        static void Restore(BattleEndJugment.ResultType _)
        {
            foreach (var ((id, number), (from, to)) in moved)
                try
                {
                    foreach (var c in UserDataManager.Instance().OwnedCharacterList)
                        if (c?.Id == id && c.Parameter is CharacterParameterBase p) number.SetValue(p, Restored((int)number.GetValue(p), from, to));
                }
                catch (Exception e) { Hooks.WarnOnce("a fighter's number after the battle", e); }
            moved.Clear();
        }

        // a base that moved from one number to another in a battle, once it's over: a level gained at its end stays, whether the
        // game added it to the moved number or worked the base out anew
        public static int Restored(int now, int from, int to)
        {
            int onMoved = now - to, onOwn = now - from;
            return onMoved >= 0 && (onOwn < 0 || onMoved <= onOwn) ? from + onMoved : now;
        }

        public static int Set(BattleUnitData u, string name, int value) => Set(u?.BattleUnitDataInfo?.Parameter, name, value);
    }
}
#endif
