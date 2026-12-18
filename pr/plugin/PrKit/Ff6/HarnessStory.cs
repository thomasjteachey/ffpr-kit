using System;
using System.Collections.Generic;
using System.Linq;
using Last.Management;

namespace PrKit.Ff6
{
    // Story-state fixtures over the harness (2026-11-28, first for a mod's scenes past the first act): a test
    // puts the game at a point of the story (the flags a room's load script reads to show an NPC layer, the party
    // members it checks) and then warps in, so the NPCs of later story layers are there to talk to. The flags
    // come from tools/story_layers.py (the load script walked symbolically). A plugin opts in with Register().
    //   story                               the flags this fixture changed (old -> now) and the party
    //   story flags CAT:I=V [CAT:I=V ...]   set story flags / variables (ScenarioFlag1-4, TreasureFlag1-4, ...),
    //                                       remembering each one's value before the first change
    //   story undo                          put every flag the fixture changed back, and the party as it was before
    //                                       its first join/leave (a test's next request starts from the game's own state)
    //   story join ID [ID ...]              characters (status ids 1 Terra .. 14 Umaro) join the active party, as the
    //                                       game's own join call does (SystemCall.JoinCharacter); ones already in it stay
    //   story leave ID [ID ...]             characters leave it (SystemCall.SecedeCharacter; the last one stays)
    //   answer N [N ...]                    the next script menus answered N... (0 = the first choice; test runs only)
    //   skipmoves hidden|all|off            a scene's walks that never arrive headless end at once (InterpreterCores)
    //   veldtwalk                           one step on Veldt ground (put there first): `until scene battle .. repeat veldtwalk`
    //   cores / endscript                   where a running scene waits / end it (Integrator.ExitAll; not in a battle),
    //                                       and `state` says "waits: ..." once the main script holds one instruction 5 s
    // Test runs only (a test run never saves); nothing calls it in a player's game.
    public static class HarnessStory
    {
        static bool registered;
        static readonly Dictionary<(string cat, int index), int> before = new Dictionary<(string, int), int>();
        static List<int> partyBefore;    // the active party before the fixture's first join/leave (undo puts it back)

        // h: the plugin's Harmony, for `answer` (its Select hook goes in only in a harness run, never a player's game)
        public static void Register(HarmonyLib.Harmony h = null)
        {
            if (registered) return;
            registered = true;
            if (h != null && Harness.Active)
                Hooks.Patch(h, HarmonyLib.AccessTools.Method(typeof(Last.Interpreter.Instructions.External.Message), "Select"),
                            typeof(HarnessStory), prefix: nameof(Select_Prefix));
            Harness.Register("answer", Answer, "answer [N ...]: the next script menus (Select) answered N... at once, as the player " +
                "would pick (0 = the first choice); no argument: the menus answered so far and the answers left");
            Harness.Register("story", Story, "story [flags CAT:I=V ... | undo | join ID ... | leave ID ...]: a story-state fixture: set story flags " +
                "(the values before remembered; undo puts them back) and party members, then warp into a room (tools/story_layers.py)");
            Harness.Register("storyteach", Teach, "storyteach <character status id> <ability id> [level]: teach an ability to a recruited character in memory (a level under 100: partly learned)");
            Harness.Register("storyskill", ReadSkill, "storyskill <character status id> <ability id>: read learned copies in the save list and command menu");
            Harness.Register("storyprogress", Progress, "storyprogress [seconds steps]: read or stage playtime and steps in memory");
            Harness.Register("storyclock", _ =>
            {
                var user = UserDataManager.Instance();
                return user == null ? "error: no active save" : $"playtime: {Last.Data.PlayTimeStringProvider.GetPlayTime(user.PlayTime)}";
            }, "storyclock: time formatted by the game's own menu clock");
            Harness.Register("storyparties", StoryParties, "storyparties [ACTIVE SLOT1 SLOT2 SLOT3]: stage or inspect the three party slots. " +
                "Use comma-separated status IDs, with b for back row (e.g. 7,3b)");
            Harness.Register("cores", _ => Cores(false), "cores: every interpreter core running a script: its address and instruction");
            Harness.Register("fieldcell", FieldCell, "fieldcell <x> <y>: position the private fixture in the current room");
            Harness.Register("fieldnpc", FieldNpc, "fieldnpc <script> [dx dy]: inspect an NPC or position the private fixture one cell away");
            // a scene that hangs fails its test, but the game goes on: the interpreter's own ExitAll ends every core
            Harness.Register("endscript", _ =>
            {
                var integ = Last.Interpreter.Integrator.Instance;
                if (integ == null || !integ.IsMainCoreAlive()) return "endscript: no script running";
                var bm = Last.Battle.BattlePlugManager.Instance();
                if (bm != null && bm.IsBattle()) return "endscript: in a battle: not ended (its script waits for the battle; killall ends that)";
                string where = Cores(true), name = integ.scriptName;
                integ.ExitAll();
                return $"endscript: ended {name} (it waited at: {where})";
            }, "endscript: end a running script (Integrator.ExitAll), saying where it waited: a test's hung scene fails without losing the game");
            Harness.Register("skipmoves", InterpreterCores.SkipMoves, "skipmoves [hidden|all|off]: a scene's puppet walk (Move/MoveTo) " +
                "ends at once: hidden = only a hidden entity's (it never arrives headless), all = every walk; each skip is logged");
            Harness.Register("veldtwalk", VeldtWalk, "veldtwalk: one step on the Veldt (the world map's Veldt ground, found by the game's " +
                "own cell attribute): the party is put on it if it isn't there, then walks one cell, so a repeat draws a Veldt fight");
            // a scene that never ends: `state` says where it waits once the main core has held one instruction 5 s
            Harness.StateParts.Add(() => Stuck());
        }

