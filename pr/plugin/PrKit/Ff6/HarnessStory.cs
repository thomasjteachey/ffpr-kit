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
    //   skipmoves / veldtwalk               built into every FF6 harness (Harness.cs): a scene's walks that never arrive
    //                                       headless end at once / one step on Veldt ground
    //   cores / endscript                   where a running scene waits / end it (Integrator.ExitAll; not in a battle),
    //                                       and `state` says "waits: ..." once the main script holds one instruction 5 s
    // Test runs only (a test run never saves); nothing calls it in a player's game.
    public static class HarnessStory
    {
        static bool registered;
        static readonly Dictionary<(string cat, int index), int> before = new Dictionary<(string, int), int>();
        static List<int> partyBefore;    // the active party before the fixture's first join/leave (undo puts it back)

        static HarmonyLib.Harmony harmony;

        // h: the Harmony for `answer`, else one of its own (its Select hook goes in when a run first asks for it, never in a player's game)
        public static void Register(HarmonyLib.Harmony h = null)
        {
            if (registered) return;
            registered = true;
            harmony = h;
            Events.SnesEventStory.LeaveScript = e => e.TryCast<Last.Entity.Field.EventSwitchTriggerEntity>()?.LeaveScriptId ?? 0;
            Events.SnesEventStory.LeftFloor = e => e.TryCast<Last.Entity.Field.EventSwitchTriggerEntity>()?.LeaveTriggerFinished();
            Events.SnesEventStory.VeldtStep = () => VeldtWalk(Array.Empty<string>());
            Events.SnesEventStory.HandsOff = () => Last.UI.ColosseumWindowManager.Instance?.IsOpen == true;
            Events.SnesEventStory.PartyMenu = (make, parties) =>
            {
                var menu = PartySettingClient.Instance;
                if (menu == null || !menu.IsOpen) return null;
                if (!make) return "";
                if (parties != null) FieldParty.SetParties(parties, 0);
                menu.Close();
                return string.Join("/", FieldParty.Parties().Select(p => string.Join(",", p)));
            };
            HarnessFights.WhyStill = SnesActionFreeze.Why;
            HarnessPicture.Parties = FieldParty.Parties;
            Harness.Register("answer", Answer, "answer [N[:KEY+KEY] ...]: the next script menus (Select) answered N... at once, as the player " +
                "would pick (0 = the first choice; with KEYs: the choice one of these messages is, wherever the menu has it); no argument: the menus answered so far and the answers left");
            Harness.Register("story", Story, "story [flags CAT:I=V ... | undo | join ID ... | leave ID ...]: a story-state fixture: set story flags " +
                "(the values before remembered; undo puts them back) and party members, then warp into a room (tools/story_layers.py). " +
                "Who left is away until they join: a scene that forms a party with them (OrganizePartySlot) doesn't change that, and the next fight fails");
            Harness.Register("veldtopen", VeldtOpen, "veldtopen: every fight the Veldt can have, as after meeting each party elsewhere (a new game's Veldt has none)");
            Harness.Register("timers", _ => { try { return Timers(); } catch (Exception e) { return e.ToString().Replace("\n", " | "); } }, "timers: the time left of the scene's clock and of the timers behind it, and the cells of the edge where Shadow is waited for");
            Harness.Register("veldtgau", VeldtGau, "veldtgau [ask]: in a Veldt fight, what the game asks before Gau may show up after it (Current.SetGauMode), " +
                "and its answer (mode 2: he will, 7 times of 10); ask: put the question again, 20 times at most");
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
            Harness.Register("fieldcell", FieldCell, "fieldcell <x> <y>: position the private fixture in the current room; the cell counts from the corner of the room's map range (object type 27), not the tilemap's");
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
            // a scene that never ends: `state` says where it waits once the main core has held one instruction 5 s
            Harness.StateParts.Add(() => Stuck());
        }

        static string FieldCell(string[] args)
        {
            if (args.Length != 2 || !int.TryParse(args[0], out int x) || !int.TryParse(args[1], out int y) || x < 0 || y < 0)
                return "error: fieldcell <x> <y>";
            var controller = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
            var player = controller?.player;
            bool held = Last.Interpreter.Integrator.Instance?.IsMainCoreAlive() == true && !Harness.MapLongScript();
            if (player == null || held || Last.Battle.BattlePlugManager.Instance()?.IsBattle() == true)
                return "error: fieldcell requires an idle field player";
            var target = controller.ConvertCellPositionToWorldPosition(new UnityEngine.Vector3(x, y, 0));
            player.transform.position = new UnityEngine.Vector3(target.x, target.y, player.transform.position.z);
            var cell = controller.ConvertWorldPositionToCellPosition(player.transform.position);
            return $"fieldcell: map {MapScripts.MapId} cell ({cell.x:0},{cell.y:0})";
        }

        // --- veldtwalk: a Veldt fight the game's own way ----------------------------------------------------
        // Forcing BeastFieldEncount's state from a harness call (SetCurrentFootAttribute + CreateLotteryMonsterParty,
        // or EncounterMonsterParty) crashes the game, so the party walks on real Veldt ground and the field's own
        // encounter step draws the fight. The Veldt cells: the world map's cells whose foot type the game itself
        // calls beast field (FieldController.GetEncountInfo(cell).FootInfo.TypeId, BeastFieldEncount.IsBeastField),
        // with Veldt on both sides so stepping left and right stays on it.
        static (int map, int x, int y) veldtCell = (-1, 0, 0);
        static bool veldtRight;
        static int veldtSteps;

        internal static string VeldtWalk(string[] args)
        {
            var controller = UnityEngine.Object.FindObjectOfType<global::FieldMap>()?.fieldController;
            var player = controller?.player;
            var beast = Last.Map.Encount.BeastFieldEncount.Instance();
            if (player == null || beast == null || MapScripts.Busy || Last.Battle.BattlePlugManager.Instance()?.IsBattle() == true)
                return "error: veldtwalk requires an idle field player on the world map";
            int map = MapScripts.MapId;
            int Foot(int x, int y)
            {
                try
                {
                    var info = controller.GetEncountInfo(new UnityEngine.Vector3(x, y, 0));
                    var foot = info?.FootInfo;
                    return foot != null && foot.HasValue ? foot.Value.TypeId : -1;
                }
                catch { return -1; }
            }
            bool Veldt(int x, int y) { int f = Foot(x, y); return f >= 0 && beast.IsBeastField(f); }
            if (veldtCell.map != map)
            {
                const int w = 256, h = 256;   // the world maps (GetMapHorizontalCellLength gives a screen's worth)
                int found = 0;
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
                            int at = Foot(x, y);
                            seen[at] = seen.TryGetValue(at, out int n) ? n + 1 : 1;
                        }
                    return $"error: veldtwalk: no Veldt ground on map {map} ({w}x{h} cells; foot types seen: " +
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
            return $"veldtwalk: map {map} {placed}at ({cx},{cy}) foot type {Foot(cx, cy)}, " +
                   $"step {veldtSteps} {(veldtRight ? "right" : "left")} ({press})";
        }

        // A naming screen the tests skip (headless runs can't type). The game's own does this before it opens, for someone
        // it doesn't know yet (Current.OpenChangeSingleName): known from now on, not to be had for a party, without gear.
        // Without it a scene that later calls them stops with an error, and Gau never shows up on the Veldt. CALL is the
        // script's system call, NAMING and the name.
        public const string Naming = "名前入力：";
        static readonly string[] People = { "ティナ", "ロック", "カイエン", "シャドウ", "エドガー", "マッシュ", "セリス", "ストラゴス", "リルム",
                                            "セッツァー", "モグ", "ガウ", "ゴゴ", "ウーマロ" };   // by status id, 1 Terra .. 14 Umaro

        public static string SkipNaming(string call)
        {
            int status = call != null && call.StartsWith(Naming) ? Array.IndexOf(People, call.Substring(Naming.Length)) + 1 : 0;
            if (status < 1) return "nobody known by that name";
            foreach (var c in UserDataManager.Instance().GetOwnedCharactersClone(true))
                if (c != null && c.characterStatusId == status) return $"{status} is known already";
            Last.Interpreter.Instructions.External.Corps.UnlockCharacter(status);
            Last.Interpreter.Instructions.External.Corps.SetEnableCorps(Last.Interpreter.Instructions.SystemCall.Current.GetCharacterIdFromStatusId(status), false);
            Last.Interpreter.Instructions.External.Character.RemoveEquippedItem(status);
            return $"{status} is known now";
        }

        // A new game has met nobody, so its Veldt draws nothing ("no party here"): every fight of its list, as after
        // meeting each party elsewhere.
        static string VeldtOpen(string[] args)
        {
            var beast = Last.Map.Encount.BeastFieldEncount.Instance();
            int known = beast?.targetGroupPartyIdTable?.Count ?? 0;
            if (known == 0 || beast.openFlags == null) return "error: veldtopen: the Veldt has no list yet (load a map first)";
            VeldtEncounters.OpenAllParties(beast);
            return $"veldtopen: {beast.openFlags.Count(f => f)} of the Veldt's fights open, from {known} parties";
        }

        // Everything SetGauMode looks at, as it stands in the fight: he must be known and not to be had for a party, a place in
        // the party free, the ground the Veldt's and the party on foot (transportation 1), and no back or side attack.
        static unsafe string Timers()
        {
            var all = Last.Management.TimerInstanceManager.Instance;
            var said = new List<string> { all?.GrobalTimer?.Timer is { } t ? $"clock {t.RemainingSeconds:0.0} of {t.RequiredSeconcds:0.0} s" : "no clock" };
            if (all?.updatedGimmickTimerList is { } list)
                foreach (var key in list.Keys) said.Add($"{key} " + (list[key]?.Timer is { } one ? $"{one.RemainingSeconds:0.0} of {one.RequiredSeconcds:0.0} s" : "without a time"));
            // (an int[,], which the interop's own property can't read)
            var line = Il2CppInterop.Runtime.IL2CPP.GetIl2CppField(Il2CppInterop.Runtime.Il2CppClassPointerStore.GetNativeClassPointer(typeof(Last.Interpreter.Instructions.SystemCall.Current)), "kShadowOkLine");
            IntPtr cells = IntPtr.Zero;
            if (line != IntPtr.Zero) Il2CppInterop.Runtime.IL2CPP.il2cpp_field_static_get_value(line, &cells);
            if (cells != IntPtr.Zero)
            {
                byte* at = (byte*)cells;
                long n = *(long*)(at + 0x18);
                said.Add("edge " + string.Join(" ", Enumerable.Range(0, (int)n / 2).Select(i => $"{((int*)(at + 0x20))[2 * i]},{((int*)(at + 0x20))[2 * i + 1]}")));
            }
            said.Add($"party {Events.SnesEventRunner.PlayerCell()}, flag 2:40 {Last.Interpreter.DataStorage.instance?.Get((Last.Interpreter.DataStorage.Category)1, 40)}");
            return string.Join("; ", said);
        }

        static string VeldtGau(string[] args)
        {
            var beast = Last.Map.Encount.BeastFieldEncount.Instance();
            var fight = Last.Battle.BattlePlugManager.Instance();
            var udm = UserDataManager.Instance();
            if (beast == null || udm == null || fight == null || !fight.IsBattle()) return "error: veldtgau: not in a fight";
            string gau = "not known";
            foreach (var c in udm.GetOwnedCharactersClone(true))
                if (c != null && c.characterStatusId == 12) gau = c.IsEnableCorps ? "to be had for a party" : "known, away";
            var slots = new List<string>();
            foreach (var c in udm.GetCorpsListClone()) if (c != null) slots.Add($"{(int)c.Id}:{c.CharacterId}");
            const Last.Interpreter.DataStorage.Category Local = Last.Interpreter.DataStorage.Category.kScriptLocalVariable;
            int Mode() => Last.Interpreter.DataStorage.Instance?.Get(Local, 2) ?? -1;
            string said = $"veldtgau: mode {Mode()}; Gau {gau}; Veldt {beast.IsBeastField()} (ground {beast.currentFootAttributeType}, " +
                          $"travels by {beast.currentTransportation?.id.ToString() ?? "nothing"}); " +
                          $"places {string.Join(" ", slots)}; opening {fight.BattlePopPlug?.fixedPreeMptiveState}";
            if (args.Length == 0 || args[0] != "ask") return said;
            int asked = 0;
            for (; asked < 20 && Mode() != 2; asked++) Last.Interpreter.Instructions.SystemCall.Current.SetGauMode(null);
            return $"{said}; asked {asked} times more: mode {Mode()}";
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
                FieldParty.Walk(slots[active - 1]);
            }
            // ScenarioVariable 4: the party the story's scripts go back to
            return $"active {string.Join(" and ", FieldParty.LiveSlots(user).Select(slot => (int)slot + 1))}; " +
                string.Join("; ", slots.Select((slot, i) => $"slot {i + 1} [{FieldParty.Describe(user, slot)}]")) +
                $"; the game writes to slot {user.CorpsSlotIndex + 1}, the story's party is {Last.Interpreter.DataStorage.Instance?.Get(Last.Interpreter.DataStorage.Category.kScenarioVariable, 4) + 1}";
        }

        // --- answer: a scene's menus picked from a queue (a mod's bcanswer, for any FF6 mod) ---------------------------
        static Queue<(int Pick, string[] Keys)> answers;      // null: nothing asked yet, the hook isn't in
        static readonly List<string> answered = new List<string>();

        static string Answer(string[] a)
        {
            answers ??= Hooks.Patch(harmony ?? new HarmonyLib.Harmony("prkit.harness.story"),
                                    HarmonyLib.AccessTools.Method(typeof(Last.Interpreter.Instructions.External.Message), "Select"),
                                    typeof(HarnessStory), prefix: nameof(Select_Prefix)) ? new Queue<(int, string[])>() : null;
            if (answers == null) return "error: answer's hook on the scenes' menus isn't in";
            HarnessOpera.Install(harmony ?? new HarmonyLib.Harmony("prkit.harness.story"), () => answers.Count > 0 ? answers.Dequeue().Pick : null);
            if (a.Length == 0) return $"answer: menus answered {(answered.Count == 0 ? "none" : string.Join(" | ", answered))}; left {answers.Count}";
            answers.Clear();
            if (a[0] == "none") return "answer: the menus are the game's own";
            foreach (var x in a)
                if (int.TryParse(x.Split(':')[0], out int n) && n >= 0) answers.Enqueue((n, x.Contains(':') ? x.Split(':')[1].Split('+') : Array.Empty<string>()));
                else return $"error: '{x}' is not a choice number";
            return $"answer: the next {answers.Count} menus answered {string.Join(" ", answers.Select(x => x.Pick))}";
        }

        const int Thinking = 10;
        const string LeaveQuestion = "S0012_999_a_01";
        static int askedAt = -2, askedSince;

        public static bool Select_Prefix(Last.Interpreter.MainCore mc, ref int __result)
        {
            // (the SNES asks nothing here: the remaster's own question before a way out, which its player would just answer. The
            // direction still held from the last step moves that cursor now and then)
            bool wayOut = answers.Count == 0 && Harness.LastMessage == LeaveQuestion && Events.SnesEventStory.Running;
            if (answers.Count == 0 && !wayOut) return true;   // the game's own menu
            // (nobody answers in the frame they are asked, and a scene may count on that: one takes a timer off, asks, and sets it
            // again, and the old one goes a frame later. 1: the same instruction again next frame)
            int frame = UnityEngine.Time.frameCount;
            if (frame != askedAt + 1) askedSince = frame;
            askedAt = frame;
            if (frame - askedSince < Thinking) { __result = 1; return false; }
            askedAt = -2;
            if (wayOut)
            {
                Last.Interpreter.DataStorage.Instance?.SetMessageSelection(0);
                Kit.Info($"[harness] the way out taken (script {MapScripts.Current})");
                __result = 0;
                return false;
            }
            var (pick, keys) = answers.Dequeue();
            var choices = new List<string>();
            try { if (mc?.op?.sValues is { } keyed) for (int i = 0; i < keyed.Length; i++) if (!string.IsNullOrEmpty(keyed[i])) choices.Add(keyed[i]); }
            catch (Exception e) { Kit.Warn("[harness] the menu's choices: " + e.Message); }
            // (a menu without names: the answers of its question, by the question's number, or the plain "Yes / No")
            if (choices.Count == 0 && Harness.LastMessage is { } question && question.LastIndexOf('_') is > 2 and int cut)
            {
                for (int i = 1; i < 10; i++)
                {
                    string own = question.Substring(0, cut - 1) + $"c_{i:00}";
                    if (string.IsNullOrEmpty(Last.Management.MessageManager.Instance?.GetMessage(own, false))) break;
                    choices.Add(own);
                }
                // (that window's first answer is always Yes; some questions' texts list No first, as the SNES does)
                if (choices.Count == 2 && Last.Management.MessageManager.Instance?.GetMessage(choices[0], false) == "No") choices.Reverse();
            }
            // (the remaster lists some choices the other way round)
            if (choices.FindIndex(keys.Contains) is >= 0 and int at) pick = at;
            Events.SnesEventStory.Note($"asked {string.Join("/", choices)} {pick}");
            Last.Interpreter.DataStorage.Instance?.SetMessageSelection(pick);
            answered.Add(string.Join("/", choices) + $" -> {pick}");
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

        static string Cores(bool brief) => InterpreterCores.Describe(brief);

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
            $"; party {string.Join(" ", PartyIds())}; away {string.Join(" ", Away())}";

        // known, and not to be had for a party: a fight can't start while one of them stands in it
        static IEnumerable<int> Away() =>
            (UserDataManager.Instance()?.GetOwnedCharactersClone(true)?.ToArray() ?? Array.Empty<Last.Data.User.OwnedCharacterData>())
                .Where(c => c != null && !c.IsEnableCorps).Select(c => c.characterStatusId);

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
