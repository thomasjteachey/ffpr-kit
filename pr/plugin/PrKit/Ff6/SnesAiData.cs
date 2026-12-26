using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;

namespace PrKit.Ff6
{
    // A mod's SNES monster AI as the porter exports it (tools/port_ai.py snes_ai_data): SNES monster id ->
    // its AI script (main and counter sections), its Battle / special abilities; SNES attack index -> PR
    // ability; battle lines; the formations' slots. A mod ships it in each seed,
    // another in its data file; SnesAiHost runs the scripts with it.
    public sealed class SnesAiData
    {
        public int Version;
        public SnesAiRules Rules = SnesAiRules.Vanilla;
        public Dictionary<int, byte[]> Scripts = new Dictionary<int, byte[]>();
        public Dictionary<int, int> Battle = new Dictionary<int, int>(), Special = new Dictionary<int, int>();
        public int[] Attacks = Array.Empty<int>(), Items = Array.Empty<int>();
        public Dictionary<int, string[]> Messages = new Dictionary<int, string[]>();      // own text (no PR line)
        public Dictionary<int, string[]> MessageKeys = new Dictionary<int, string[]>();   // the PR's own lines
        public HashSet<int> Plugin = new HashSet<int>();   // SNES ids whose turns the plugin runs (the shim)
        // Null marks a package made before the porter exported ability classifications.
        public Dictionary<int, int> AbilityAiTypes;
        public Dictionary<int, int[]> PartySlots = new Dictionary<int, int[]>();   // party -> SNES slot of cells 1-9 (-1 none)
        public Dictionary<int, int> Copies = new Dictionary<int, int>();   // PR monster copy -> the SNES monster it stands for
        // the mod's items and commands as PR abilities (port_ai.item_abilities): SNES item -> ability, command -> ability
        public Dictionary<int, int> ItemUse = new Dictionary<int, int>(), Throws = new Dictionary<int, int>(), Commands = new Dictionary<int, int>();
        // party -> each SNES slot's member: {SNES id, cell, shown at start (1/0), the PR party lists it (1/0)}, or null
        public Dictionary<int, int[][]> PartyMembers = new Dictionary<int, int[][]>();
        public Dictionary<int, int> Weak = new Dictionary<int, int>();          // SNES monster -> weak element bits
        public Dictionary<int, int> Formations = new Dictionary<int, int>();    // PR party -> SNES formation
        // Monsters whose scripts decide whether the unit dies or recovers at 0 HP.
        public HashSet<int> BossDeath = new HashSet<int>();
        // SNES monster -> {its battle event (F7) -> the PR monster mode the plugin sets}: the PR's own battle
        // script reads that mode (GetEnemyMode) and plays the scene (a mod's Vargas: event 07, Mash joins)
        public Dictionary<int, Dictionary<int, int>> EventModes = new Dictionary<int, Dictionary<int, int>>();
        // SNES monster -> {its battle event (F7) -> the story_mes keys of the event's talk}: events with only
        // talk that the PR has no scene for, shown as the monster's battle lines (a mod's Kaiser, Ziegfried, Wrexsoul)
        public Dictionary<int, Dictionary<int, string[]>> EventLines = new Dictionary<int, Dictionary<int, string[]>>();
        public HashSet<string> ConfirmLines = new HashSet<string>();
        // SNES monster -> {attack -> a mask of formation slots removed by the attack's SNES effect}.
        public Dictionary<int, Dictionary<int, int>> AttackExits = new Dictionary<int, Dictionary<int, int>>();
        // SNES monsters whose fight the PR's battle script ends (its scripted exit: the host leaves their
        // "end the battle" / "everyone dies like a boss" to it), and bosses that wait at 0 HP for good (their
        // script keeps fighting there: a mod's Vargas until Pummel), not the host's one-minute limit
        public HashSet<int> PrEnds = new HashSet<int>(), ZeroWait = new HashSet<int>();
        // Held SNES monster -> PR player ability -> SNES attack it resolves to in this fight.
        public Dictionary<int, Dictionary<int, int>> ZeroHpPlayerMoves = new Dictionary<int, Dictionary<int, int>>();
        // SNES monsters whose formation change (F2) the fight's PR battle routine stages after their death (a mod's
        // Intangir: the PR brings in Intangir Z itself): at F2 the host lets the monster die the game's way
        public HashSet<int> FormationDeaths = new HashSet<int>();
        // SNES sound cue -> PR sound effect, for the sounds a script plays (FA 09)
        public Dictionary<int, int> Cues = new Dictionary<int, int>();
        // Current SNES formation -> requested SNES formation -> imported PR party layout.
        public Dictionary<int, Dictionary<int, int>> FormationChanges = new Dictionary<int, Dictionary<int, int>>();
        public HashSet<int> FormationFinalOnly = new HashSet<int>();
        // parties whose PR battle script hides a member the mod's formation shows from the start (Shiva by
        // NoSelect): the host lifts it in the battle's first seconds
        public HashSet<int> StartShows = new HashSet<int>();
        // Formations preloaded by the porter keep their hidden members on the native AI scheduler.
        public HashSet<int> PreloadedParties = new HashSet<int>();
        // SNES monsters in fights whose PR battle routine decides who is on screen (Chadarnook's switch, Air
        // Force's bays, the Stooges...): their scripts run, their own bring-ins and hides are the routine's
        public HashSet<int> PrEntrances = new HashSet<int>();
        // SNES battle event bits a mod's scene reads after the fight, each on a PR flag: the battle var
        // ($04-$17 hold $1DC9-$1DDC), its mask and the flag's DataStorage category / index (a mod's Dadaluma:
        // fed Dried Meat, battle bit 4F, a Hell Claw after; tools/port_ai.py "event_bits")
        public List<(int Var, int Mask, string Category, int Index)> EventBits = new List<(int, int, string, int)>();

