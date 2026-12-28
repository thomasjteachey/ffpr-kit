using System;
using Last.Interpreter;
using Last.Management;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The field's event scripts from a plugin (any PR): what runs now, and starting one of the current
    // map's scripts. A map runs only the scripts its map group's package.json lists (tools/pr_script.py
    // list_in_map adds a mod's own).
    public static class MapScripts
    {
        static readonly Func<Integrator, bool> isMainCoreAlive = InterpreterCheck("IsMainCoreAlive");
        static readonly Func<Integrator, bool> existsReserveScript = InterpreterCheck("ExistsReserveScript");

        static Func<Integrator, bool> InterpreterCheck(string name)
        {
            var method = HarmonyLib.AccessTools.Method(typeof(Integrator), name, Type.EmptyTypes);
            return method != null && method.ReturnType == typeof(bool) ? method.CreateDelegate<Func<Integrator, bool>>() : null;
        }

        // the script the interpreter runs or last ran (a script's name stays after it ends)
        public static string Current
        {
            get { try { return Integrator.Instance?.scriptName; } catch (Exception) { return null; } }
        }

        // a script runs, or one waits to (reserved for the next map)
        public static bool Busy
        {
            get
            {
                try
                {
                    var i = Integrator.Instance;
                    return i != null && (MainCoreAlive(i) || existsReserveScript?.Invoke(i) == true);
                }
                catch (Exception) { return true; }
            }
        }

        // Some games omit one or both interpreter checks (FF IV has no IsMainCoreAlive). The other games' own check is the main
        // core's IsReady: it stopped for this frame and goes on in the next one. (IsAwake is only a script that hasn't had its
        // first frame yet; one that ended is halted.)
        static readonly Func<Integrator, Core> mainCore = isMainCoreAlive != null ? null : Getter<Integrator, Core>("mainCore");
        static readonly Func<Core, bool> isReady = isMainCoreAlive != null ? null : Getter<Core, bool>("IsReady");

        static Func<T, V> Getter<T, V>(string name)
        {
            var get = HarmonyLib.AccessTools.PropertyGetter(typeof(T), name);
            return get != null && get.ReturnType == typeof(V) ? get.CreateDelegate<Func<T, V>>() : null;
        }

        public static bool MainCoreAlive(Integrator i)
        {
            if (i == null) return false;
            try
            {
                if (isMainCoreAlive != null) return isMainCoreAlive(i);
                return isReady != null && mainCore?.Invoke(i) is { } core && isReady(core);
            }
            catch (System.Exception) { return false; }
        }

        public static int MapId => UserDataManager.Instance()?.CurrentMapId ?? -1;

        // The main game scene (it holds the event procedure). Kept once found: a search of every object
        // takes tens of milliseconds on a handheld, which shows as a hitch when a step starts a script.
        // Found in the scene manager's main scene list first; the search is only the fallback.
        static MainGame game;
        public static MainGame Game
        {
            get
            {
                if (game != null) return game;   // Unity's ==: false once the scene is destroyed
                game = null;
                try
                {
                    var list = SceneManager.Instance?.currentSceneList;
                    if (list != null)
                        for (int i = 0; i < list.Count && game == null; i++)
                            game = list[i]?.SceneComponent?.TryCast<MainGame>();
                }
                catch (Exception) { }
                if (game == null) game = Object.FindObjectOfType<MainGame>();
                return game;
            }
        }

        // a script reserved for the next map waits while none runs (the field never starts it on this map)
        public static bool ReservedOnly
        {
            get
            {
                try { var i = Integrator.Instance; return i != null && !MainCoreAlive(i) && existsReserveScript?.Invoke(i) == true; }
                catch (Exception) { return false; }
            }
        }

        // drops a script reserved for the next map; true if one was
        public static bool CancelReserved()
        {
            var i = Integrator.Instance;
            if (i == null || existsReserveScript?.Invoke(i) != true) return false;
            i.CancelReservedScript();
            return true;
        }

        // Ends every running script (Integrator.ExitAll) and drops a reserved one: the name of the one that ran, or null.
        // Not for a script whose battle goes on (it waits for the battle).
        public static string EndAll()
        {
            var i = Integrator.Instance;
            if (i == null) return null;
            string ran = MainCoreAlive(i) ? i.scriptName ?? "?" : null;
            if (ran != null) i.ExitAll();
            CancelReserved();
            return ran;
        }

        // Starts one of the current map's scripts as a talk event does. With the battle events' callbacks
        // (a no-op set) the interpreter clears its busy state when the script ends, so the game's own scripts
        // that follow aren't refused ("Interpreter is busy"). cancelReserved: drop a script reserved for the
        // next map first (the harness does; the game's own flow keeps it). Returns null or why it didn't start.
        public static string Start(string name, bool cancelReserved = false)
        {
            var ep = Game?.eventProcedure;
            if (ep == null) return "no event procedure (not on the field?)";
            var integ = Integrator.Instance;
            if (cancelReserved && integ != null && existsReserveScript?.Invoke(integ) == true) integ.CancelReservedScript();
            ICallbacks cb = null;
            try { cb = new Last.Battle.EventCallBacks().Cast<ICallbacks>(); }
            catch (Exception) { }
            return ep.EventRunScript(name, cb) ? null : $"{name} didn't start (not in map {MapId}'s list, or a script runs)";
        }
    }
}
