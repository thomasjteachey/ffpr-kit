using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace PrKit.Events
{
    // The event VM on the frame loop, and its harness commands (`snesev ...`): load a dialect and a package, then
    // run an SNES event address on the current PR map and read back its trace (lines, choices, bits, items, gil,
    // battles, warps, party). tools/event_vm_compare.py compares that trace with the real SNES running the same
    // event. For players, SnesEventHost loads an installed port's package and turns the trigger router on; the story
    // state goes with each save (Persist).
    public static partial class SnesEventRunner
    {
        public static SnesEventDialect Dialect;
        public static SnesEventPackage Package;
        public static SnesEventState State;
        public static SnesEventVm Vm;
        public static readonly SnesEventPrHost Host = new SnesEventPrHost();
        static bool finishing;

        public static bool Busy => Vm != null && (Vm.Running || finishing);
        public static event Action<int> EventBegan;   // an event of the package begins, by its number (SnesEventVm.Began)

        static int updated = -1;

        // each frame (a mod's plugin calls it from its own Update; test runs' harness does too: once a frame either way)
        public static void Update()
        {
            if (UnityEngine.Time.frameCount == updated) return;
            updated = UnityEngine.Time.frameCount;
            SnesEventRouter.Update();
            ItemEvents.Update();
#if PRKIT_PORTS
            SnesEventWalker.Update();
            SnesEventStory.Update();
#endif
            FieldTimers.Update();
            UpdateForGame();
            if (asked != null && !Busy && !MapScripts.Busy)
            {
                string entry = asked;
                asked = null;
                if (TimerEvent(entry) is { } no) Kit.Warn($"[snesev] {RunCommand} {entry}: {no}");
            }
            if (Vm == null) return;
            // the game went to its title under an event (a lost battle, a reset): nothing of it may play there
            if (Busy && FieldMaps.Controller == null && UnityEngine.Time.frameCount % 15 == 0 && FieldMaps.AtTitle) { Leave(); return; }
            try
            {
                Host.Pump();
                SnesActors.Update();
                if (Busy) Host.CheckPicture(Vm);
                if (Vm.Running) Vm.Tick();
                else if (finishing && Host.Idle)
                {
                    if (Host.PositionMarks && !Host.Returning) Vm.Trace.Add("pos", "end " + Positions());
                    if (!Host.Returned(Vm)) return;
                    finishing = false;
                    if (!SnesEventRouter.RoomChangeDue) Host.EndEventState();   // (else once that script is over)
                    SnesActors.Ended();
                    SnesEventPrHost.AfterEvent?.Invoke();
                    Kit.Info($"[snesev] done: {Vm.Steps} instructions, {Host.Scripts} PR scripts" + (Vm.Error != null ? $", error {Vm.Error}" : ""));
                    SnesEventRouter.EventDone(Host.Landing, Vm.Event, Vm.Error == null && !Host.HandedOver);
                }
            }
            catch (Exception e)
            {
                Kit.Warn($"[snesev] {e}");
                Vm.Stop("exception");
                finishing = false;
                Host.EndEventState();
                SnesActors.Ended();
                try { SnesEventPrHost.AfterEvent?.Invoke(); }
                catch (Exception e2) { Kit.Warn($"[snesev] {e2.Message}"); }
            }
        }

        // a test's own numbers for the events' random draws, in order; then the game's
        internal static readonly Queue<int> Draws = new Queue<int>();
        sealed class Drawn : Random
        {
            readonly Random game;
            public Drawn(Random game) { this.game = game; }
            public override int Next(int max) => Draws.Count > 0 ? Math.Min(Draws.Dequeue(), max - 1) : game.Next(max);
        }

        static string Resolve(string path) => Path.IsPathRooted(path) ? path : Path.Combine(Game.BepInExDir, path);

        public static string Load(string dialectPath, string packagePath)
        {
            SnesEventDialect dialect;
            using (var doc = JsonDocument.Parse(File.ReadAllBytes(Resolve(dialectPath)))) dialect = SnesEventDialect.Parse(doc.RootElement);
            Install(dialect, SnesEventPackage.Load(Resolve(packagePath)));
            return $"loaded {Dialect.Game} dialect, package {Package.Name}: {Package.Code.Length} code bytes, {Package.Dialog.Count} lines, " +
                   $"{Package.Packs.Count} packs, {Package.Maps.Count} maps";
        }

        // a dialect and package read (Load, or SnesEventHost off the main thread): the VM's state fresh, or a save's
        // that was read before the package was in
        public static void Install(SnesEventDialect dialect, SnesEventPackage package)
        {
            Dialect = dialect;
            Package = package;
            State = Fresh();
            if (!string.IsNullOrEmpty(pendingSave))
            {
                if (!State.Deserialize(pendingSave)) { Kit.Warn("[snesev] a save's event state didn't read: fresh"); State = Fresh(); }
                else Initial(State, "a save's");
            }
            pendingSave = null;
            Vm = null;
            EnableScriptCommands(Own);
        }

        static string pendingSave;   // a save's event state read before any package was in

        // a new game's state: the package's initial bits set (the game's own initial switch table)
        static SnesEventState Fresh()
        {
            FieldTimers.Clear();     // (nor does a timer of the game played before go on)
            FieldTint.Clear();       // (nor its color)
            var s = new SnesEventState(Dialect.BitCount, Dialect.WordCount);
            Initial(s, null);
            return s;
        }

        // sets the package's initial bits in a fresh state; in a save's (who: "a save's") only when none of them is
        // set: a game saved by a port that didn't carry them yet (every real game has some set)
        static void Initial(SnesEventState s, string who)
        {
            var init = Package?.InitBits;
            if (init == null || Package.InitFirst < 0) return;
            int n = init.Length * 8, set = 0;
            if (who != null)
                for (int i = 0; i < n; i++)
                    if (s.Bit(Package.InitFirst + i)) return;
            for (int i = 0; i < n; i++)
                if ((init[i / 8] & (1 << (i % 8))) != 0 && s.SetBit(Package.InitFirst + i, true)) set++;
            if (who != null) Kit.Info($"[snesev] {who} event state had none of the initial bits {Package.InitFirst:X3}+{n}: {set} set");
        }

        // an event address: "CC9B71", "CC/9B71" (SNES bank/offset) or the VM's own offset from the dialect's bank
        public static int Address(string s)
        {
            // an event by its number in the SNES's table ("event:1238"): its place in the code moves with every port
            if (s.StartsWith("event:"))
                return Package.Events.TryGetValue(int.Parse(s.Substring(6)), out int start) ? start : throw new FormatException("no " + s);
            if (s.Contains('/'))
            {
                var p = s.Split('/');
                return ((Convert.ToInt32(p[0], 16) - Dialect.AddressBank) & 0xFF) << 16 | Convert.ToInt32(p[1], 16);
            }
            int v = Convert.ToInt32(s, 16);
            return s.Length == 6 ? ((v >> 16) - Dialect.AddressBank & 0xFF) << 16 | v & 0xFFFF : v;
        }

        // A mod's start-up: its dialect and package, the router on (its owned rooms run on the VM), and the story state
        // kept with each save (a save sidecar). Paths from BepInEx/.
        public static string Enable(HarmonyLib.Harmony h, string dialectPath, string packagePath, bool route = true)
        {
            var r = Load(dialectPath, packagePath);
            Persist(h);
            if (route) SnesEventRouter.Enable(h);
            return r;
        }

        static bool persisted, commands;

        // the kit's own script commands (SysCall "KIT:...") that the package's PR ops use (the porter's translation of
        // tiles, shops, unequips, timers, parties, level averages), answered while a package is loaded. A timer's expiry event runs on the VM:
        // the package writes its script as "snesev:<event address>".
        static partial void EnableForGame(HarmonyLib.Harmony h, Func<bool> loaded);   // a game's own (its folder's PortHosts.cs)
        static partial void UpdateForGame();                                         // and its own each frame

        static void EnableScriptCommands(HarmonyLib.Harmony h)
        {
            if (commands) return;
            commands = true;
            Func<bool> loaded = () => Package != null;
            FieldTimers.Enable(h, loaded);
            FieldTimers.Starters["snesev"] = TimerEvent;
            WorldReturn.Start(h);
            ItemEvents.Enable(h, loaded);      // items whose field use runs an event (package "item_events")
            SnesRoomSong.InstallWorldSongs(h);
            NativeStoryFlags.Enable(h);        // the remaster's scenario flags for scenes the VM plays (package "native_flags")
            FieldTint.Enable(h, loaded);       // an event's color over the room and not the people
            TaughtSpells.Enable(h, loaded);    // a spell an event writes into a character's list, whoever is there
            PartyState.EnableRename(h, loaded);        // a name an event gives a character
            FieldInput.Hold(h, () => Busy || NamingWindow.IsOpen);     // the field takes no input under an event, as the SNES
            SnesActors.Enable(h, loaded);      // the people of a scene, in the SNES game's own time
#if PRKIT_PORTS
            PartyFigure.Enable(h, loaded);     // who walks for the party while a scene plays
#endif
            MissingActors.Enable(h, loaded);   // a translated scene's extra the room hasn't loaded is left out
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
            FieldShops.Enable(h, loaded);
#endif
            EnableForGame(h, loaded);
            // test runs (snesev positions on): where everyone stands once a waited object queue is done, for the SNES
            // comparison (tools/event_vm_compare.py); the argument is the SNES address the event goes on at
            SysCalls.Register(h, PositionMark, (args, mc) =>
            {
                Vm?.Trace.Add("pos", (args.Length > 0 ? args[0] : "-") + " " + Positions());
                return 0;
            }, loaded);
            // a PR script's way to an event of the SNES's (its address): it begins once the script is over
            SysCalls.Register(h, RunCommand, (args, mc) =>
            {
                if (args.Length > 0 && (mc == null || mc.IsFirstClock())) asked = args[0];
                return 0;
            }, loaded);
            // a PR script's way to the VM's story bits ("<hex bit>=<1|0>" ...): a reward the PR gives (a chest's item)
            // whose SNES routine also sets flags the mod's own conditions read
            SysCalls.Register(h, BitsCommand, (args, mc) =>
            {
                if (State == null || mc != null && !mc.IsFirstClock()) return 0;
                foreach (var a in args)
                {
                    var kv = a.Split('=');
                    if (kv.Length != 2 || !int.TryParse(kv[0], System.Globalization.NumberStyles.HexNumber, null, out int bit)) continue;
                    if (State.SetBit(bit, kv[1] != "0")) Vm?.Trace.Add("bit", (kv[1] != "0" ? "+" : "-") + bit.ToString("X3"));
                }
                return 0;
            }, loaded);
        }

        public const string PositionMark = "KIT:snesev_pos";
        public const string RunCommand = "KIT:snesev_run";
        static string asked;        // the event a script asked for (RunCommand)
        // an event by its number, once nothing else runs
        public static void Ask(int ev) => asked = "event:" + ev;
        public const string BitsCommand = "KIT:snesev_bits";

        // the player's tilemap cell (SetPos's cells, as Positions gives them), or null off the field
        public static (int X, int Y)? PlayerCell()
        {
            var fc = FieldMaps.Controller;
            if (fc?.player == null) return null;
            return CellOf(fc, fc.player.transform.position);
        }

        // the tilemap cell of a place on the field
        internal static (int X, int Y) CellOf(Last.Map.FieldController fc, UnityEngine.Vector3 at)
        {
            var (ox, oy) = Origin(fc);
            var c = fc.ConvertWorldPositionToCellPosition(at);
            return (UnityEngine.Mathf.FloorToInt(c.x + 0.5f) + ox, UnityEngine.Mathf.FloorToInt(c.y + 0.5f) + oy);
        }

        // the party put on a tilemap cell of the field it is on
        internal static void Place(Last.Map.FieldController fc, int x, int y)
        {
            var o = Origin(fc);
            var w = fc.ConvertCellPositionToWorldPosition(new UnityEngine.Vector3(x - o.X, y - o.Y, 0));
            fc.player.transform.position = new UnityEngine.Vector3(w.x, w.y, fc.player.transform.position.z);
        }

        // the floor something of the field is on: a room can have one over another, each with its own walls
        internal static LayerSetting.Layers Floor(Last.Entity.Field.FieldEntity of) =>
            Last.Map.SaveMapManager.ParseEntityLayer(of.transform.position);

        // the party taken to a floor: the height and the layer the game's own stairs give it, its figure's parts with it
        // (FieldController.OnLayerChanged leaves the player as it is, and the player's OnChangeLayer its layer). -> false: it
        // is on it
        internal static bool ToFloor(Last.Map.FieldController fc, LayerSetting.Layers floor)
        {
            if (Floor(fc.player) == floor) return false;
            var at = fc.player.transform.position;
            fc.player.transform.position = new UnityEngine.Vector3(at.x, at.y, MapUtility.GetOnLayerZOrderByLayer(floor));
            OnLayer(fc, floor);
            return true;
        }

        static void OnLayer(Last.Map.FieldController fc, LayerSetting.Layers floor)
        {
            int was = fc.player.gameObject.layer;
            foreach (var part in fc.player.GetComponentsInChildren<UnityEngine.Transform>(true))
                if (part.gameObject.layer == was) part.gameObject.layer = (int)floor;
        }

        // A door behind a floor the party was taken to gives the party its height in the next room, not its layer: it would
        // walk through every wall there, and set nothing off. -> what was put right, or null
        internal static string SettleFloor(Last.Map.FieldController fc)
        {
            var floor = Floor(fc.player);
            int was = fc.player.gameObject.layer;
            if (was == (int)floor) return null;
            OnLayer(fc, floor);
            return $"layer {was} to {floor}";
        }

        // "floor": the party's, with the z and layer the game keeps it in, and those of the objects within two cells
        static string Floors(string to)
        {
            var fc = FieldMaps.Controller;
            if (fc?.player == null) return "error: not on the field";
            if (to != null) ToFloor(fc, Enum.TryParse<LayerSetting.Layers>(to + "Layer", true, out var l) ? l : LayerSetting.Layers.GroundLayer);
            string One(Last.Entity.Field.FieldEntity e) => $"{Floor(e)} z {e.transform.position.z:0.##} layer {e.gameObject.layer}";
            var sb = new System.Text.StringBuilder("floor " + One(fc.player));
            var at = CellOf(fc, fc.player.transform.position);
            foreach (var e in fc.entityList)
            {
                if (e?.Property == null || e.Property.EntityId <= 0) continue;
                var c = CellOf(fc, e.transform.position);
                if (Math.Abs(c.X - at.X) <= 2 && Math.Abs(c.Y - at.Y) <= 2) sb.Append($"; e{e.Property.EntityId}@{c.X},{c.Y} {One(e)}");
            }
            return sb.ToString();
        }

        // where the field's actors stand, as the map's tilemap cells (the map files' and SetPos's): "p@x,y" the player,
        // "e<entity id>@x,y" each entity. The game's cells count from the map range's corner.
        public static string Positions()
        {
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null) return "none";
            var (ox, oy) = Origin(fc);   // FF IV's map data has no range: its cells count from 0, 0
            string Cell(UnityEngine.Vector3 w)
            {
                var (x, y) = CellOf(fc, w);
                return $"{x},{y}";
            }
            var sb = new System.Text.StringBuilder($"o@{ox},{oy} ");   // the origin added (the map range's corner)
            if (fc.player != null) sb.Append("p@").Append(Cell(fc.player.transform.position));
            // the party leader's puppet: a script moves it, not the player, and the game copies it back to the player
            // only when the script ends (Integrator.InitializePlayerPuppetEntities); "l" while it is shown
            try
            {
                var lead = Last.Interpreter.Integrator.Instance?.entityAccessor?.GetFieldEntity(-1001);
                if (lead != null && lead.gameObject.activeInHierarchy && lead.Pointer != fc.player?.Pointer)
                    sb.Append(" l@").Append(Cell(lead.transform.position));
            }
            catch (Exception) { }
            foreach (var e in fc.entityList)
            {
                var p = e?.Property;
                if (p == null || p.EntityId <= 0) continue;
                sb.Append($" e{p.EntityId}@").Append(Cell(e.transform.position));
            }
            // the characters' own puppets (the scripts' -1, -2, ...) while shown
            try
            {
                var acc = Last.Interpreter.Integrator.Instance?.entityAccessor;
                for (int c = 1; acc != null && c <= 16; c++)
                {
                    var ch = acc.GetFieldEntity(-c);
                    if (ch != null && ch.gameObject.activeInHierarchy && ch.Pointer != fc.player?.Pointer)
                        sb.Append($" e-{c}@").Append(Cell(ch.transform.position));
                }
            }
            catch (Exception) { }
            return sb.ToString().Trim();
        }

        // the map range's corner: the game's cells + this = the tilemap's (the map files' and SetPos's)
        internal static (int X, int Y) Origin(Last.Map.FieldController fc)
        {
            int ox = 0, oy = 0;
            try
            {
#if !FF4_BUILD
                var data = fc.mapManager?.CurrentMapModel?.AssetData;
                if (data != null)
                {
                    var r = data.mapRange;
                    if (r.width > 0 && r.height > 0) { ox = r.x; oy = r.y; }
                }
#endif
            }
            catch (Exception) { }
            return (ox, oy);
        }

        // can `who` step into tilemap cell (x, y)? the game's own gate (FieldController.IsCanMoveToDestPosition, which a
        // plugin's walk table may detour too)
        public static bool Walkable(Last.Map.FieldController fc, Last.Entity.Field.FieldEntity who, int x, int y)
        {
            var o = Origin(fc);
            var dest = fc.ConvertCellPositionToWorldPosition(new UnityEngine.Vector3(x - o.X, y - o.Y, 0));
            dest.z = who.transform.position.z;
            return fc.IsCanMoveToDestPosition(who, ref dest);
        }

        // is it one step from a tilemap cell to its neighbour, by the room's walls on the floor the player is on? (the
        // game's own route search, that a tap on the field walks by; Walkable knows people and objects only)
        public static bool OneStep(Last.Map.FieldController fc, (int X, int Y) from, (int X, int Y) to)
        {
            var o = Origin(fc);
            var field = fc.Cast<Last.Map.IMapAccessor>();
            float z = MapRouteSearcher.EntityWorldPositionToCellPosition(field, fc.player).z;
            try
            {
                var way = MapRouteSearcher.Search(field, new UnityEngine.Vector3(from.X - o.X, from.Y - o.Y, z), new UnityEngine.Vector3(to.X - o.X, to.Y - o.Y, z), true);
                return way != null && way.Count is 1 or 2;
            }
            catch (Exception e) when (e.Message.Contains("Mapping data index out of range") || e.Message.Contains("IndexOutOfRangeException") || e.Message.Contains("Index was outside the bounds"))
            {
                // An exit on the last row has no approach from beyond the map. Try its other neighbours.
                return false;
            }
        }

        internal static string Steps(int x, int y)
        {
            var fc = FieldMaps.Controller;
            if (fc?.player == null) return "error: not on the field";
            string Way(string name, int dx, int dy) => $"{name} {(OneStep(fc, (x + dx, y + dy), (x, y)) ? "open" : "shut")}";
            return $"steps onto {x},{y}: from {Way("above", 0, -1)}, {Way("below", 0, 1)}, {Way("left", -1, 0)}, {Way("right", 1, 0)}";
        }

        internal static string WalkGrid(int x, int y, int r)
        {
            var fc = FieldMaps.Controller;
            if (fc?.player == null) return "error: not on the field";
            var sb = new System.Text.StringBuilder($"walkable around {x},{y} (player {Positions().Split(' ')[1]}):");
            for (int yy = y - r; yy <= y + r; yy++)
            {
                sb.Append(" | ");
                for (int xx = x - r; xx <= x + r; xx++) sb.Append(Walkable(fc, fc.player, xx, yy) ? '.' : '#');
            }
            return sb.ToString();
        }

        // a timer ran out: its event on the VM, in the SNES map the room stands for now
        static string TimerEvent(string arg)
        {
            int addr;
            if (arg.StartsWith("event:"))       // (Ask: by its number)
            {
                if (!int.TryParse(arg.Substring(6), out int number) || !Package.Events.TryGetValue(number, out addr)) return $"bad event {arg}";
            }
            else if (!int.TryParse(arg, out addr)) return $"bad event {arg}";
            var here = SnesEventRouter.Current();
            var r = Run(addr, here?.SnesMap ?? -1, here?.Pr);
            return r.StartsWith("error") ? r : null;
        }

        // the VM's event bits, words and battle bits in the mod's save: written beside each slot, read back with it, fresh
        // for a new game
        public const string Sidecar = "snesev";
        public static void Persist(HarmonyLib.Harmony h)
        {
            if (persisted) return;
            persisted = true;
            // A room shared by two scenes has the same PR map id and objects in both saves.
            // Keep the VM's choice separately so existing event sidecars stay readable.
            SaveSidecars.Add(h, Sidecar + "room", () =>
                {
                    if (Package?.SaveRoom != true || State == null) return null;
                    var room = SnesEventRouter.Current();
                    return room is { } here && Package.Candidates(here.Pr.Id).Skip(1).Any()
                        ? $"{here.Pr.Id},{here.SnesMap}" : "";
                },
                text =>
                {
                    var pair = text?.Split(',');
                    if (pair?.Length == 2 && int.TryParse(pair[0], out int pr) && int.TryParse(pair[1], out int snes))
                        SnesEventRouter.Arrived(pr, snes);
                    else if (Package?.SaveRoom == true) SnesEventRouter.Arrived(-1, -1);
                },
                () => { if (Package?.SaveRoom == true) SnesEventRouter.Arrived(-1, -1); });
            SaveSidecars.Add(h, Sidecar, () => State?.Serialize(),
                text =>
                {
                    WorldReturn.Loaded();
                    if (Dialect == null) { pendingSave = text; return; }
                    Leave();
                    State = Fresh();
                    if (text == null) return;
                    if (!State.Deserialize(text)) { Kit.Warn("[snesev] a save's event state didn't read: fresh"); State = Fresh(); }
                    else Initial(State, "a save's");
                },
                () => { WorldReturn.Loaded(); if (Dialect != null) { Leave(); State = Fresh(); } else pendingSave = null; });
        }

        // the game went to its title, or another is loaded or begun: an event of the one before (a game over's, which never
        // ends) goes with it
        static void Leave()
        {
            asked = null;
            if (Vm == null) return;
            if (Busy) { Kit.Info($"[snesev] the event at {Vm.Pc:X6} ends with its game"); Vm.Stop("its game ended"); }
            finishing = false;
            Vm = null;
            if (Host.EndScript() is { } ended) Kit.Info("[snesev] its script too: " + ended);
            Host.Reset();
        }

        static HarmonyLib.Harmony own;
        static HarmonyLib.Harmony Own => own ??= new HarmonyLib.Harmony("prkit.snesev." + typeof(SnesEventRunner).Assembly.GetName().Name);

        public static string Run(int addr, int snesMap) => Run(addr, snesMap, null);

        public static string Run(int addr, int snesMap, SnesEventPackage.PrRoom room)
        {
            if (Dialect == null) return "error: snesev load first";
            if (Busy) return "error: an event runs";
            var answers = Vm?.Answers.ToArray() ?? Array.Empty<int>();
            Host.EndEventState();       // (one kept for the last event's room change: this event takes its own)
            Host.Reset();
            Host.Missing.Clear();
            Host.TestBattles = TestRun.Running;
#if PRKIT_PORTS
            if (SnesEventWalker.OwnFights || SnesEventStory.On) Host.TestBattles = false;     // the request fights with the monsters' own HP
#endif
            Host.Log = l => { Kit.Info("[snesev] " + l); Harness.FilmCue(l); };
#if FF6_BUILD
            Host.PartyCharacters = () => Last.Management.UserDataManager.Instance()?.GetPartyMemberData()?.ToArray()
                .Where(m => m != null).Select(m => m.Id) ?? Enumerable.Empty<int>();
#endif
            Host.Room = room;
            if (room == null && (SnesEventRouter.Current() ?? Package.ByPrMap(MapScripts.MapId)) is { } hit && hit.SnesMap == snesMap) Host.Room = hit.Pr;
            Vm = new SnesEventVm(Dialect, Package, State, Host) { SnesMap = snesMap, Rng = Draws.Count > 0 ? new Drawn(Host.Rng) : Host.Rng, Rewarded = PortTrack.Give, Said = PortTrack.Hear };
            foreach (var a in answers) Vm.Answers.Enqueue(a);
            Vm.Trace.Echo = l => Kit.Info("[snesev] " + l);
            Vm.Began = Began;
            SnesEventRouter.Began();
            Vm.Start(addr);
            if (!Package.Entries.ContainsKey(addr))     // an event run by its own address, not from a trigger's case list
                foreach (var id in Package.Events.Where(e => e.Value == addr).Select(e => e.Key).ToArray()) Began(id);
            if (Host.PositionMarks) Vm.Trace.Add("pos", "start " + Positions());
            finishing = true;
            return $"event {addr:X6} started on SNES map {snesMap}";
        }

        static void Began(int ev)
        {
            try { EventBegan?.Invoke(ev); }
            catch (Exception e) { Hooks.WarnOnce("snesev-began", e); }
        }

        // end the VM's event (a test's hung scene): the VM stops, what gathered is dropped and its PR script ended
        public static string Stop()
        {
            if (Vm == null || !Busy) return "stop: no event runs";
            bool playing = !Host.Idle;
            string at = $"{Vm.Pc:X6}";
            Vm.Stop("stopped");
            finishing = false;
            Host.EndEventState();
            Host.Reset();
            return $"stop: event stopped at {at}" + (playing ? "; " + InterpreterCores.EndAll() : "");
        }

        public static string StatusLine()
        {
            if (Vm == null) return "idle";
            if (Busy) return $"running at {Vm.Pc:X6}: {Vm.Steps} instructions, {Host.Scripts} PR scripts" +
                             (Host.PlayingFrames > 300 ? $"; a PR script plays {Host.PlayingFrames} frames, waits: {InterpreterCores.Describe(true)}" : "") +
                             (Host.Held is { } held ? "; " + held : "");
            return (Vm.Error != null ? $"error {Vm.Error}" : "done") + $": {Vm.Steps} instructions, {Host.Scripts} PR scripts" +
                   (Host.Missing.Count > 0 ? "; missing " + string.Join(", ", Host.Missing) : "");
        }

        public static void Register()
        {
            Harness.Register("snesev", Command,
                "snesev load <dialect.json> <package.json> | bits <hex> | bit <hex bit> [0|1] | answer <n ...> | run <address|event:number> [SNES map] | status | trace | " +
                "route on|off [own <SNES map ...>] | talk <object id>|e<entity id> | objects | routed | here | from <SNES map> <x> <y> | stop | cores | renderers | state | host | positions [on|off] | place <x> <y> | items | useitem [content]: the kit's SNES event VM (paths from BepInEx/); " +
                "run answers when the event starts, status says done or running (and where a PR script waits); route: the trigger router in the package's owned " +
                "rooms (own adds rooms); here: which SNES map the room on the field stands for and why; from: the next room is chosen as if the party left that SNES cell for it; stop: end the VM's event and its PR script; cores: the interpreter's running cores; renderers: what the field draws, in sorting order, and its cameras; " +
                "positions: where the field's actors stand (tilemap cells); on: each waited object queue's end and the event's end go into the trace; " +
                "place: the party (with what it rides) on a cell of the map; " +
                "items: the package's item events (ItemEvents) and the last use; useitem: what the field item menu does for an item that runs a script (one taken, its script run), " +
                "default the package's first item event; " +
                "walk base | start ID MAP POINT SNESMAP e<entity>|enter [bits=HEX] [secs=N] [near=X,Y] | status | stop: the port audit's walker, " +
                "one candidate played and what the game did (Events/SnesEventWalker.cs); " +
                "play on|off | ID TARGET [...] | status | stop: a story played on, stop by stop, nothing put back (Events/SnesEventStory.cs); " +
                "way X,Y [X,Y ...]: how many steps the game's own route search takes there from the party's cell (and to the nearest cell beside it); " +
                "host: the installed port's package the plugins' host loaded (SnesEventHost; another plugin's kit copy that hosts it answers every snesev command)");
        }

        // the game's own request for a field object's action (what talking to it or stepping on it asks), by the object's
        // id: the router's path in a test run
        static string Talk(int objectId, int entityId = -1)
        {
            var fc = FieldMaps.Controller;
            var ep = UnityEngine.Object.FindObjectOfType<global::MainGame>()?.eventProcedure;
            if (fc?.entityList == null || ep == null) return "error: not on the field";
            foreach (var e in fc.entityList)
            {
                var p = e?.Property;
                if (p == null || (entityId >= 0 ? p.EntityId != entityId : p.ObjectId != objectId)) continue;
                int before = SnesEventRouter.Routed;
                var act = ep.RequestEntityAction(e);
                string who = entityId >= 0 ? $"e{entityId}" : objectId.ToString();
                return SnesEventRouter.Routed > before ? $"talk {who}: routed ({SnesEventRouter.LastRoute})"
                    : $"talk {who}: the PR's own ({(act == null ? "no action" : "action started")}; {SnesEventRouter.LastRoute})";
            }
            return $"error: no object {objectId} on map {MapScripts.MapId}; " + Objects(fc);
        }

        // the field's objects as the router sees them: object id, entity id, name, cell
        static string Objects(Last.Map.FieldController fc)
        {
            var sb = new System.Text.StringBuilder("objects:");
            foreach (var e in fc.entityList)
            {
                var p = e?.Property;
                if (p == null) continue;
                var c = fc.ConvertWorldPositionToCellPosition(e.transform.position);
                sb.Append($" {p.ObjectId}/{p.EntityId}/{p.ObjectType}@{c.x:0},{c.y:0}{(e.gameObject != null && !e.gameObject.activeInHierarchy ? " hidden" : "")}");
            }
            return sb.ToString();
        }

        internal static string Command(string[] a)
        {
            if (SnesEventHost.Other is { } host) return host(a);   // another kit copy hosts the VM: its state is there
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "status";
            try
            {
                switch (sub)
                {
                    case "load":
                        if (a.Length < 3) return "error: snesev load <dialect.json> <package.json>";
                        return Load(a[1], a[2]);
                    case "bits":
                        if (State == null) return "error: snesev load first";
                        if (a.Length > 1) State.LoadBitsHex(a[1]);
                        return "bits " + State.BitsHex();
                    case "bit":
                        {
                            if (State == null) return "error: snesev load first";
                            if (a.Length < 2) return "error: snesev bit <hex bit> [0|1]";
                            int bit = Convert.ToInt32(a[1], 16);
                            if (a.Length > 2) State.SetBit(bit, a[2] != "0");
                            return $"bit {bit:X3} {(State.Bit(bit) ? 1 : 0)}";
                        }
                    case "quantity":        // what a case list's state compare reads now (riding, gil, vehicle_x:5, fit:1 ...)
                        return a.Length < 2 ? "error: snesev quantity <name>" : $"quantity {a[1]} {Host.Quantity(null, a[1])?.ToString() ?? "none"}";
                    case "answer":
                        if (Dialect == null) return "error: snesev load first";
                        Vm ??= new SnesEventVm(Dialect, Package, State, Host) { Rng = Host.Rng };
                        Vm.Answers.Clear();
                        foreach (var x in a.Skip(1)) Vm.Answers.Enqueue(int.Parse(x));
                        return $"answers {string.Join(" ", Vm.Answers)}";
                    case "run":
                        if (a.Length < 2) return "error: snesev run <address|event:number> [SNES map]";
                        return Run(Address(a[1]), a.Length > 2 ? int.Parse(a[2]) : -1);
                    case "status":
                        return StatusLine();
                    case "route":
                        if (Dialect == null) return "error: snesev load first";
                        if (a.Length > 1 && a[1] == "off") { SnesEventRouter.On = false; return "routing off"; }
                        for (int k = 2; k < a.Length; k++)
                            if (a[k] != "own" && int.TryParse(a[k], out var om)) Package.Owned.Add(om);
                        Persist(Own);
                        SnesEventRouter.Enable(Own);
                        return $"routing on: owned SNES maps {string.Join(" ", Package.Owned.OrderBy(x => x))}";
                    case "talk":
                        return a.Length > 1 && a[1].StartsWith("e") ? Talk(-1, int.Parse(a[1].Substring(1))) : Talk(a.Length > 1 ? int.Parse(a[1]) : -1);
                    case "objects":
                        {
                            var fc = FieldMaps.Controller;
                            return fc?.entityList == null ? "error: not on the field" : Objects(fc);
                        }
                    case "people":
                        return Package == null ? "error: snesev load first" : SnesPeople.Check(Package, MapScripts.MapId);
                    case "routed":
                        return $"routed {SnesEventRouter.Routed}: {SnesEventRouter.LastRoute}";
                    case "here":
                        {
                            if (Package == null) return "error: snesev load first";
                            var c = SnesEventRouter.Current();
                            return c == null ? $"here: map {MapScripts.MapId}: none ({SnesEventRouter.LastChoice})"
                                : $"here: map {MapScripts.MapId}: SNES map {c.Value.SnesMap}{(Package.Owned.Contains(c.Value.SnesMap) ? " owned" : " not owned")}" +
                                  $" entrance {c.Value.Room.Entrance:X6}; {SnesEventRouter.LastChoice}";
                        }
                    case "from":
                        if (Package == null) return "error: snesev load first";
                        if (a.Length < 4) return "error: snesev from <SNES map> <x> <y>";
                        SnesEventRouter.LeftFrom = (int.Parse(a[1]), int.Parse(a[2]), int.Parse(a[3]));
                        return $"from: SNES map {a[1]} at ({a[2]},{a[3]})";
                    case "stop":
                        return Stop();
                    case "cores":
                        return "cores: " + InterpreterCores.Describe(false);
                    case "renderers":
                        return "renderers: " + RoomBackdrops.Renderers();
                    case "loads":
                        return "loads: " + FieldLoads.Describe();
                    case "state":
                        return State == null ? "state: none" : "state " + State.Serialize();
                    case "walkable":
                        return a.Length < 3 ? "error: snesev walkable <x> <y> [radius]" : WalkGrid(int.Parse(a[1]), int.Parse(a[2]), a.Length > 3 ? int.Parse(a[3]) : 3);
                    case "place":
                        {
                            var fc = FieldMaps.Controller;
                            if (a.Length < 3 || fc?.player == null || Busy) return "error: snesev place <x> <y>: on the field, no event running";
                            Place(fc, int.Parse(a[1]), int.Parse(a[2]));
                            return "positions " + Positions();
                        }
                    case "steps":
                        return a.Length < 3 ? "error: snesev steps <x> <y>" : Steps(int.Parse(a[1]), int.Parse(a[2]));
                    case "floor":
                        return Floors(a.Length > 1 ? a[1] : null);
                    case "positions":
                        if (a.Length > 1) { Host.PositionMarks = a[1] == "on"; return "positions " + (Host.PositionMarks ? "on" : "off"); }
                        return "positions " + Positions();
                    case "trace":
                        return Vm == null ? "trace: none" : "trace: " + Vm.Trace;
                    case "host":
                        return "host: " + SnesEventHost.State + (Package != null && SnesEventRouter.On ? "; routing on" : "");
                    case "items":
                        return ItemEvents.Describe();
                    case "useitem":
                        if (a.Length > 1) return ItemEvents.UseLikeMenu(int.Parse(a[1]));
                        // no content: the package's first item event
                        return Package == null || Package.ItemEvents.Count == 0 ? "useitem: the package has no item event"
                            : ItemEvents.UseLikeMenu(Package.ItemEvents.Keys.Min());
#if PRKIT_PORTS
                    case "walk":
                        return SnesEventWalker.Command(a);
                    case "play":
                        return SnesEventStory.Command(a);
                    case "way":
                        return a.Length < 2 ? "error: snesev way X,Y [X,Y ...]" : SnesEventStory.Ways(a);
#endif
                    case "start":
                        return "start: " + (Package?.Start is { } st ? $"event {st.Event} on SNES map {st.SnesMap}, PR map {st.Map} point {st.Point}; " : "none; ") + PortStart.State;
                    default:
                        return $"error: snesev {sub}?";
                }
            }
            catch (Exception e) { return $"error: {e.GetType().Name}: {e.Message}"; }
        }
    }
}
