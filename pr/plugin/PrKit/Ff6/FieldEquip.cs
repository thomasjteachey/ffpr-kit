using System;

namespace PrKit.Ff6
{
    // Equipment changes an event makes to one character: the SNES's 8D <character> (that character's equipment back to
    // the bag) as SysCall "KIT:unequip <PR character id>", which the shared event translator (tools/event_translate.py)
    // writes when a scene unequips some characters but not all 14 (all 14: the PR's own "全員の装備を外す"). The PR has
    // no per-character script command; this calls the game's OwnedCharacterClient.RemoveAllEquip for that character.
    // "KIT:unequip <id> <CAT:N>": only once that story flag is on, where the SNES asks first whether they have joined at all.
    // "KIT:dress <PR character id>": somebody new, in the gear of their own record (the SNES's 40 <character> <record>).
    // "KIT:optimize <PR character id>" gives a character the game's best equipment (SystemCall.SetStrongestEquipCommon).
    // A plugin opts in once: FieldEquip.Enable(harmony, () => modActive).
    public static class FieldEquip
    {
        public const string Unequip = "KIT:unequip", Optimize = "KIT:optimize", Dress = "KIT:dress";
        static bool enabled;

        public static void Enable(HarmonyLib.Harmony h, Func<bool> isActive)
        {
            if (enabled) return;
            enabled = true;
            SysCalls.Register(h, Unequip, (args, mc) => args.Length > 0 && int.TryParse(args[0], out int who) && (args.Length == 1 || On(args[1])) ? Run(Unequip, who) : 0, isActive);
            SysCalls.Register(h, Dress, (args, mc) => args.Length == 1 && int.TryParse(args[0], out int who) ? Run(Dress, who) : 0, isActive);
            SysCalls.Register(h, Optimize, (args, mc) => args.Length == 1 && int.TryParse(args[0], out int who) ? Run(Optimize, who) : 0, isActive);
            RegisterHarness();
        }

        // a story flag, "1:215"
        static bool On(string flag)
        {
            var p = flag.Split(':');
            return p.Length == 2 && int.TryParse(p[0], out int cat) && int.TryParse(p[1], out int n) && global::Last.Interpreter.DataStorage.Instance is { } store &&
                store.Get(global::Last.Interpreter.DataStorage.Category.kScenarioFlag1 + (cat - 1), n) != 0;
        }

        static global::Last.Data.User.OwnedCharacterData Character(int who)
        {
            var udm = global::Last.Management.UserDataManager.Instance();
            if (udm?.OwnedCharacterList != null)
                foreach (var x in udm.OwnedCharacterList)
                    if (x?.characterStatusId == who) return x;
            return null;
        }

        // a mod whose equipment a test reads calls this itself when it doesn't use the commands
        public static void RegisterHarness() => Harness.Register("kitequip", Probe, "kitequip <PR character id> [unequip|optimize|dress]: the character's " +
            "equipment (content id per slot 1-6, 'missing': a slot the character doesn't have, which stops the game's own lookups), after running KIT:unequip / KIT:optimize / KIT:dress on it when asked");

        static string Probe(string[] a)
        {
            if (a.Length < 1 || !int.TryParse(a[0], out int who)) return "error: kitequip <PR character id> [unequip|optimize]";
            if (a.Length > 1) Run(a[1] == "optimize" ? Optimize : a[1] == "dress" ? Dress : Unequip, who);
            var c = Character(who);
            if (c == null) return $"kitequip {who}: no such character";
            var eq = c.EquipmentData;
            var slots = new System.Collections.Generic.List<string>();
            for (int k = 1; k <= 6; k++)
            {
                var key = (global::Last.Defaine.EquipSlotType)k;
                slots.Add(eq == null || !eq.ContainsKey(key) ? "missing" : eq[key] != null ? eq[key].ContentId.ToString() : "-");
            }
            return $"kitequip {who}{(a.Length > 1 ? " after " + a[1] : "")}: {c.Name} slots {string.Join(" ", slots)}";
        }

        // command: Unequip, Optimize or Dress; who: the PR character id (a mod's own SysCall names can call this too)
        public static int Run(string command, int who)
        {
            var oc = Character(who);
            if (oc == null)
            {
                Kit.Info($"[kit] {command} {who}: no such character yet");
                return 0;
            }
            if (command == Unequip) new global::Last.Management.OwnedCharacterClient().RemoveAllEquip(oc.Id);
            else if (command == Dress) PrKit.Engine.Wardrobe.Dress(oc, PrKit.Engine.Wardrobe.Own(oc));
            else global::Last.Interpreter.Instructions.SystemCall.Current.SetStrongestEquipCommon(who);
            return 0;
        }
    }
}