        static string FieldCell(string[] args)
        {
            if (args.Length != 2 || !int.TryParse(args[0], out int x) || !int.TryParse(args[1], out int y) || x < 0 || y < 0)
                return "error: fieldcell <x> <y>";
            var controller = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
            var player = controller?.player;
            if (player == null || Last.Interpreter.Integrator.Instance?.IsMainCoreAlive() == true ||
                Last.Battle.BattlePlugManager.Instance()?.IsBattle() == true)
                return "error: fieldcell requires an idle field player";
            var target = controller.ConvertCellPositionToWorldPosition(new UnityEngine.Vector3(x, y, 0));
            player.transform.position = new UnityEngine.Vector3(target.x, target.y, player.transform.position.z);
            var cell = controller.ConvertWorldPositionToCellPosition(player.transform.position);
            return $"fieldcell: map {MapScripts.MapId} cell ({cell.x:0},{cell.y:0})";
        }

        // --- veldtwalk: a Veldt fight the game's own way ----------------------------------------------------
        // Forcing BeastFieldEncount's state from a harness call (SetCurrentFootAttribute + CreateLotteryMonsterParty,
        // or EncounterMonsterParty) crashes the game, so the party walks on real Veldt ground and the field's own
        // encounter step draws the fight. The Veldt cells: the world map's cells whose attribute the game itself
        // calls beast field (FieldController.GetCellAttribute, BeastFieldEncount.IsBeastField), with Veldt on both
        // sides so stepping left and right stays on it.
        static (int map, int x, int y) veldtCell = (-1, 0, 0);
        static bool veldtRight;
        static int veldtSteps;

