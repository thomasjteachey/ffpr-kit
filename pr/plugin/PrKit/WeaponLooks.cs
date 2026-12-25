using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The weapon in a fighter's hand, and thrown, as a mod draws it (WeaponPictures: the game's sprite in the mod's
    // colors, with the mod's own pixels). The weapon's row keeps the game's battle_equipment_asset, so its swing,
    // position and sound are the game's; each weapon id has its own picture, whatever others share the asset.
    //
    //   var looks = WeaponLooks.Install(harmony, file);     once, in the plugin's Load; null: no file
    //   WeaponLooks.Use(harmony, file);                     again each time it changes (a seed's; null: the game's own)
    //   EffectLooks.Install(harmony, WeaponLooks.HitEffects(), folder)   the hits' colors, with the mod's other effects
    //
    // A weapon's sprites come from its LoadWeaponAsset, made by BattleWeapon.Init: what that hands out is replaced.
    public static class WeaponLooks
    {
        static WeaponPictures pictures;
        static readonly Dictionary<IntPtr, int> weapons = new Dictionary<IntPtr, int>();        // loader -> weapon id
        static readonly Dictionary<(int, string), Sprite> made = new Dictionary<(int, string), Sprite>();
        static bool inside, hooked;
        public static string Last = "none";
        public static int Made;

        public static WeaponPictures Install(Harmony h, string file)
        {
            if (pictures == null) Use(h, file);
            return pictures;
        }

        public static void Use(Harmony h, string file)
        {
            made.Clear();
            weapons.Clear();
            WeaponPictures read = null;
            try { if (file != null && File.Exists(file)) read = WeaponPictures.Parse(File.ReadAllText(file)); }
            catch (Exception e) { Kit.Warn($"[weapon looks] {Path.GetFileName(file)}: {e.Message}"); }
            pictures = read;
            if (read == null || read.Looks.Count == 0 && hooked) return;
            bool ok = hooked || Hooks.Patch(h, typeof(BattleWeapon), nameof(BattleWeapon.Init), typeof(WeaponLooks), postfix: nameof(Ready))
                & Hooks.Patch(h, typeof(LoadWeaponAsset), nameof(LoadWeaponAsset.GetSprite), typeof(WeaponLooks), postfix: nameof(Shown), args: new[] { typeof(int) })
                & Hooks.Patch(h, typeof(LoadWeaponAsset), nameof(LoadWeaponAsset.GetSprite), typeof(WeaponLooks), postfix: nameof(Shown), args: new[] { typeof(string) });
            Kit.Info($"[weapon looks] {read.Looks.Count} weapons in the mod's colors, {read.Drawings.Count} drawings{(ok ? "" : " (not hooked)")}");
            hooked = true;
        }

        // The hits' colors, as EffectLooks takes them.
        public static Dictionary<int, EffectLook> HitEffects()
        {
            var to = new Dictionary<int, EffectLook>();
            if (pictures == null) return to;
            var names = new JsonSerializerOptions { PropertyNameCaseInsensitive = true };
            foreach (var e in pictures.Effects) to[e.Key] = JsonSerializer.Deserialize<EffectLook>(e.Value, names);
            return to;
        }

        static void Ready(BattleWeapon __instance, int __0)
        {
            try
            {
                var loader = __instance?.loadWeaponAsset;
                if (loader == null || pictures == null) return;
                if (weapons.Count > 256) weapons.Clear();     // loaders of battles long over
                if (pictures.Looks.ContainsKey(__0)) weapons[loader.Pointer] = __0;
                else weapons.Remove(loader.Pointer);          // a new loader where an old one was
            }
            catch (Exception e) { Hooks.WarnOnce("weaponlooks.init", e); }
        }

        static void Shown(LoadWeaponAsset __instance, ref Sprite __result)
        {
            if (inside || __result == null || !weapons.TryGetValue(__instance.Pointer, out int weapon)) return;
            try
            {
                inside = true;
                var look = pictures.Looks[weapon];
                string name = __result.name;
                if (made.TryGetValue((weapon, name), out var kept) && kept != null) { __result = kept; return; }
                var from = __result;
                if (look.Sprite != null && name == "Default_00") from = __instance.GetSprite(look.Sprite) ?? __result;
                var mine = pictures.Changes(look, from.name) ? Make(look, from, $"weapon {weapon} {name}") : from;
                if (mine == null) return;
                if (mine != from) made[(weapon, name)] = mine;
                __result = mine;
            }
            catch (Exception e) { Hooks.WarnOnce("weaponlooks.sprite", e); }
            finally { inside = false; }
        }

        static Sprite Make(WeaponPictures.Look look, Sprite game, string name)
        {
            var raw = SpritePixels.Read(game, out int w, out int h);
            var picture = pictures.Make(look, game.name, raw, w, h);
            var sprite = SpritePixels.Make(game, picture.Rgba, picture.Width, picture.Height, name, picture.Left, picture.Bottom);
            Made++;
            Last = $"{name}: {look.Asset} {game.name}{(look.Drawing == null ? "" : $", drawing {look.Drawing}")}, {picture.Width}x{picture.Height}";
            return sprite;
        }

        public static string Describe() => pictures == null ? "weapon looks: none"
            : $"weapon looks: {pictures.Looks.Count} weapons, {pictures.Effects.Count} hit colors, {pictures.Trails.Count} trails; {Made} pictures made, last {Last}";
    }
}
