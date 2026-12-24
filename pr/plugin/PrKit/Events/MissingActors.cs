using System;
using HarmonyLib;
using Last.Interpreter;

namespace PrKit
{
    // A scene that moves somebody the room hasn't loaded. A PR room keeps its people per story state in entity layers;
    // its own scripts only move the ones their layer brings. A translated scene can start in a state that lacks one of
    // its extras: SetPuppet then starts a puppet core whose first instruction finds no entity, the core never ends, and
    // the script waits at its ExecPuppet for good. The puppet is left out instead, and the scene goes on without them.
    // A plugin opts in once: MissingActors.Enable(harmony, () => modActive).
    public static class MissingActors
    {
        public static int Skipped;
        public static string Last = "";
        static Func<bool> active = () => true;
        static bool enabled;

        public static void Enable(Harmony h, Func<bool> isActive)
        {
            if (enabled) return;
            enabled = true;
            active = isActive ?? (() => true);
            h.Patch(AccessTools.Method(typeof(Integrator), nameof(Integrator.PuppetCoreEntry)),
                prefix: new HarmonyMethod(typeof(MissingActors), nameof(Entry_Prefix)));
        }

        // ids from 0 down are the party's (the engine finds or makes those itself)
        public static bool Entry_Prefix(Integrator __instance, int entityID)
        {
            if (entityID <= 0) return true;
            try
            {
                if (!active() || __instance?.entityAccessor == null || __instance.entityAccessor.GetFieldEntity(entityID) != null) return true;
                Skipped++;
                Last = $"entity {entityID} in {__instance.scriptName}";
                var last = Last;
                Hooks.NoteOnce("missing-actor-" + last, () => $"[kit] a scene moves somebody this room hasn't loaded: {last}, left out");
                return false;
            }
            catch (Exception e)
            {
                Hooks.NoteOnce("missing-actor-check", () => $"[kit] missing actors: {e.Message}");
                return true;
            }
        }
    }
}