        static string VeldtWalk(string[] args)
        {
            var controller = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
            var player = controller?.player;
            var beast = Last.Map.Encount.BeastFieldEncount.Instance();
            if (player == null || beast == null || MapScripts.Busy || Last.Battle.BattlePlugManager.Instance()?.IsBattle() == true)
                return "error: veldtwalk requires an idle field player on the world map";
            int map = MapScripts.MapId;
            bool Veldt(int x, int y)
            {
                try { return beast.IsBeastField(controller.GetCellAttribute(new UnityEngine.Vector2(x, y))); }
                catch { return false; }
            }
            if (veldtCell.map != map)
            {
                int w = controller.GetMapHorizontalCellLength(), h = controller.GetMapVerticalCellLength(), found = 0;
                var seen = new Dictionary<int, int>();
                for (int y = 1; y + 1 < h && found == 0; y++)
                    for (int x = 1; x + 1 < w; x++)
                    {
                        if (!Veldt(x, y) || !Veldt(x - 1, y) || !Veldt(x + 1, y) || !Veldt(x + 2, y)) continue;
                        veldtCell = (map, x, y);
                        found = 1;
                        break;
                    }
                if (found == 0)
                {
                    for (int y = 0; y < h; y += 4)
                        for (int x = 0; x < w; x += 4)
                        {
                            int at; try { at = controller.GetCellAttribute(new UnityEngine.Vector2(x, y)); } catch { continue; }
                            seen[at] = seen.TryGetValue(at, out int n) ? n + 1 : 1;
                        }
                    return $"error: veldtwalk: no Veldt ground on map {map} ({w}x{h} cells; attributes seen: " +
                           string.Join(" ", seen.OrderByDescending(k => k.Value).Take(10).Select(k => $"{k.Key}x{k.Value}")) + ")";
                }
            }
            var cell = controller.ConvertWorldPositionToCellPosition(player.transform.position);
            int cx = (int)Math.Round(cell.x), cy = (int)Math.Round(cell.y);
            string placed = "";
            if (!Veldt(cx, cy) || cy != veldtCell.y || cx < veldtCell.x - 1 || cx > veldtCell.x + 2)
            {
                var target = controller.ConvertCellPositionToWorldPosition(new UnityEngine.Vector3(veldtCell.x, veldtCell.y, 0));
                player.transform.position = new UnityEngine.Vector3(target.x, target.y, player.transform.position.z);
                cx = veldtCell.x; cy = veldtCell.y;
                placed = $"put on cell ({cx},{cy}); ";
                veldtRight = true;
            }
            else
            {
                if (cx >= veldtCell.x + 1) veldtRight = false;
                else if (cx <= veldtCell.x) veldtRight = true;
            }
            veldtSteps++;
            var press = Harness.Press(veldtRight ? "right" : "left", 10);
            return $"veldtwalk: map {map} {placed}at ({cx},{cy}) attribute {controller.GetCellAttribute(new UnityEngine.Vector2(cx, cy))}, " +
                   $"step {veldtSteps} {(veldtRight ? "right" : "left")} ({press})";
        }

        static string FieldNpc(string[] args)
        {
            if (args.Length is not (1 or 3) || !int.TryParse(args[0], out int scriptId))
                return "error: fieldnpc <script> [dx dy]";
            int dx = 0, dy = 0;
            if (args.Length == 3 && (!int.TryParse(args[1], out dx) || !int.TryParse(args[2], out dy) ||
                Math.Abs((long)dx) + Math.Abs((long)dy) != 1))
                return "error: fieldnpc offset must be one cardinal cell";

            var controller = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
            var player = controller?.player;
            if (player == null || MapScripts.Busy || Last.Battle.BattlePlugManager.Instance()?.IsBattle() == true)
                return "error: fieldnpc requires an idle field player";

            foreach (var entity in controller.entityList)
            {
                var npc = entity?.TryCast<Last.Entity.Field.FieldNonPlayer>();
                if (npc?.Property?.TryCast<Last.Map.PropertyNpc>()?.ScriptId != scriptId) continue;
                bool shown = npc.gameObject.activeInHierarchy;
                var target = npc.transform.position;
                if (args.Length == 3)
                {
                    if (!shown) return $"error: fieldnpc script {scriptId} is hidden";
                    player.transform.position = target + new UnityEngine.Vector3(dx * 16f, -dy * 16f, 0f);
                }
                var from = player.transform.position;
                return $"fieldnpc: map {MapScripts.MapId} script {scriptId} {(shown ? "shown" : "hidden")}; " +
                    $"NPC ({target.x:0.#},{target.y:0.#}); player ({from.x:0.#},{from.y:0.#})";
            }
            return $"error: fieldnpc found no NPC for script {scriptId}";
        }

        static string Progress(string[] args)
        {
            var user = UserDataManager.Instance();
            if (user == null) return "error: start a game before checking progress";
            if (args.Length == 2 && int.TryParse(args[0], out int seconds) && seconds >= 0 &&
                int.TryParse(args[1], out int steps) && steps >= 0)
            {
                user.PlayTime = seconds;
                user.Steps = steps;
            }
            else if (args.Length != 0)
                return "error: storyprogress [seconds steps]";
            return $"storyprogress: {(int)user.PlayTime} seconds; {user.Steps} steps";
        }

