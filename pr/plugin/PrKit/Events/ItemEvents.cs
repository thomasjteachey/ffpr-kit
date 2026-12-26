using System;
using Last.Data.User;
using Last.Defaine.Audio;
using Last.Management;

namespace PrKit.Events
{
    // Items whose use from the field item menu runs an event on the VM (package "item_events"): the port makes each a PR
    // item the menu uses the way it uses its tent (a ScriptExecution function running the item's own resident script,
    // tools/snes_port.py item_event_item), and that script says SysCall "KIT:item_event <content>". Here: the item is
    // refused where the package says (the SNES maps the mod's own menu code refuses it on: a beep, the item back), else
    // its VM entry runs once the PR script has ended (the trigger list's cases pick the event, as a step-on would).
    // "keep": the mod's item isn't used up (the PR's menu took one: it goes back). Game-agnostic: all data.
    // Harness: `snesev items` lists them and what the last use did.
    public static class ItemEvents
    {
        public const string Command = "KIT:item_event";
        public static string LastUse { get; private set; } = "no item used";
        static SnesEventPackage.ItemEvent pending;
        static int pendingMap = -1;
        static bool registered;

        public static void Enable(HarmonyLib.Harmony h, Func<bool> loaded)
        {
            if (registered) return;
            registered = true;
            SysCalls.Register(h, Command, (args, mc) =>
            {
                if (mc != null && !mc.IsFirstClock()) return 0;
                LastUse = Use(args.Length > 0 ? args[0] : "");
                Kit.Info("[snesev] item: " + LastUse);
                return 0;
            }, loaded);
            // The menu's use of a script item ends in the field's IMenuAccessor.RequestItemScript(script id); the field
            // runs that script by name as the menu closes. A port's own resident script isn't found there (the tent's
            // is: FF V, 2026-12-13), so the request for an item event's script is taken here: the item's VM entry is
            // queued and the field's request cleared (the SysCall above stays for a game that does find the script)
            try
            {
                var m = HarmonyLib.AccessTools.Method(typeof(global::FieldMap), "Last_Map_IMenuAccessor_RequestItemScript");
                if (m != null) h.Patch(m, postfix: new HarmonyLib.HarmonyMethod(typeof(ItemEvents), nameof(AfterRequest)));
                else Kit.Warn("[snesev] item events: FieldMap.RequestItemScript not found (items run only through their script)");
            }
            catch (Exception e) { Kit.Warn("[snesev] item events: RequestItemScript not hooked: " + e.Message); }
        }

        static System.Collections.Generic.Dictionary<int, int> scriptContents;
        static SnesEventPackage scriptsOf;

        // the item event a menu-requested script id stands for (content id), or -1
        static int ContentOfScript(int scriptId)
        {
            var p = SnesEventRunner.Package;
            if (p == null || p.ItemEvents.Count == 0) return -1;
            if (scriptsOf != p)
            {
                scriptContents = new System.Collections.Generic.Dictionary<int, int>();
                foreach (int content in p.ItemEvents.Keys)
                {
                    var sc = ScriptOf(content);
                    if (sc != null) scriptContents[sc.Id] = content;
                }
                scriptsOf = p;
            }
            return scriptContents.TryGetValue(scriptId, out int c) ? c : -1;
        }

        static void AfterRequest(global::FieldMap __instance, int scriptId)
        {
            try
            {
                int content = ContentOfScript(scriptId);
                if (content < 0) return;
                __instance.requestItemScriptName = "";
                LastUse = Use(content.ToString());
                Kit.Info("[snesev] item: " + LastUse);
            }
            catch (Exception e) { Hooks.WarnOnce("item-event-request", e); }
        }

        // the item's field script: its menu function group's first function's script (ScriptExecution)
        static Last.Data.Master.Script ScriptOf(int content)
        {
            var mm = Last.Data.Master.MasterManager.Instance;
            int group = MenuFunctionOf(content);
            var g = group > 0 ? mm.GetData<Last.Data.Master.FunctionGroup>(group) : null;
            return g != null ? mm.GetData<Last.Data.Master.Script>(g.Function1Value1) : null;
        }

        // a menu use that leaves the menu for a scene on the field: the Tent, an item event, Teleport
        internal static bool RunsScene(int functionGroup) => functionGroup > 0 &&
            Last.Data.Master.MasterManager.Instance?.GetData<Last.Data.Master.FunctionGroup>(functionGroup)?.Function1Id == (int)Last.Defaine.Master.FunctionType.ScriptExecution;

