using System;
using System.Diagnostics;
using Last.Management;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    public readonly record struct ActiveField(int MapId, int Revision);

    // The field (FieldMap and its fieldController) without searching every loaded object.
    //
    // Object.FindObjectOfType<FieldMap>() walks every object in the scene. On the Steam Deck that takes
    // ~40 ms a call: a mod's recovery points, Gau's rages and its stray-magic check made field walking
    // freeze for ~3 frames twice a second (the user, 2026-11-29; measured with a mod's walk log).
    // Current reads the field from the game's scene manager instead (its loaded sub-scenes: a short
    // list), keeps it while that object lives, and answers the way FindObjectOfType did: the field map
    // while it's loaded and its GameObject active (not during a battle or the title), else null. (In FF V the
    // search still finds the field behind a battle; this answers null there too.)
    // It looks at most once a frame and checks the scene manager again every 15 frames, so a new field
    // after a map change is seen.
    //
    // A game whose field isn't in those lists (none known; every PR shares the Last.* engine) falls back
    // to the search, at most once every 2 s while there's no field, and logs it once.
    //
    // Use FieldMaps.Current / FieldMaps.Controller for anything that runs often. Test harnesses may keep
    // the search.
    public static class FieldMaps
    {
        const int RecheckFrames = 15;
        const float SearchEvery = 2f;

        static FieldMap cached;          // the last field map found (alive or not)
        static IntPtr cachedPtr;
        static int askedFrame = -1, checkedFrame = -1000;
        static FieldMap answer;          // this frame's answer
        static bool scenesWork;          // the scene manager's lists have held a field map in this game
        static bool searching;           // fell back to the search (the lists never had it)
        static float nextSearch;
        static bool loadingMap;
        static int activeRevision, lastActiveMap, lastActiveObject;

        // how many times a different field map object came (a map load that made a new one, the field
        // after the title): callers that keep per-field state can compare it
        public static int Changes { get; private set; }

        public static int Searches { get; private set; }   // slow searches made (the fallback)

        public static FieldMap Current
        {
            get
            {
                int f = Time.frameCount;
                if (f == askedFrame && (answer == null || Alive(answer))) return answer;
                askedFrame = f;
                answer = null;
                try { answer = Look(f); }
                catch (Exception e) { Hooks.WarnOnce("FieldMaps", e); }
                return answer;
            }
        }

        public static Last.Map.FieldController Controller => Current?.fieldController;

        // The field comes back from a battle or a menu: it puts the party's sprites back and, with no script of its own
        // under way, fades itself in. A script started now fades at the same time, the field's fade takes the picture
        // over, and the script's FadeOut or Flash waits for an alpha that never comes.
        public static bool Resuming => Current?.playerStateMachine?.Current is FieldMap.PlayerState.Resume or FieldMap.PlayerState.ResumeMenu;

        // the title screen is up (a read of the current sub-scene, not a search of every object in it)
        public static bool AtTitle
        {
            get
            {
                try { return Last.Management.SceneManager.Instance?.GetCurrentSubSceneManager()?.TryCast<SubSceneManagerTitle>() != null; }
                catch (Exception) { return false; }
            }
        }

        static SubSceneManagerMainGame MainGameManager =>
            Last.Management.SceneManager.Instance?.GetCurrentSubSceneManager()?.TryCast<SubSceneManagerMainGame>();

        internal static SubSceneManagerMainGame.State? MainGameState => MainGameManager?.GetCurrentState();

        // A window of the remaster's own (a shop) leaves the field in its Event state, for the script that opened it to end:
        // the game's script runner then goes back to Player. A script played without that runner asks for it here.
        internal static void EndEventState()
        {
            if (MainGameState == SubSceneManagerMainGame.State.Event) MainGameManager.ChangeState(SubSceneManagerMainGame.State.Player);
        }

        // The field in the state the game's own events play in (no minimap, button guide or talk bubble, no input to the map),
        // from the player's; false when it isn't the player's now.
        internal static bool BeginEventState()
        {
            if (MainGameState != SubSceneManagerMainGame.State.Player || Active == null) return false;
#if FF4_BUILD
            // InitPlayer reads the battle return flag on every transition back from
            // Event. Once the field has resumed, a second Resume has no battle to
            // finish it and leaves the input device disabled.
            var map = Current;
            if (map?.playerStateMachine?.Current == FieldMap.PlayerState.Play &&
                map.GetArguments() is { } args && args.GetInt(FieldMap.ArgumentsKeyMapReterunBattle, 0) > 0)
                args.SetInt(FieldMap.ArgumentsKeyMapReterunBattle, 0);
#endif
            MainGameManager.ChangeState(SubSceneManagerMainGame.State.Event);
            return true;
        }

        // The party's own menu, as the player's button opens it (FieldMenuStop: out of a scene). -> false without a field
        internal static bool OpenMainMenu()
        {
            if (MainGameManager is not { } main) return false;
            main.ChangeState(SubSceneManagerMainGame.State.Menu);
            return true;
        }

        // Leaving the player's state stops everyone where they are, in the middle of a step too, until the state is back: a step
        // someone is taking ends, and nobody starts one of their own. -> whether anyone was on the way
        internal static bool LetStepsEnd()
        {
            if (Controller?.entityList is not { } all) return false;
            bool any = false;
            foreach (var e in all)
            {
                if (e == null || !e.IsMoving) continue;
                e.ResumeMove();
                any = true;
            }
            return any;
        }

        // The field can stay active while the map controller's resources are being exchanged.
        // Wait out those states before exposing the map to callers that use its coordinates.
        public static ActiveField? Active
        {
            get
            {
                var state = MainGameState;
                if (state is SubSceneManagerMainGame.State.Init or SubSceneManagerMainGame.State.ChangeMap)
                {
                    loadingMap = true;
                    return null;
                }
                if (state == SubSceneManagerMainGame.State.FieldReady || Current == null) return null;
                int map = UserDataManager.Instance()?.CurrentMapId ?? 0;
                if (map <= 0) return null;

                // A round trip between samples can rebuild a map inside the same FieldMap object.
                // A battle or menu can hide that object without starting a new map load.
                if (loadingMap || map != lastActiveMap || Changes != lastActiveObject)
                {
                    activeRevision++;
                    loadingMap = false;
                    lastActiveMap = map;
                    lastActiveObject = Changes;
                }
                return new ActiveField(map, activeRevision);
            }
        }

        static bool Alive(FieldMap m) => m != null;   // Unity's ==: false once the object is destroyed

        static FieldMap Look(int frame)
        {
            bool alive = Alive(cached);
            if (!alive || frame - checkedFrame >= RecheckFrames)
            {
                checkedFrame = frame;
                var found = FromScenes();
                if (found != null) { scenesWork = true; searching = false; Keep(found); alive = true; }
                else if (alive && scenesWork) { cached = null; alive = false; }   // out of the lists: unloaded
            }
            if (!alive && !scenesWork)
            {
                float t = Time.realtimeSinceStartup;
                if (t >= nextSearch)
                {
                    nextSearch = t + SearchEvery;
                    Searches++;
                    var found = Object.FindObjectOfType<FieldMap>();
                    if (found != null)
                    {
                        if (!searching)
                            Kit.Info("[kit] FieldMaps: the field map isn't in the scene manager's lists here; " +
                                     $"finding it by a search of every object (slow), at most every {SearchEvery} s while there's none");
                        searching = true;
                        Keep(found);
                        alive = true;
                    }
                }
            }
            if (!alive) return null;
            return cached.gameObject.activeInHierarchy ? cached : null;
        }

        static void Keep(FieldMap m)
        {
            if (m.Pointer != cachedPtr) { cachedPtr = m.Pointer; Changes++; }
            cached = m;
        }

        // the loaded sub-scenes (field, battle, menus) and the main scene's: their components
        static FieldMap FromScenes()
        {
            var sm = Last.Management.SceneManager.Instance;
            if (sm == null) return null;
            return In(sm.GetCurrentSubSceneManager()?.currentSceneList) ?? In(sm.currentSceneList);
        }

        static FieldMap In(Il2CppSystem.Collections.Generic.List<Last.Management.SceneElement> list)
        {
            if (list == null) return null;
            for (int i = 0; i < list.Count; i++)
            {
                var c = list[i]?.SceneComponent;
                var m = c == null ? null : c.TryCast<FieldMap>();
                if (m != null) return m;
            }
            return null;
        }

        // tests: the answer callers get now (kept) and a fresh one against the search, and what each costs
        public static string Report()
        {
            var kept = Current;
            var sw = Stopwatch.StartNew();
            askedFrame = -1;
            checkedFrame = -1000;
            var mine = Current;
            double fast = sw.Elapsed.TotalMilliseconds;
            sw.Restart();
            var search = Object.FindObjectOfType<FieldMap>();
            double slow = sw.Elapsed.TotalMilliseconds;
            FieldMap listed = null;
            try { listed = FromScenes(); } catch (Exception) { }
            bool Is(FieldMap a) => (a == null && search == null) || (a != null && search != null && a.Pointer == search.Pointer);
            bool same = Is(kept) && Is(mine);
            return $"fieldmaps: {(same ? "same" : "DIFFERENT")}{(Is(kept) ? "" : " (kept)")}; current {(mine == null ? "none" : "yes")} {fast:0.###} ms, " +
                   $"search {(search == null ? "none" : "yes")} {slow:0.###} ms; in the scene lists {(listed == null ? "no" : listed.Pointer == search?.Pointer ? "yes (same)" : "yes")}" +
                   $"{(listed != null ? $" active {listed.gameObject.activeInHierarchy}" : "")}; " +
                   $"scenes work {scenesWork}, searching {searching}, changes {Changes}, searches {Searches}";
        }
    }
}