        static string StoryParties(string[] args)
        {
            var user = UserDataManager.Instance();
            if (user == null || user.OwnedCharacterList == null) return "error: start a game before staging parties";
            var slots = FieldParty.Slots;
            if (args.Length > 0)
            {
                if (args.Length != 4 || !int.TryParse(args[0], out int active) || active < 1 || active > slots.Length)
                    return "error: storyparties ACTIVE SLOT1 SLOT2 SLOT3";
                var requested = new List<(int Status, Last.Defaine.User.CorpsId Row)>[slots.Length];
                var seen = new HashSet<int>();
                for (int i = 0; i < slots.Length; i++)
                {
                    var members = args[i + 1].Split(',');
                    if (members.Length > 4) return "error: each slot fits up to four members";
                    requested[i] = new();
                    foreach (var token in members)
                    {
                        if (!int.TryParse(token.TrimEnd('b'), out int status) || status < 1 || status > 14 || !seen.Add(status))
                            return $"error: invalid or repeated character {token}";
                        requested[i].Add((status, token.EndsWith('b') ? Last.Defaine.User.CorpsId.Back : Last.Defaine.User.CorpsId.Front));
                    }
                }

                var owned = user.OwnedCharacterList.ToArray().Where(c => c != null).ToList();
                foreach (int status in seen.Where(status => !owned.Any(c => c.characterStatusId == status)))
                    Last.Interpreter.Instructions.SystemCall.Current.JoinCharacter(status, -1, Last.Defaine.User.CorpsId.Front, false, false, false);
                owned = user.OwnedCharacterList.ToArray().Where(c => c != null).ToList();
                if (seen.Any(status => !owned.Any(c => c.characterStatusId == status)))
                    return "error: the game did not add all fixture characters";
                foreach (var slot in slots) FieldParty.SetMembers(slot, Array.Empty<FieldParty.Member>());
                for (int i = 0; i < slots.Length; i++)
                {
                    var party = requested[i].Select(m => new FieldParty.Member(owned.First(c => c.characterStatusId == m.Status).Id, m.Row)).ToArray();
                    FieldParty.SetMembers(slots[i], party);
                }
                CorpsClient.Instance().SwitchSlot(slots[active - 1]);
            }
            return $"active {(int)FieldParty.ActiveSlot(user) + 1}; " +
                string.Join("; ", slots.Select((slot, i) => $"slot {i + 1} [{FieldParty.Describe(user, slot)}]"));
        }

        // --- answer: a scene's menus picked from a queue (a mod's bcanswer, for any FF6 mod) ---------------------------
        static readonly Queue<int> answers = new Queue<int>();
        static readonly List<string> answered = new List<string>();

        static string Answer(string[] a)
        {
            if (a.Length == 0) return $"answer: menus answered {(answered.Count == 0 ? "none" : string.Join(" | ", answered))}; left {answers.Count}";
            answers.Clear();
            foreach (var x in a)
                if (int.TryParse(x, out int n) && n >= 0) answers.Enqueue(n);
                else return $"error: '{x}' is not a choice number";
            return $"answer: the next {answers.Count} menus answered {string.Join(" ", answers)}";
        }

        public static bool Select_Prefix(Last.Interpreter.MainCore mc, ref int __result)
        {
            if (answers.Count == 0) return true;   // the game's own menu
            int pick = answers.Dequeue();
            Last.Interpreter.DataStorage.Instance?.SetMessageSelection(pick);
            try { answered.Add(string.Join("/", (mc?.op?.sValues ?? new string[0]).Where(v => !string.IsNullOrEmpty(v))) + $" -> {pick}"); }
            catch (Exception) { }
            Kit.Info($"[harness] menu answered {pick} (script {MapScripts.Current})");
            __result = 0;
            return false;
        }

        // --- where a running scene waits (2026-11-28: a story test's scenes that never ended) ------------------

        static int stuckAddr = -1;
        static float stuckSince;

        static string Stuck()
        {
            try
            {
                var integ = Last.Interpreter.Integrator.Instance;
                if (integ == null || !integ.IsMainCoreAlive()) { stuckAddr = -1; return null; }
                var main = integ.cores?[0];
                int addr = main?.programCounter?.currentAddress ?? -1;
                float now = UnityEngine.Time.realtimeSinceStartup;
                if (addr != stuckAddr) { stuckAddr = addr; stuckSince = now; return null; }
                return now - stuckSince < 5f ? null : "waits: " + Cores(true);
            }
            catch (Exception) { return null; }
        }