        public static byte[] Hex(string h)
        {
            h ??= "";
            var bytes = new byte[h.Length / 2];
            for (int i = 0; i < bytes.Length; i++) bytes[i] = Convert.ToByte(h.Substring(2 * i, 2), 16);
            return bytes;
        }

        // the snes_ai object of a mod's data file
        public static SnesAiData Parse(JsonElement sai)
        {
            var d = new SnesAiData();
            static void Ints(JsonElement o, string key, Dictionary<int, int> into)
            {
                if (o.TryGetProperty(key, out var m) && m.ValueKind == JsonValueKind.Object)
                    foreach (var p in m.EnumerateObject()) into[int.Parse(p.Name)] = p.Value.GetInt32();
            }
            static void Lines(JsonElement o, string key, Dictionary<int, string[]> into)
            {
                if (o.TryGetProperty(key, out var m) && m.ValueKind == JsonValueKind.Object)
                    foreach (var p in m.EnumerateObject()) into[int.Parse(p.Name)] = p.Value.EnumerateArray().Select(x => x.GetString() ?? "").ToArray();
            }
            if (sai.TryGetProperty("version", out var v) && v.ValueKind == JsonValueKind.Number) d.Version = v.GetInt32();
            foreach (var p in sai.GetProperty("scripts").EnumerateObject()) d.Scripts[int.Parse(p.Name)] = Hex(p.Value.GetString());
            Ints(sai, "battle", d.Battle);
            Ints(sai, "special", d.Special);
            d.Attacks = sai.GetProperty("attacks").EnumerateArray().Select(x => x.GetInt32()).ToArray();
            int[] attackTargets = null;   // each attack's targeting byte (SnesAiRules.AttackTargets)
            if (sai.TryGetProperty("attack_targets", out var at) && at.ValueKind == JsonValueKind.Array)
                attackTargets = at.EnumerateArray().Select(x => x.GetInt32()).ToArray();
            if (sai.TryGetProperty("items", out var its)) d.Items = its.EnumerateArray().Select(x => x.GetInt32()).ToArray();
            Ints(sai, "weak", d.Weak);
            Ints(sai, "formations", d.Formations);
            if (sai.TryGetProperty("formation_changes", out var changes))
                foreach (var p in changes.EnumerateObject())
                {
                    var map = new Dictionary<int, int>();
                    Ints(changes, p.Name, map);
                    d.FormationChanges[int.Parse(p.Name)] = map;
                }
            if (sai.TryGetProperty("party_members", out var pm))
                foreach (var p in pm.EnumerateObject())
                    d.PartyMembers[int.Parse(p.Name)] = p.Value.EnumerateArray()
                        .Select(x => x.ValueKind == JsonValueKind.Array ? x.EnumerateArray().Select(n => n.GetInt32()).ToArray() : null).ToArray();
            Ints(sai, "item_use", d.ItemUse);
            Ints(sai, "throws", d.Throws);
            Ints(sai, "commands", d.Commands);
            Ints(sai, "copies", d.Copies);
            Ints(sai, "cues", d.Cues);
            if (sai.TryGetProperty("party_slots", out var ps))
                foreach (var p in ps.EnumerateObject()) d.PartySlots[int.Parse(p.Name)] = p.Value.EnumerateArray().Select(x => x.GetInt32()).ToArray();
            if (sai.TryGetProperty("plugin", out var pl))
                foreach (var x in pl.EnumerateArray()) d.Plugin.Add(x.GetInt32());
            if (sai.TryGetProperty("ability_ai_types", out var aiTypes) && aiTypes.ValueKind == JsonValueKind.Object)
            {
                d.AbilityAiTypes = new Dictionary<int, int>();
                Ints(sai, "ability_ai_types", d.AbilityAiTypes);
            }
            Lines(sai, "message_keys", d.MessageKeys);
            Lines(sai, "messages", d.Messages);
            // the mod's engine: its rules by name, its own attack -> command table (C2/1DD8) if it changed it
            if (sai.TryGetProperty("rules", out var r) && r.ValueKind == JsonValueKind.String) d.Rules = SnesAiRules.ByName(r.GetString());
            if (sai.TryGetProperty("command_table", out var ct) && ct.ValueKind == JsonValueKind.Array)
            {
                var t = ct.EnumerateArray().Select(x => x.GetInt32()).ToArray();
                if (t.Length % 2 == 0 && t.Length > 0) d.Rules = d.Rules.WithCommandTable(t.Take(t.Length / 2).ToArray(), t.Skip(t.Length / 2).ToArray());
            }
            if (attackTargets != null) d.Rules = d.Rules.WithAttackTargets(attackTargets);
            if (sai.TryGetProperty("event_modes", out var em) && em.ValueKind == JsonValueKind.Object)
                foreach (var p in em.EnumerateObject())
                {
                    var map = new Dictionary<int, int>();
                    Ints(em, p.Name, map);
                    d.EventModes[int.Parse(p.Name)] = map;
                }
            if (sai.TryGetProperty("event_lines", out var el) && el.ValueKind == JsonValueKind.Object)
                foreach (var p in el.EnumerateObject())
                {
                    var map = new Dictionary<int, string[]>();
                    Lines(el, p.Name, map);
                    d.EventLines[int.Parse(p.Name)] = map;
                }
            if (sai.TryGetProperty("confirm_lines", out var confirm))
                foreach (var key in confirm.EnumerateArray()) d.ConfirmLines.Add(key.GetString());
            if (sai.TryGetProperty("attack_exits", out var exits))
                foreach (var p in exits.EnumerateObject())
                {
                    var map = new Dictionary<int, int>();
                    Ints(exits, p.Name, map);
                    d.AttackExits[int.Parse(p.Name)] = map;
                }
            foreach (var (key, set) in new[] { ("pr_ends", d.PrEnds), ("zero_hp_wait", d.ZeroWait), ("start_shows", d.StartShows), ("pr_entrances", d.PrEntrances),
                                               ("formation_deaths", d.FormationDeaths), ("formation_final_only", d.FormationFinalOnly),
                                               ("scripted_defeats", d.BossDeath), ("preloaded_parties", d.PreloadedParties) })
                if (sai.TryGetProperty(key, out var arr) && arr.ValueKind == JsonValueKind.Array)
                    foreach (var x in arr.EnumerateArray()) set.Add(x.GetInt32());
            if (sai.TryGetProperty("zero_hp_player_moves", out var moves))
                foreach (var p in moves.EnumerateObject())
                {
                    var map = new Dictionary<int, int>();
                    Ints(moves, p.Name, map);
                    d.ZeroHpPlayerMoves[int.Parse(p.Name)] = map;
                }
            if (sai.TryGetProperty("event_bits", out var eb) && eb.ValueKind == JsonValueKind.Array)
                foreach (var x in eb.EnumerateArray())
                {
                    var a = x.EnumerateArray().ToArray();
                    if (a.Length == 4) d.EventBits.Add((a[0].GetInt32(), a[1].GetInt32(), a[2].GetString(), a[3].GetInt32()));
                }
            if (d.Rules.BossDeathByScript && sai.TryGetProperty("boss_death", out var bd))
                foreach (var x in bd.EnumerateArray()) d.BossDeath.Add(x.GetInt32());
            return d;
        }
    }
}