        // the function group an item runs from the menu, or 0
        internal static int MenuFunctionOf(int content)
        {
            var mm = Last.Data.Master.MasterManager.Instance;
            var c = mm?.GetData<Last.Data.Master.Content>(content);
            return (c != null ? mm.GetData<Last.Data.Master.Item>(c.TypeValue) : null)?.MenuFunctionGroupId ?? 0;
        }

        static string Use(string arg)
        {
            var p = SnesEventRunner.Package;
            if (p == null) return "no package";
            if (!int.TryParse(arg, out int content) || !p.ItemEvents.TryGetValue(content, out var it)) return $"content {arg}: no item event";
            var here = SnesEventRouter.Current();
            int snes = here?.SnesMap ?? -1;
            if (it.Keep) GiveBack(content);
            if (snes >= 0 && it.Deny.Contains(snes))
            {
                try { AudioManager.Instance?.PlaySe(SystemSeDefine.BeepId, 0f, 0f, 0f); } catch { }
                return $"content {content} refused on SNES map {snes} (PR map {MapScripts.MapId})";
            }
            pending = it;
            pendingMap = snes;
            return $"content {content}: entry {it.Entry:X6} queued on SNES map {snes} (PR map {MapScripts.MapId})";
        }

        // the menu's use took one; the mod's item stays: back to one (a second use's stack is left alone)
        static void GiveBack(int content)
        {
            try
            {
                var udm = UserDataManager.Instance();
                if ((udm?.SearchOwnedItem(content)?.Count ?? 0) == 0) new OwnedItemClient().AddOwnedItem(content, 1);
            }
            catch (Exception e) { Hooks.WarnOnce("item-event-keep", e); }
        }

        // every frame, from the host: the queued entry runs once the field is the player's again
        public static void Update()
        {
            if (pending == null || SnesEventRunner.Busy || MapScripts.Busy) return;
            if (FieldMaps.Active == null || FieldMaps.MainGameState != Last.Management.SubSceneManagerMainGame.State.Player) return;
            var it = pending;
            pending = null;
            var r = SnesEventRunner.Run(it.Entry, pendingMap);
            LastUse = $"content {it.Content}: entry {it.Entry:X6}: {r}";
            Kit.Info("[snesev] item: " + LastUse);
        }

        // test runs (`snesev useitem <content>`): what the field item menu does for a ScriptExecution item: one taken,
        // then the item's own script (its menu function group's first function's script) requested from the field the
        // way the item menu requests it (MenuManager.RequestScript); the field runs it as the menu closes, and
        // opening the menu clears it, so a test sends this with the menu open, then closes the menu
        public static string UseLikeMenu(int content)
        {
            var sc = ScriptOf(content);
            if (sc == null) return $"useitem: content {content} has no field script (ScriptExecution)";
            int have = UserDataManager.Instance()?.SearchOwnedItem(content)?.Count ?? 0;
            if (have == 0) return $"useitem: content {content}: none owned";
            var fm = FieldMaps.Current;
            if (fm == null) return "useitem: not on the field";
            var menu = Last.UI.MenuManager.Instance;
            if (menu == null) return "useitem: no menu manager";
            new OwnedItemClient().RemoveOwnedItem(content, 1);
            menu.RequestScript(sc.Id);
            return $"useitem: content {content} ({have} owned): script {sc.Id} {sc.ScriptName} requested " +
                   $"(the field's request: {(string.IsNullOrEmpty(fm.requestItemScriptName) ? "none" : fm.requestItemScriptName)}); last: {LastUse}";
        }

        public static string Describe()
        {
            var p = SnesEventRunner.Package;
            if (p == null) return "items: no package";
            var rows = new System.Collections.Generic.List<string>();
            foreach (var it in p.ItemEvents.Values)
                rows.Add($"content {it.Content} (SNES item {it.SnesItem}): entry {it.Entry:X6}, refused on {it.Deny.Count} SNES maps{(it.Keep ? ", kept" : "")}");
            return $"items: {rows.Count} item events" + (rows.Count > 0 ? "; " + string.Join("; ", rows) : "") + $"; last: {LastUse}";
        }
    }
}