        static string Cores(bool brief)
        {
            var parts = new List<string>();
            try
            {
                var integ = Last.Interpreter.Integrator.Instance;
                if (integ?.cores == null) return "no interpreter";
                foreach (var c in integ.cores)
                {
                    var ins = c?.currentInstruction;
                    if (c == null || ins == null || (brief && c.type != 1 && c.type != 2)) continue;   // main, puppets
                    var sv = string.Join(",", ins.operands?.sValues ?? new string[0]).Trim(',');
                    var iv = ins.operands?.iValues == null ? "" : string.Join(",", ins.operands.iValues.Take(4));
                    parts.Add($"core {c.coreID}{(c.type == 1 ? " main" : c.type == 2 ? " puppet" : $" type {c.type}")} at " +
                              $"{c.programCounter?.currentAddress}: {ins.mnemonic} [{iv}]{(sv.Length > 0 ? " " + sv : "")}");
                }
            }
            catch (Exception e) { parts.Add("cores: " + e.Message); }
            return parts.Count == 0 ? "no core runs" : string.Join(" | ", parts);
        }

        static string Teach(string[] args)
        {
            int level = 100;
            if (args.Length < 2 || args.Length > 3 || !int.TryParse(args[0], out int status) || !int.TryParse(args[1], out int ability)
                || (args.Length == 3 && (!int.TryParse(args[2], out level) || level < 1 || level > 100)))
                return "error: storyteach <character status id> <ability id> [skill level 1-100]";
            var member = StartSkills.Owned().FirstOrDefault(c => c.characterStatusId == status);
            if (!StartSkills.Teach(member, ability)) return $"error: could not teach {ability} to owned character {status}";
            // a level under 100 stages a partly learned spell (the menus' learning %)
            if (level < 100) foreach (var a in StartSkills.Entries(member, ability)) a.SkillLevel = level;
            return $"storyteach: {status} learned {ability} at {level}; menu entries {StartSkills.Entries(member, false, true).Count(a => a.Ability.Id == ability)}";
        }

        static string ReadSkill(string[] args)
        {
            if (args.Length != 2 || !int.TryParse(args[0], out int status) || !int.TryParse(args[1], out int ability))
                return "error: storyskill <character status id> <ability id>";
            var member = StartSkills.Owned().FirstOrDefault(c => c.characterStatusId == status);
            if (member == null) return $"error: no owned character {status}";
            int saved = StartSkills.Entries(member, true, false).Count(a => a.Ability.Id == ability && a.SkillLevel >= 100);
            int menu = StartSkills.Entries(member, false, true).Count(a => a.Ability.Id == ability && a.SkillLevel >= 100);
            return $"storyskill: {status} ability {ability}; saved {saved}; menu {menu}";
        }

        static string Story(string[] a)
        {
            var ds = Last.Interpreter.DataStorage.Instance;
            if (ds == null) return "error: no DataStorage (not in a game yet)";
            if (a.Length == 0) return Summary(ds);
            switch (a[0])
            {
                case "flags":
                {
                    var done = new List<string>();
                    foreach (var arg in a.Skip(1))
                    {
                        int colon = arg.IndexOf(':'), eq = arg.IndexOf('=');
                        if (colon < 1 || eq < colon + 2 || !int.TryParse(arg.Substring(colon + 1, eq - colon - 1), out int i) ||
                            !int.TryParse(arg.Substring(eq + 1), out int v))
                            return $"error: '{arg}' is not CAT:INDEX=VALUE";
                        string cat = arg.Substring(0, colon);
                        int old;
                        try { old = ds.Get(cat, i); }
                        catch (Exception e) { return $"error: {cat} {i}: {e.Message}"; }
                        if (!before.ContainsKey((cat, i))) before[(cat, i)] = old;
                        ds.Set(cat, i, v);
                        done.Add($"{cat}:{i} {old}->{ds.Get(cat, i)}");
                    }
                    return "story flags: " + (done.Count == 0 ? "none given" : string.Join(" ", done));
                }
                case "undo":
                {
                    int n = 0;
                    foreach (var kv in before) { ds.Set(kv.Key.cat, kv.Key.index, kv.Value); n++; }
                    before.Clear();
                    string party = "";
                    if (partyBefore != null)
                    {
                        // the party as it was before the fixture's first join/leave: joiners leave, leavers come back
                        var now = PartyIds();
                        foreach (var id in now.Where(x => !partyBefore.Contains(x) && x >= 1 && x <= 14).ToList())
                            if (PartyIds().Count > 1) Last.Interpreter.Instructions.SystemCall.Current.SecedeCharacter(id, false);
                        foreach (var id in partyBefore.Where(x => !now.Contains(x) && x >= 1 && x <= 14))
                            Last.Interpreter.Instructions.SystemCall.Current.JoinCharacter(id, -1, (Last.Defaine.User.CorpsId)1, true, false, false);
                        party = $"; party back to {string.Join(" ", PartyIds())}";
                        partyBefore = null;
                    }
                    return $"story undo: {n} flags back to their values before{party}";
                }
                case "join":
                {
                    var joined = new List<string>();
                    var have = PartyIds();
                    if (partyBefore == null) partyBefore = new List<int>(have);
                    foreach (var arg in a.Skip(1))
                    {
                        if (!int.TryParse(arg, out int id) || id < 1 || id > 14) return $"error: '{arg}' is not a character status id 1-14";
                        if (have.Contains(id)) { joined.Add($"{id} (already in the party)"); continue; }
                        Last.Interpreter.Instructions.SystemCall.Current.JoinCharacter(id, -1, (Last.Defaine.User.CorpsId)1, true, false, false);
                        joined.Add(id.ToString());
                    }
                    return $"story join: {string.Join(" ", joined)}; party now {string.Join(" ", PartyIds())}";
                }
                case "leave":
                {
                    // a room that shows whoever is away (Map_20171_2: one NPC layer per character not with you)
                    var left = new List<string>();
                    var have = PartyIds();
                    if (partyBefore == null) partyBefore = new List<int>(have);
                    foreach (var arg in a.Skip(1))
                    {
                        if (!int.TryParse(arg, out int id) || id < 1 || id > 14) return $"error: '{arg}' is not a character status id 1-14";
                        if (!have.Contains(id)) { left.Add($"{id} (not in the party)"); continue; }
                        if (have.Count <= 1) { left.Add($"{id} (the last one: stays)"); continue; }
                        Last.Interpreter.Instructions.SystemCall.Current.SecedeCharacter(id, false);
                        have.Remove(id);
                        left.Add(id.ToString());
                    }
                    return $"story leave: {string.Join(" ", left)}; party now {string.Join(" ", PartyIds())}";
                }
                default:
                    return "error: story [flags CAT:I=V ... | undo | join ID ... | leave ID ...]";
            }
        }

        // A replay can read any scene's state, including flags its fixture never set.
        internal static string ReadEventState(string[] args)
        {
            var ds = Last.Interpreter.DataStorage.Instance;
            var udm = UserDataManager.Instance();
            if (ds == null || udm == null) return "error: no story state (load or start a game first)";
            var values = new List<string> { $"party {string.Join(" ", PartyIds())}", $"gil {udm.OwendGil}" };
            foreach (string arg in args)
            {
                int colon = arg.IndexOf(':');
                if (colon < 1 || !int.TryParse(arg.Substring(colon + 1), out int id) || id < 0)
                    return $"error: '{arg}' is not CATEGORY:INDEX, item:CONTENT_ID, key:CONTENT_ID or esper:CONTENT_ID";
                string category = arg.Substring(0, colon);
                int value = category switch
                {
                    "item" => udm.SearchOwnedItem(id)?.Count ?? 0,
                    "key" => KeyItemCount(udm, id),
                    "esper" => udm.OwnedMagicStoneList?.Contains(id) == true ? 1 : 0,
                    _ => ds.Get(category, id),
                };
                values.Add($"{arg} {value}");
            }
            return string.Join("; ", values);
        }

        static int KeyItemCount(UserDataManager user, int content)
        {
            foreach (var item in user.GetImportantOwnedItemsClone())
                if (item?.ContentId == content) return item.Count;
            return 0;
        }

        static string Summary(Last.Interpreter.DataStorage ds) =>
            $"story: {before.Count} flags changed" +
            (before.Count == 0 ? "" : ": " + string.Join(" ", before.Select(kv => $"{kv.Key.cat}:{kv.Key.index} {kv.Value}->{ds.Get(kv.Key.cat, kv.Key.index)}"))) +
            $"; party {string.Join(" ", PartyIds())}";

        // the active party's character status ids (corps 1), as a mod's DreamTest reads them
        static List<int> PartyIds()
        {
            var ids = new List<int>();
            var udm = UserDataManager.Instance();
            var owned = udm?.GetOwnedCharactersClone(true);
            if (udm == null || owned == null) return ids;
            foreach (var c in udm.GetCorpsListClone())
            {
                if (c == null || (int)c.Id != 1) continue;
                foreach (var o in owned) if (o != null && o.Id == c.CharacterId) { ids.Add(o.characterStatusId); break; }
            }
            return ids;
        }
    }
}
