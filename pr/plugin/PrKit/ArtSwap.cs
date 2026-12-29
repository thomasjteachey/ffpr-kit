using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Management;
using UnityEngine;
using UnityEngine.U2D;

namespace PrKit
{
    // Art served from a folder instead of the game's bundles, swapped live (no restart, no Magicite
    // files): a randomizer seed's character sprites, portraits and monster images (a mod's
    // makeover and remonsterate, 2026-11-20). Magicite can't do that: it only maps files present at
    // its start, and keeps the sprites of the atlases it builds for good.
    //
    //   ArtSwap.Install(harmony);            once, in the plugin's Load
    //   ArtSwap.Load(dir);                   dir/art.json (null: none) is now the served art (the base layer)
    //   ArtSwap.SetLayer("costume:terra", dir)   one more set on top (null: off again); later layers win where
    //                                        they serve the same address or atlas frame (a costume per character
    //                                        over a seed's art, each switched on its own). Safe mid-scene:
    //                                        a named layer's old textures stay loaded (what's on screen keeps
    //                                        drawing; reused if it comes back); only a base Load frees them
    //
    // art.json: {"sprites": {address: {"png": file, "rect": [x, y, w, h], "pivot": [px, py], "ppu": 1, "border": [l, b, r, t],
    //            "tile": true}},                              (a window's picture that repeats instead of stretching)
    //            "atlases": {atlas name: {sprite name: {png, rect, pivot}}}}
    // rect is top-down pixels in the PNG (as tools/snes_charsprites.py pack writes it); pivot is
    // Unity's (0..1, from the bottom left); 1 pixel per unit, point filtered (the PR's own setting).
    // - sprites: the game asks ResourceManager for an address ("Assets/GameAssets/Serial/Res/Chara/
    //   Battle/BC_FF6_P001/Idle_00"); CheckCompleteAsset's postfix (as Magicite's) puts ours in
    //   completeAssetDic. Entries the game already holds are replaced on Load (the originals kept and
    //   put back when a later Load no longer serves them). A battle reads a character's frames by group, straight from
    //   completeAssetDic, so ours go in again whenever the game asks for a group's keys (GroupKeysPost). A frame cut
    //   from a bigger PNG gets a texture of its own here (OwnTexture), as the game's have: the battle's renderer draws
    //   a sprite's whole texture (EntityMeshRenderer.SetupAtlasTexture looks at the rect of the game's atlases only).
    // - atlases: a field character's frames are one SpriteAtlas ("MO_FF6_P001"); GetSprite, GetSprites
    //   answer with our available frames. Live atlases also update sprites cached by field animations.
    // - keys: {group: {key: address}} the game doesn't have (a monster image of its own: a master row
    //   points at group + key); added to AssetBundlePathMatch (as Magicite adds its new keys), and the
    //   address is in completeAssetDic from Load on, so the game never asks its bundles for it.
    // - new_groups: {group: {"like": an existing NPC group, "atlas": name}}: a field NPC group the game never shipped,
    //   its atlas a renamed copy of `like`'s (ArtNewGroups.cs); the mod's frames come from `atlases` under its name,
    //   the others are `like`'s, repainted when the group has a "grade".
    // Two plugins serving the same thing: ArtClaims decides (a mod's own art over an add-on's), checked again in Tick.
    public static class ArtSwap
    {
        public static string Tag = "[art]";

        sealed class Entry
        {
            public string Folder;      // the layer's folder (Png is relative to it)
            public string Png;
            public Rect Rect;          // Unity's (bottom-up)
            public Vector2 Pivot;
            public float Ppu = 1f;     // pixels per unit (the PR's characters and monsters: 1; its UI: 100)
            public Vector4 Border;     // a 9-slice UI sprite's borders (left, bottom, right, top)
            public bool Tile;          // a window's background that repeats over it
            public Sprite Sprite;      // made on first use
            public bool New;           // an address of a key we added: the game has no asset there
            public bool Preload;       // put in completeAssetDic on Load (else when the game first checks it)
        }

        static readonly object gate = new object();
        static Dictionary<string, Entry> sprites = new Dictionary<string, Entry>(StringComparer.OrdinalIgnoreCase);
        static Dictionary<string, Dictionary<string, Entry>> atlases = new Dictionary<string, Dictionary<string, Entry>>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<string, Texture2D> textures = new Dictionary<string, Texture2D>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<string, Il2CppSystem.Object> originals = new Dictionary<string, Il2CppSystem.Object>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<IntPtr, UnityEngine.UI.Image.Type> repeating = new Dictionary<IntPtr, UnityEngine.UI.Image.Type>();   // an image that repeats -> how the game drew it
        static readonly Dictionary<string, Sprite> uiOriginals = new Dictionary<string, Sprite>(StringComparer.OrdinalIgnoreCase);
        const string UiAddress = "Assets/GameAssets/Common/UI/Common/Sprites/";
        static readonly HashSet<IntPtr> ours = new HashSet<IntPtr>();
        // every sprite made here (served or shadowed by a later layer): never mistaken for the game's original
        static readonly HashSet<IntPtr> made = new HashSet<IntPtr>();
        // Switched off live (2026-11-29, BO's SNES Graphics on the Deck: white portraits, SNES sprites kept): a preloaded
        // address the game never loaded itself has no original to put back, and much of the game reads completeAssetDic
        // (GetAssetData) without loading again. So such addresses are asked of the game again (RequestLoadAssetBundle, by
        // the path list's group + key), and for a while after a change what's on screen (UI Images, SpriteRenderers)
        // showing a sprite made here for an address no longer served gets the game's (or, switched on, ours) (SwapOnScreen).
        static readonly Dictionary<IntPtr, string> madeFor = new Dictionary<IntPtr, string>();       // a made sprite -> its address
        static readonly Dictionary<IntPtr, string> gameFor = new Dictionary<IntPtr, string>();       // the game's sprite -> its address
        // Art is null for the game's atlas frames. Both kinds can be cached by the animation.
        static readonly Dictionary<IntPtr, (SpriteAtlas Atlas, string Frame, Entry Art, Sprite Original)> atlasFrames =
            new Dictionary<IntPtr, (SpriteAtlas, string, Entry, Sprite)>();
        static Predicate<string> liveAtlas;
        static int claimsSeen;             // ArtClaims.Version at the last merge
        static int leftOut;                // entries left to another plugin's claim
        static readonly HashSet<string> leftTo = new HashSet<string>();
        static readonly HashSet<string> reloading = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<IntPtr, (UnityEngine.UI.Image Image, string Address)> watched = new Dictionary<IntPtr, (UnityEngine.UI.Image, string)>();
        static float swapUntil = -1f;
        public static int Swapped;
        static int correctedAssignments;
        sealed class Layer
        {
            public string Name, Folder;
            public Dictionary<string, Entry> Sprites;
            public Dictionary<string, Dictionary<string, Entry>> Atlases;
        }
        static readonly List<Layer> layers = new List<Layer>();
        static bool installed;
        public static int Served, AtlasServed;
        public static string Last = "none";

        static Harmony harmony;

        public static void Install(Harmony h) => Install(h, null);

        public static void Install(Harmony h, Predicate<string> trackLiveAtlas)
        {
            if (installed) return;
            installed = true;
            harmony = h;
            liveAtlas = trackLiveAtlas;
            Hooks.Patch(h, typeof(ResourceManager), "CheckCompleteAsset", typeof(ArtSwap), postfix: nameof(CheckCompletePost));
            Hooks.Patch(h, typeof(Il2CppSystem.Asset.AssetBundlePathMatch), "GetAssetKeys", typeof(ArtSwap), postfix: nameof(GroupKeysPost));
            Hooks.Patch(h, typeof(SpriteAtlas), "GetSprite", typeof(ArtSwap), prefix: nameof(GetSpritePre),
                postfix: nameof(GetSpritePost), args: new[] { typeof(string) });
            Hooks.Patch(h, typeof(SpriteAtlas), "GetSprites", typeof(ArtSwap), postfix: nameof(GetSpritesPost),
                args: new[] { typeof(Il2CppReferenceArray<Sprite>) });
            if (liveAtlas != null)
                Hooks.Patch(h, AccessTools.PropertySetter(typeof(SpriteRenderer), nameof(SpriteRenderer.sprite)),
                    typeof(ArtSwap), prefix: nameof(SpriteRendererSetPre));
            Hooks.Patch(h, typeof(UnityEngine.UI.Image), "OnEnable", typeof(ArtSwap), postfix: nameof(ImageEnablePost));
            if (newGroupNames.Count > 0) InstallGroupHooks();
            foreach (var m in new[] { "UpdateSprite", "LateUpdatePositionToMaterial" })
                Hooks.Patch(h, typeof(Last.Entity.Field.FieldCharaEntity), m, typeof(ArtSwap), postfix: nameof(FieldCharaPost));
        }

        // A field character is drawn twice from one frame: its body under the tiles that cover characters and its
        // head over them (the remaster's VisualInstanceBody and VisualInstanceHead). Their shader splits the frame
        // between the two by its rows in the texture (_MinV.._MaxV), and the game sets those from the frame it
        // picked in its own texture. A frame served from our texture sits on other rows, so the split fell outside
        // it and the whole body drew as head, over a bed or a counter the character stands behind (2026-12-14).
        // After the game's own update, a renderer showing one of our frames gets that frame's rows.
        static readonly int MinV = Shader.PropertyToID("_MinV"), MaxV = Shader.PropertyToID("_MaxV");
        static readonly HashSet<IntPtr> ownTextures = new HashSet<IntPtr>();
        public static int RowsSet;

        static void FieldCharaPost(Last.Entity.Field.FieldCharaEntity __instance)
        {
            if (ownTextures.Count == 0 || __instance == null) return;
            try
            {
                SetRows(__instance.SpriteRenderer);
                SetRows(__instance.HeadSpriteRenderer);
            }
            catch (Exception ex) { Hooks.WarnOnce("art field rows", ex); }
        }

        static void SetRows(SpriteRenderer r)
        {
            if (r == null) return;
            var s = r.sprite;
            if (s == null) return;
            var tex = s.texture;
            if (tex == null || tex.height <= 0 || !ownTextures.Contains(tex.Pointer)) return;
            var m = r.sharedMaterial;
            if (m == null || !m.HasProperty(MinV)) return;
            var rect = s.textureRect;
            float lo = rect.y / tex.height, hi = (rect.y + rect.height) / tex.height;
            if (m.GetFloat(MinV) == lo && m.GetFloat(MaxV) == hi) return;
            m.SetFloat(MinV, lo);
            m.SetFloat(MaxV, hi);
            RowsSet++;
        }

        // Serve folder/art.json as the base layer from now on (null or no file: none). Returns a line for the log.
        public static string Load(string folder) => SetLayer("", folder);

        // A named set of art over the base and the layers set before it (null or no art.json: that layer off).
        public static string SetLayer(string name, string folder) => SetLayer(name, folder, null);

        public static string SetLayer(string name, string folder, Predicate<string> includeSprite)
            => SetLayer(name, folder, includeSprite, null);

        public static string SetLayer(string name, string folder, Predicate<string> includeSprite, Predicate<string> includeAtlas)
        {
            var clock = System.Diagnostics.Stopwatch.StartNew();
            var layer = new Layer
            {
                Name = name ?? "", Folder = folder,
                Sprites = new Dictionary<string, Entry>(StringComparer.OrdinalIgnoreCase),
                Atlases = new Dictionary<string, Dictionary<string, Entry>>(StringComparer.OrdinalIgnoreCase),
            };
            var path = folder == null ? null : Path.Combine(folder, "art.json");
            bool on = path != null && File.Exists(path);
            if (on)
            {
                try
                {
                    using var doc = JsonDocument.Parse(File.ReadAllText(path));
                    var root = doc.RootElement;
                    if (root.TryGetProperty("sprites", out var s))
                        foreach (var p in s.EnumerateObject())
                            if (includeSprite == null || includeSprite(p.Name))
                                layer.Sprites[p.Name] = Read(p.Value, folder);
                    if (root.TryGetProperty("keys", out var k))
                        foreach (var g in k.EnumerateObject())
                            foreach (var p in g.Value.EnumerateObject())
                            {
                                var addr = p.Value.GetString();
                                AddKey(g.Name, p.Name, addr);
                                if (layer.Sprites.TryGetValue(addr, out var en)) en.New = true;
                            }
                    var groups = ArtNewGroups.Parse(root);
                    if (groups.Count > 0)
                    {
                        // named and hooked now even while AddGroup waits for the path list (pendingGroups): the game's
                        // completion checks drain it (GroupCheckPre), CheckCompleteAsset alone is called too rarely
                        lock (gate) foreach (var g in groups) newGroupNames.Add(g.Name);
                        InstallGroupHooks();
                    }
                    foreach (var g in groups) AddGroup(g);
                    if (root.TryGetProperty("atlases", out var a))
                        foreach (var at in a.EnumerateObject())
                        {
                            if (includeAtlas != null && !includeAtlas(at.Name)) continue;
                            var m = new Dictionary<string, Entry>(StringComparer.Ordinal);
                            foreach (var p in at.Value.EnumerateObject()) m[p.Name] = Read(p.Value, folder);
                            layer.Atlases[at.Name] = m;
                        }
                }
                catch (Exception e)
                {
                    Kit.Warn($"{Tag} {path}: {e.Message}");
                    on = false;
                }
            }
            lock (gate)
            {
                int index = layers.FindIndex(l => l.Name == layer.Name);
                if (index >= 0) layers.RemoveAt(index);
                if (on) layers.Insert(index >= 0 ? index : layers.Count, layer);
            }
            return Merge(layer.Name, on ? folder : "off", clock);
        }

        // Serves what the layers hold now, less what another plugin's art claims (`changed`: the layer that changed,
        // null: only the claims did).
        static string Merge(string changed, string what, System.Diagnostics.Stopwatch clock)
        {
            lock (gate)
            {
                // later layers over earlier ones
                var old = sprites;
                var mergedSprites = new Dictionary<string, Entry>(StringComparer.OrdinalIgnoreCase);
                var mergedAtlases = new Dictionary<string, Dictionary<string, Entry>>(StringComparer.OrdinalIgnoreCase);
                foreach (var l in layers)
                {
                    foreach (var kv in l.Sprites) mergedSprites[kv.Key] = kv.Value;
                    foreach (var kv in l.Atlases)
                    {
                        if (!mergedAtlases.TryGetValue(kv.Key, out var m))
                            mergedAtlases[kv.Key] = m = new Dictionary<string, Entry>(StringComparer.Ordinal);
                        foreach (var f in kv.Value) m[f.Key] = f.Value;
                    }
                }
                ShareOut(mergedSprites, mergedAtlases);
                sprites = mergedSprites;
                atlases = mergedAtlases;
                groupAddresses.Clear();
                foreach (var addr in sprites.Keys)
                {
                    var g = Path.GetFileName(Path.GetDirectoryName(addr));   // .../BC_FF6_P001/Idle_00: the group's name
                    if (string.IsNullOrEmpty(g)) continue;
                    if (!groupAddresses.TryGetValue(g, out var list)) groupAddresses[g] = list = new List<string>();
                    list.Add(addr);
                }
                // textures no served entry uses any more go only when the base changes (a seed applied: no scene
                // showing them); a named layer switched mid-scene (a costume) keeps them, since what's on screen may
                // still draw the old sprite, and they're reused if that layer comes back.
                // ours: the sprites made so far that are still served
                if (changed == "")
                {
                    var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    foreach (var e in AllEntries()) { var file = Path.Combine(e.Folder ?? "", e.Png); used.Add(file); used.Add(CutKey(file, e.Rect)); }
                    foreach (var key in new List<string>(textures.Keys))
                        if (!used.Contains(key))
                        {
                            var texture = textures[key];
                            if (texture != null)
                            {
                                ownTextures.Remove(texture.Pointer);
                                UnityEngine.Object.Destroy(texture);
                            }
                            textures.Remove(key);
                        }
                }
                ours.Clear();
                foreach (var e in AllEntries())
                    if (e.Sprite != null && !e.Sprite.WasCollected && e.Sprite) ours.Add(e.Sprite.Pointer);
                Served = AtlasServed = 0;
                int replaced = 0, restored = 0, asked = 0;
                var dic = ResourceManager.Instance?.completeAssetDic;
                if (dic != null)
                {
                    // addresses no longer ours: the game's own asset back (or gone, and asked of the game again)
                    WatchImages(old);
                    foreach (var addr in old.Keys)
                    {
                        if (sprites.ContainsKey(addr) || !dic.ContainsKey(addr)) continue;
                        // not a sprite made here any more: the game loaded its own again, or another plugin's art is in
                        var cur = dic[addr];
                        if (cur != null && !made.Contains(cur.Pointer)) { originals.Remove(addr); continue; }
                        if (originals.TryGetValue(addr, out var orig) && orig != null) dic[addr] = orig;
                        else { dic.Remove(addr); reloading.Add(addr); }
                        originals.Remove(addr);
                        restored++;
                    }
                    reloading.RemoveWhere(a => sprites.ContainsKey(a));
                    asked = RequestOriginals(ResourceManager.Instance);
                    // addresses the game already holds, and preloaded entries the game
                    // may fetch from another cache without calling CheckCompleteAsset
                    foreach (var kv in sprites)
                    {
                        if (!dic.ContainsKey(kv.Key))
                        {
                            if (!kv.Value.Preload) continue;
                            var made = Make(kv.Key, kv.Value);
                            if (made != null) { dic[kv.Key] = made; replaced++; }
                            continue;
                        }
                        if (PutLoaded(dic, kv.Key, kv.Value)) replaced++;
                    }
                }
                var names = string.Join(", ", layers.ConvertAll(l => l.Name == "" ? "base" : l.Name));
                Last = $"{(changed == null ? "claims" : changed == "" ? "base" : changed)}: {what}; layers [{names}]: {sprites.Count} sprites, " +
                       $"{atlases.Count} atlases; {replaced} loaded assets replaced, {restored} restored ({asked} asked of the game again)" +
                       (leftOut == 0 ? "" : $"; {leftOut} left to {string.Join(", ", leftTo)}") + $"; {clock.ElapsedMilliseconds} ms";
                swapUntil = Time.realtimeSinceStartup + 20f;
            }
            SwapOnScreen(includeInactive: liveAtlas != null);
            RefreshUiImages();
            Kit.Info($"{Tag} {Last}");
            return Last;
        }

        // ArtClaims: this mod's art claims what it serves; an add-on's leaves out what a mod's claims
        static void ShareOut(Dictionary<string, Entry> addresses, Dictionary<string, Dictionary<string, Entry>> fieldAtlases)
        {
            leftOut = 0;
            leftTo.Clear();
            if (ArtClaims.Owner)
            {
                var claims = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (var a in addresses.Keys) claims.Add(ArtClaims.Of(a));
                foreach (var a in fieldAtlases.Keys) claims.Add(ArtClaims.OfAtlas(a));
                ArtClaims.Serve(claims);
            }
            claimsSeen = ArtClaims.Version;
            if (ArtClaims.Owner) return;
            foreach (var a in new List<string>(addresses.Keys))
                if (ArtClaims.By(ArtClaims.Of(a)) is string by) { addresses.Remove(a); leftOut++; leftTo.Add(by); }
            foreach (var a in new List<string>(fieldAtlases.Keys))
                if (ArtClaims.By(ArtClaims.OfAtlas(a)) is string by) { leftOut += fieldAtlases[a].Count; fieldAtlases.Remove(a); leftTo.Add(by); }
        }

        // an address the game holds: ours in its place (false: it was already, or it can't be made)
        static bool PutLoaded(Il2CppSystem.Collections.Generic.Dictionary<string, Il2CppSystem.Object> dic, string address, Entry e)
        {
            var spr = Make(address, e);
            if (spr == null) return false;
            var cur = dic[address];
            if (cur != null && cur.Pointer == spr.Pointer) return false;
            bool curOurs = cur != null && (ours.Contains(cur.Pointer) || made.Contains(cur.Pointer));
            if (!originals.ContainsKey(address) && !curOurs) { originals[address] = cur; NoteGame(cur, address); }
            dic[address] = spr;
            return true;
        }

        static readonly Dictionary<string, List<string>> groupAddresses = new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase);

        // The game goes through a group's keys: to load it, to see if it's loaded, and to read a character's battle frames
        // (InstantiateManager.LoadPlayerMotions), which never asks CheckCompleteAsset.
        static void GroupKeysPost(string groupName)
        {
            if (groupName == null || groupAddresses.Count == 0) return;
            try
            {
                lock (gate)
                {
                    if (!groupAddresses.TryGetValue(groupName, out var list)) return;
                    var dic = ResourceManager.Instance?.completeAssetDic;
                    if (dic == null) return;
                    foreach (var addr in list)
                        if (dic.ContainsKey(addr) && sprites.TryGetValue(addr, out var e) && PutLoaded(dic, addr, e)) Served++;
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art group keys", ex); }
        }

        // UI prefabs can keep a Sprite reference from before a seed is applied. The
        // ResourceManager dictionary alone cannot change those Image components.
        static void ImageEnablePost(UnityEngine.UI.Image __instance) => RefreshUiImage(__instance);

        static void RefreshUiImages()
        {
            try
            {
                foreach (var image in UnityEngine.Object.FindObjectsOfType<UnityEngine.UI.Image>())
                    RefreshUiImage(image);
            }
            catch (Exception ex) { Hooks.WarnOnce("art UI refresh", ex); }
        }

        static void RefreshUiImage(UnityEngine.UI.Image image)
        {
            try
            {
                var current = image?.sprite;
                var name = current?.name;
                if (string.IsNullOrEmpty(name) || !name.StartsWith("UI_Common_WindowFrame", StringComparison.OrdinalIgnoreCase)) return;
                lock (gate)
                {
                    var address = UiAddress + name;
                    bool changed = sprites.TryGetValue(address, out var entry);
                    Repeat(image, changed && entry.Tile);
                    if (changed)
                    {
                        var replacement = Make(address, entry);
                        if (replacement == null || current.Pointer == replacement.Pointer) return;
                        if (!made.Contains(current.Pointer) && !uiOriginals.ContainsKey(name)) uiOriginals[name] = current;
                        image.sprite = replacement;
                    }
                    else if (made.Contains(current.Pointer) && uiOriginals.TryGetValue(name, out var original) && original != null)
                        image.sprite = original;
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art UI image", ex); }
        }

        // a window's background repeats its picture (Entry.Tile), or is drawn the game's way again
        static void Repeat(UnityEngine.UI.Image image, bool tile)
        {
            if (tile)
            {
                if (image.type == UnityEngine.UI.Image.Type.Tiled) return;
                if (repeating.Count > 2000) repeating.Clear();       // images of menus long gone
                repeating[image.Pointer] = image.type;
                image.type = UnityEngine.UI.Image.Type.Tiled;
            }
            else if (repeating.Remove(image.Pointer, out var own) && image.type == UnityEngine.UI.Image.Type.Tiled) image.type = own;
        }

        static void NoteGame(Il2CppSystem.Object o, string address)
        {
            try { var s = o?.TryCast<Sprite>(); if (s != null) gameFor[s.Pointer] = address; } catch (Exception) { }
        }

        static void NoteAtlasFrame(Sprite sprite, SpriteAtlas atlas, string frame, Entry art = null, Sprite original = null)
        {
            if (sprite is null) return;
            if (atlasFrames.Count > 50000) atlasFrames.Clear();
            atlasFrames[sprite.Pointer] = (atlas, frame, art, original);
        }

        // UI Images showing a sprite made here for an address about to go: the game may empty them (GetAssetData while
        // the game's copy loads again), so they're put right once it's in (SwapOnScreen)
        static void WatchImages(Dictionary<string, Entry> old)
        {
            try
            {
                foreach (var image in UnityEngine.Object.FindObjectsOfType<UnityEngine.UI.Image>())
                {
                    var s = image?.sprite;
                    if (s != null && madeFor.TryGetValue(s.Pointer, out var addr) && old.ContainsKey(addr) && !sprites.ContainsKey(addr))
                        watched[image.Pointer] = (image, addr);
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art watch images", ex); }
        }

        // the addresses switched off with nothing to put back: the game loads its own again (by the path list's
        // group + key, as the game's own loaders ask); the count asked
        static int RequestOriginals(ResourceManager rm)
        {
            if (reloading.Count == 0 || rm == null) return 0;
            int n = 0;
            try
            {
                var data = Il2CppSystem.Asset.AssetBundlePathMatch.Instance?.originalData;
                if (data == null) return 0;
                foreach (var g in data)
                {
                    if (g.Value == null) continue;
                    foreach (var k in g.Value)
                    {
                        if (k.Value == null || !reloading.Contains(k.Value)) continue;
                        try { rm.RequestLoadAssetBundle<Sprite>(g.Key, k.Key, false); n++; }
                        catch (Exception e) { Hooks.WarnOnce("art reload " + k.Value, e); }
                    }
                }
            }
            catch (Exception e) { Hooks.WarnOnce("art reload", e); }
            return n;
        }

        // Call every frame (a layer's owner): for 20 s after a layer change, what's on screen is put right (SwapOnScreen)
        public static void Tick()
        {
            // a mod's art claimed or gave back something since: an add-on's art makes way, or takes it up again
            if (!ArtClaims.Owner && layers.Count > 0 && ArtClaims.Version != claimsSeen)
                Merge(null, "a mod's own art changed", System.Diagnostics.Stopwatch.StartNew());
            if (swapUntil < 0f) return;
            if (Time.realtimeSinceStartup > swapUntil) { swapUntil = -1f; lock (gate) watched.Clear(); return; }
            if (Time.frameCount % 15 == 0) SwapOnScreen();
        }

        // what a sprite on screen should be now: the game's for an address no longer served (once it's back in
        // completeAssetDic), ours for one served now, the game's atlas frame for a frame no longer served; null: keep it
        static Sprite Replacement(Sprite s)
        {
            if (s is null) return null;
            var p = s.Pointer;
            if (atlasFrames.TryGetValue(p, out var frame))
            {
                if (frame.Art == null && atlases.Count == 0) return null;
                var atlas = frame.Atlas;
                if (atlas is null || atlas.WasCollected || !atlas) return null;
                var frames = AtlasOf(atlas);
                if (frames != null && frames.TryGetValue(frame.Frame, out var art))
                    return art == frame.Art || liveAtlas == null ? null
                        : RenderAtlasFrame(atlas, frame.Frame, art, frame.Art == null ? s : frame.Original);
                if (frame.Art == null) return null;
                if (frame.Original is not null && !frame.Original.WasCollected && frame.Original) return frame.Original;
                var original = atlas.GetSprite(frame.Frame);
                if (original != null && liveAtlas != null)
                    NoteAtlasFrame(s, atlas, frame.Frame, frame.Art, original);
                return original;
            }
            if (madeFor.TryGetValue(p, out var addr))
            {
                if (sprites.TryGetValue(addr, out var e)) { var mine = Make(addr, e); return mine != null && mine.Pointer != p ? mine : null; }
                if (addr.IndexOf("Assets/", StringComparison.Ordinal) != 0) return null;   // an atlas frame's master sprite
                return GameSprite(addr, ResourceManager.Instance?.completeAssetDic);
            }
            if (gameFor.TryGetValue(p, out var addr2) && sprites.TryGetValue(addr2, out var e2)) return Make(addr2, e2);
            return null;
        }

        // Field animators keep the frames they loaded and assign them again on every pose change.
        static void SpriteRendererSetPre(ref Sprite __0)
        {
            if (__0 is null) return;
            try
            {
                lock (gate)
                {
                    var replacement = Replacement(__0);
                    if (replacement is null) return;
                    __0 = replacement;
                    correctedAssignments++;
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art sprite assignment", ex); }
        }

        // The renderer borrows the master sprite; only atlas callers receive a disposable copy.
        static Sprite RenderAtlasFrame(SpriteAtlas atlas, string frame, Entry art, Sprite original)
        {
            var replacement = Make(atlas.name + "/" + frame, art);
            NoteAtlasFrame(replacement, atlas, frame, art, original);
            return replacement;
        }

        static Sprite GameSprite(string addr, Il2CppSystem.Collections.Generic.Dictionary<string, Il2CppSystem.Object> dic)
        {
            if (dic == null || !dic.ContainsKey(addr)) return null;
            var cur = dic[addr]?.TryCast<Sprite>();
            if (cur == null || made.Contains(cur.Pointer)) return null;
            reloading.Remove(addr);
            gameFor[cur.Pointer] = addr;
            return cur;
        }

        static void SwapOnScreen(bool includeInactive = false)
        {
            var dic = ResourceManager.Instance?.completeAssetDic;
            if (dic == null) return;
            try
            {
                lock (gate)
                {
                    if (madeFor.Count == 0 && atlasFrames.Count == 0) return;
                    var images = includeInactive ? Resources.FindObjectsOfTypeAll<UnityEngine.UI.Image>()
                        : UnityEngine.Object.FindObjectsOfType<UnityEngine.UI.Image>();
                    foreach (var image in images)
                    {
                        var s = image.sprite;
                        var r = s == null && watched.TryGetValue(image.Pointer, out var w) ? GameSprite(w.Address, dic) : Replacement(s);
                        if (r != null && (!includeInactive || image.gameObject.scene.IsValid())) { image.sprite = r; Swapped++; }
                    }
                    var renderers = includeInactive ? Resources.FindObjectsOfTypeAll<SpriteRenderer>()
                        : UnityEngine.Object.FindObjectsOfType<SpriteRenderer>();
                    foreach (var sr in renderers)
                    {
                        var r = Replacement(sr.sprite);
                        if (r != null && (!includeInactive || sr.gameObject.scene.IsValid())) { sr.sprite = r; Swapped++; }
                    }
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art swap on screen", ex); }
        }

        // harness: what's on screen now (UI Images and SpriteRenderers: made here / atlas copies / empty)
        public static string DescribeScreen()
        {
            int images = 0, imagesOurs = 0, empty = 0, renderers = 0, renderersOurs = 0, copied = 0;
            var emptyNames = new List<string>();
            lock (gate)
            {
                foreach (var image in UnityEngine.Object.FindObjectsOfType<UnityEngine.UI.Image>())
                {
                    if (!image.isActiveAndEnabled) continue;
                    images++;
                    var s = image.sprite;
                    if (s == null) { empty++; if (emptyNames.Count < 8 && watched.ContainsKey(image.Pointer)) emptyNames.Add(image.gameObject.name); }
                    else if (madeFor.ContainsKey(s.Pointer)) imagesOurs++;
                }
                foreach (var sr in UnityEngine.Object.FindObjectsOfType<SpriteRenderer>())
                {
                    if (!sr.isVisible && !sr.enabled) continue;
                    renderers++;
                    var s = sr.sprite;
                    if (s == null) continue;
                    if (atlasFrames.TryGetValue(s.Pointer, out var frame) && frame.Art != null) copied++;
                    else if (madeFor.ContainsKey(s.Pointer)) renderersOurs++;
                }
                return $"screen: {images} images ({imagesOurs} made here, {empty} empty; watched empty [{string.Join(", ", emptyNames)}]), " +
                       $"{renderers} sprite renderers ({renderersOurs} made here, {copied} atlas copies); {reloading.Count} addresses loading again, " +
                       $"{watched.Count} images watched, {Swapped} swapped, {correctedAssignments} assignments corrected, swapping {(swapUntil > 0 ? "on" : "off")}";
            }
        }

        static IEnumerable<Entry> AllEntries()
        {
            foreach (var e in sprites.Values) yield return e;
            foreach (var m in atlases.Values) foreach (var e in m.Values) yield return e;
        }

        // a key the game's AssetBundlePathMatch doesn't have (group + key -> address), as Magicite adds its own
        static readonly HashSet<string> added = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static readonly List<(string Group, string Key, string Address)> pending = new List<(string, string, string)>();
        static void AddKey(string group, string key, string address)
        {
            if (!added.Add(group + "/" + key)) return;
            try
            {
                var data = Il2CppSystem.Asset.AssetBundlePathMatch.Instance?.originalData;
                if (data == null)
                {
                    // the game hasn't read its path list yet (a seed applied very early): again on the next check
                    added.Remove(group + "/" + key);
                    lock (gate) pending.Add((group, key, address));
                    return;
                }
                if (!data.ContainsKey(group)) data.Add(group, new Il2CppSystem.Collections.Generic.Dictionary<string, string>());
                var g = data[group];
                if (g.ContainsKey(key)) g[key] = address;
                else g.Add(key, address);
            }
            catch (Exception e) { added.Remove(group + "/" + key); Hooks.WarnOnce("art keys", e); }
        }

        // a new group (ArtNewGroups): its keys from `like`'s, its atlas address answered in CheckCompletePost
        static readonly Dictionary<string, (string Like, string Atlas, string LikeGroup, string LikeKey)> newAtlases =
            new Dictionary<string, (string, string, string, string)>(StringComparer.OrdinalIgnoreCase);
        // a new group's atlas waiting for like's: since when (asked for like's after ~5 s, a warning after ~15 s)
        static readonly Dictionary<string, DateTime> waitingSince = new Dictionary<string, DateTime>(StringComparer.OrdinalIgnoreCase);
        static readonly HashSet<string> askedFor = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static readonly HashSet<string> warnedFor = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static readonly List<ArtNewGroups.Group> pendingGroups = new List<ArtNewGroups.Group>();
        static readonly Dictionary<string, ColorGrade> grades = new Dictionary<string, ColorGrade>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<string, Dictionary<string, ArtNewGroups.Pieces>> pieced =
            new Dictionary<string, Dictionary<string, ArtNewGroups.Pieces>>(StringComparer.OrdinalIgnoreCase);
        static readonly Dictionary<string, Sprite> repainted = new Dictionary<string, Sprite>(StringComparer.Ordinal);
        static readonly HashSet<string> madeGroups = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static void AddGroup(ArtNewGroups.Group g)
        {
            try
            {
                var data = Il2CppSystem.Asset.AssetBundlePathMatch.Instance?.originalData;
                if (data == null) { lock (gate) pendingGroups.Add(g); return; }   // the path list isn't read yet
                if (!data.ContainsKey(g.Like)) { Kit.Warn($"{Tag} new group {g.Name}: no group {g.Like} to copy"); return; }
                var likeKeys = new Dictionary<string, string>(StringComparer.Ordinal);
                foreach (var kv in data[g.Like]) likeKeys[kv.Key] = kv.Value;
                var plan = ArtNewGroups.Keys(g, likeKeys);
                if (plan == null) { Kit.Warn($"{Tag} new group {g.Name}: {g.Like} has no atlas key"); return; }
                foreach (var kv in plan.Keys) AddKey(g.Name, kv.Key, kv.Value);
                lock (gate)
                {
                    newAtlases[plan.NewAtlasAddress] = (plan.LikeAtlasAddress, g.Atlas, g.Like, g.Like.ToUpperInvariant());
                    newGroupNames.Add(g.Name);
                    if (g.Grade != null) grades[g.Atlas] = g.Grade; else grades.Remove(g.Atlas);
                    if (g.Frames.Count > 0) pieced[g.Atlas] = g.Frames; else pieced.Remove(g.Atlas);
                }
                InstallGroupHooks();
            }
            catch (Exception e) { Hooks.WarnOnce("art new group " + g.Name, e); }
        }

        // A new group's atlas has to be in completeAssetDic BEFORE a room asks for it (2026-11-26, decompiled in
        // a mod's decomp notes and Ghidra patterns). The field loads an NPC group through
        // MapManager.LoadCharaEntityAnimationStructure -> FieldCharacterLoader: RequestLoadAssetBundle<object>(group, key)
        // -> LoadAssetBundle<object>(address), which asks Addressables for any address not already in completeAssetDic
        // (the new atlas address is in no bundle), and the load is "done" once ResourceManager.CheckLoadAssetCompleted
        // (group, key) / CheckGroupLoadAssetCompleted(group) find the address in completeAssetDic: both look there
        // directly, never through CheckCompleteAsset (the only method hooked before), so NewAtlas was never asked and a
        // room placing a new group never finished loading (2026-11-25).
        // So: `like`'s atlas is requested as soon as the game can load (Addressables up) and the renamed copy goes into
        // completeAssetDic once it's there (EnsureNewAtlases: from every asset check and from the two completion checks,
        // hooked here); unloading a new group (DestroyGroupAsset) is skipped, and so is destroying the copy's address
        // (DestroyAssetData), so the copy outlives room changes and unloading a new group never takes `like`'s atlas away
        // from `like`'s own NPCs. These hooks go in only once some layer has a new group (no cost for other mods).
        static readonly HashSet<string> newGroupNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static bool groupHooks;
        static int unmade = -1;                // new atlases not in completeAssetDic yet (-1: not counted since a change)
        static readonly HashSet<string> likeAsked = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        static void InstallGroupHooks()
        {
            lock (gate)
            {
                unmade = -1;
                if (groupHooks || harmony == null) return;
                groupHooks = true;
            }
            var rm = typeof(ResourceManager);
            Hooks.Patch(harmony, rm, "CheckLoadAssetCompleted", typeof(ArtSwap), prefix: nameof(GroupCheckPre), args: new[] { typeof(string), typeof(string) });
            Hooks.Patch(harmony, rm, "CheckGroupLoadAssetCompleted", typeof(ArtSwap), prefix: nameof(GroupCheckPre), args: new[] { typeof(string) });
            Hooks.Patch(harmony, rm, "DestroyGroupAsset", typeof(ArtSwap), prefix: nameof(DestroyGroupPre));
            Hooks.Patch(harmony, rm, "DestroyAssetData", typeof(ArtSwap), prefix: nameof(DestroyDataPre), args: new[] { typeof(string) });
            Kit.Info($"{Tag} new groups: load checks hooked ({newGroupNames.Count} groups)");
        }

        // the game checks a group (or one of its keys): a new group's atlas copy first, if `like`'s atlas is in
        static void GroupCheckPre(ResourceManager __instance, string groupName)
        {
            try
            {
                if (groupName == null || !Hooks.IsA<ResourceManager>(__instance)) return;
                DrainPending();
                bool ours;
                lock (gate) ours = newGroupNames.Contains(groupName);
                if (ours || unmade != 0) EnsureNewAtlases(__instance, force: ours);
            }
            catch (Exception e) { Hooks.WarnOnce("art new group check", e); }
        }

        // keys and new groups that waited for AssetBundlePathMatch's path list (read after the plugins load)
        static void DrainPending()
        {
            if (pending.Count > 0)
            {
                List<(string, string, string)> again;
                lock (gate) { again = new List<(string, string, string)>(pending); pending.Clear(); }
                foreach (var (g, k, a) in again) AddKey(g, k, a);
            }
            if (pendingGroups.Count > 0)
            {
                List<ArtNewGroups.Group> again;
                lock (gate) { again = new List<ArtNewGroups.Group>(pendingGroups); pendingGroups.Clear(); }
                foreach (var g in again) AddGroup(g);
            }
        }

        // unloading a new group would release `like`'s atlas under `like`'s own NPCs and drop the copy: kept instead
        static bool DestroyGroupPre(string groupName)
        {
            if (groupName == null) return true;
            lock (gate) return !newGroupNames.Contains(groupName);
        }

        static bool DestroyDataPre(string addressName)
        {
            if (addressName == null) return true;
            lock (gate) return !newAtlases.ContainsKey(addressName);
        }

        // every new atlas not in completeAssetDic yet: `like`'s requested at once (Addressables up), the copy made once
        // it has loaded (NewAtlas)
        static void EnsureNewAtlases(ResourceManager rm, bool force = false)
        {
            if (unmade == 0 && !force) return;
            var dic = rm.completeAssetDic;
            if (dic == null) return;
            List<KeyValuePair<string, (string Like, string Atlas, string LikeGroup, string LikeKey)>> todo;
            lock (gate) todo = new List<KeyValuePair<string, (string, string, string, string)>>(newAtlases);
            int left = 0;
            foreach (var kv in todo)
            {
                if (dic.ContainsKey(kv.Key) && dic[kv.Key] != null) continue;
                left++;
                if ((!dic.ContainsKey(kv.Value.Like) || dic[kv.Value.Like] == null) && rm.IsInitAddresable && likeAsked.Add(kv.Key))
                {
                    try
                    {
                        rm.RequestLoadAssetBundle<SpriteAtlas>(kv.Value.LikeGroup, kv.Value.LikeKey, false);
                        Kit.Info($"{Tag} new group atlas {kv.Value.Atlas}: asked for {kv.Value.LikeGroup}/{kv.Value.LikeKey} ahead of any room");
                    }
                    catch (Exception e) { Hooks.WarnOnce("art new group preload " + kv.Value.Atlas, e); }
                }
                bool r = false;
                NewAtlas(kv.Key, rm, ref r);
                if (r) { left--; likeAsked.Remove(kv.Key); }
            }
            unmade = left;
        }

        // the game checks a new group's atlas address: a copy of `like`'s atlas named as the group's, once `like`'s is
        // loaded (the group's keys include `like`'s atlas, so loading the group loads it); false until then
        static bool NewAtlas(string addressName, ResourceManager rm, ref bool result)
        {
            (string Like, string Atlas, string LikeGroup, string LikeKey) na;
            lock (gate) if (!newAtlases.TryGetValue(addressName, out na)) return false;
            var dic = rm.completeAssetDic;
            if (dic == null) return true;
            if (dic.ContainsKey(addressName) && dic[addressName] != null) { result = true; return true; }
            if (!dic.ContainsKey(na.Like) || dic[na.Like] == null)
            {
                // like's atlas not loaded yet: after ~5 s ask for it ourselves (as ArtHarness's `atlas` does), after
                // ~15 s say so once (the group's NPC would otherwise wait unseen)
                var now = DateTime.UtcNow;
                if (!waitingSince.TryGetValue(addressName, out var since)) waitingSince[addressName] = since = now;
                var waited = (now - since).TotalSeconds;
                if (waited > 5 && askedFor.Add(addressName))
                {
                    try { rm.RequestLoadAssetBundle<SpriteAtlas>(na.LikeGroup, na.LikeKey, false); }
                    catch (Exception e) { Hooks.WarnOnce("art new group load " + na.Atlas, e); }
                    Kit.Info($"{Tag} new group atlas {na.Atlas}: asked for {na.LikeGroup}/{na.LikeKey} after {waited:0.0} s");
                }
                if (waited > 15 && warnedFor.Add(addressName))
                    Kit.Warn($"{Tag} new group {na.Atlas}: like's atlas {na.Like} never loaded ({waited:0} s)");
                result = false;
                return true;
            }
            var src = dic[na.Like].TryCast<SpriteAtlas>();
            if (src == null) { Hooks.WarnOnce("art new group " + na.Atlas, new InvalidCastException(na.Like + " isn't a SpriteAtlas")); return true; }
            var copy = UnityEngine.Object.Instantiate(src);
            copy.name = na.Atlas;
            copy.hideFlags = HideFlags.DontUnloadUnusedAsset;
            dic[addressName] = copy;
            result = true;
            if (madeGroups.Add(addressName))
                Kit.Info($"{Tag} new group atlas {na.Atlas}: a copy of {na.Like}" +
                         (waitingSince.TryGetValue(addressName, out var t0) ? $" (after {(DateTime.UtcNow - t0).TotalSeconds:0.0} s)" : ""));
            return true;
        }

        public static bool Serves(string address) { lock (gate) return sprites.ContainsKey(address); }
        public static int Count { get { lock (gate) return sprites.Count + atlases.Count; } }

        static Entry Read(JsonElement e, string folder)
        {
            var r = e.GetProperty("rect");
            float x = r[0].GetSingle(), y = r[1].GetSingle(), w = r[2].GetSingle(), h = r[3].GetSingle();
            var pv = e.TryGetProperty("pivot", out var p) ? new Vector2(p[0].GetSingle(), p[1].GetSingle()) : new Vector2(0.5f, 0f);
            var en = new Entry { Folder = folder, Png = e.GetProperty("png").GetString(), Rect = new Rect(x, y, w, h), Pivot = pv };
            if (e.TryGetProperty("ppu", out var u)) en.Ppu = u.GetSingle();
            if (e.TryGetProperty("preload", out var pl) && pl.ValueKind == JsonValueKind.True) en.Preload = true;
            en.Tile = e.TryGetProperty("tile", out var ti) && ti.ValueKind == JsonValueKind.True;
            if (e.TryGetProperty("border", out var b)) en.Border = new Vector4(b[0].GetSingle(), b[1].GetSingle(), b[2].GetSingle(), b[3].GetSingle());
            return en;
        }

        static string CutKey(string file, Rect r) => $"{file}#{r.x},{r.y},{r.width},{r.height}";

        // a sheet's part as a texture of its own (a sprite the game asks for by address)
        static Texture2D OwnTexture(Texture2D sheet, string key, Rect r)
        {
            if (textures.TryGetValue(key, out var tex) && tex != null) return tex;
            int w = (int)r.width, h = (int)r.height;
            tex = new Texture2D(w, h, TextureFormat.RGBA32, false)
                { filterMode = FilterMode.Point, wrapMode = TextureWrapMode.Clamp, name = sheet.name, hideFlags = HideFlags.HideAndDontSave };
            tex.SetPixels(sheet.GetPixels((int)r.x, (int)r.y, w, h));
            tex.Apply(false, false);
            textures[key] = tex;
            ownTextures.Add(tex.Pointer);
            return tex;
        }

        // the entry's Sprite (its PNG loaded once); null if the file can't be read
        static Sprite Make(string name, Entry e)
        {
            if (e.Sprite != null && !e.Sprite.WasCollected && e.Sprite) return e.Sprite;   // (Unity's alive check: the game may destroy assets it unloads)
            try
            {
                var file = Path.Combine(e.Folder ?? "", e.Png);
                if (!textures.TryGetValue(file, out var tex) || tex == null)
                {
                    var bytes = File.ReadAllBytes(file);
                    tex = new Texture2D(2, 2, TextureFormat.RGBA32, false) { filterMode = FilterMode.Point, wrapMode = TextureWrapMode.Clamp, name = e.Png };
                    if (!ImageConversion.LoadImage(tex, bytes)) throw new InvalidDataException("not a PNG");
                    tex.filterMode = FilterMode.Point;
                    tex.hideFlags = HideFlags.HideAndDontSave;
                    textures[file] = tex;
                    ownTextures.Add(tex.Pointer);
                }
                // top-down rect in the file -> Unity's bottom-up
                var r = new Rect(e.Rect.x, tex.height - e.Rect.y - e.Rect.height, e.Rect.width, e.Rect.height);
                if ((r.width < tex.width || r.height < tex.height) && name.StartsWith("Assets/", StringComparison.OrdinalIgnoreCase))
                {
                    tex = OwnTexture(tex, CutKey(file, e.Rect), r);
                    r = new Rect(0, 0, tex.width, tex.height);
                }
                var spr = Sprite.Create(tex, r, e.Pivot, e.Ppu, 0, SpriteMeshType.FullRect, e.Border);
                spr.name = Path.GetFileName(name);
                spr.hideFlags = HideFlags.HideAndDontSave;
                e.Sprite = spr;
                ours.Add(spr.Pointer);
                made.Add(spr.Pointer);
                madeFor[spr.Pointer] = name;
                return spr;
            }
            catch (Exception ex)
            {
                Hooks.WarnOnce("art " + e.Png, ex);
                return null;
            }
        }

        // after Magicite's own postfix on the same method (Hooks.Patch's HarmonyMethod reads this attribute):
        // where both could serve an address, ArtSwap's (the seed's) is the one the game gets
        [HarmonyPriority(Priority.Last)]
        static void CheckCompletePost(string addressName, ResourceManager __instance, ref bool __result)
        {
            try
            {
                if (addressName == null || !Hooks.IsA<ResourceManager>(__instance)) return;
                DrainPending();
                if (newAtlases.Count > 0 && unmade != 0) EnsureNewAtlases(__instance);
                if (newAtlases.Count > 0 && NewAtlas(addressName, __instance, ref __result)) return;
                lock (gate)
                {
                    if (!sprites.TryGetValue(addressName, out var e)) return;
                    var dic = __instance.completeAssetDic;
                    if (dic == null) return;
                    if (dic.ContainsKey(addressName))
                    {
                        var cur = dic[addressName];
                        if (cur != null && ours.Contains(cur.Pointer)) { __result = true; return; }
                        var spr = Make(addressName, e);
                        if (spr == null) return;
                        if (!originals.ContainsKey(addressName)) { originals[addressName] = cur; NoteGame(cur, addressName); }
                        dic[addressName] = spr;
                    }
                    else
                    {
                        if (!__result && !e.New) return;   // still loading: ours goes in once the game has its own
                        var spr = Make(addressName, e);
                        if (spr == null) return;
                        dic[addressName] = spr;
                    }
                    __result = true;
                    Served++;
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art CheckCompleteAsset", ex); }
        }

        static Dictionary<string, Entry> AtlasOf(SpriteAtlas atlas)
        {
            if (atlas == null || atlas.Pointer == IntPtr.Zero || atlases.Count == 0) return null;
            var n = atlas.name;
            return n != null && atlases.TryGetValue(n, out var m) ? m : null;
        }

        // a frame of the game's in a new group's colors, or put together anew from its parts (null: neither)
        static Sprite Repainted(SpriteAtlas atlas, string frame, Sprite game)
        {
            if (grades.Count + pieced.Count == 0 || game == null || atlas == null) return null;
            var name = atlas.name;
            if (name == null) return null;
            grades.TryGetValue(name, out var grade);
            ArtNewGroups.Pieces parts = null;
            if (pieced.TryGetValue(name, out var frames)) frames.TryGetValue(frame, out parts);
            if (grade == null && parts == null) return null;
            var key = name + "/" + frame;
            if (!repainted.TryGetValue(key, out var made) || made == null)
            {
                var px = SpritePixels.Read(game, out int w, out int h);
                int left = 0;
                if (parts != null)
                {
                    px = parts.Assemble(px, w, h);
                    left = (parts.Width - w) / 2;               // (it stands in the middle of its cells, as the game's does)
                    (w, h) = (parts.Width, parts.Height);
                }
                // The atlas can pack a blank frame into a zero-area rectangle. Keep that frame
                // unless assembly supplied pixels of its own.
                if (w == 0 || h == 0) return null;
                grade?.Apply(px);
                repainted[key] = made = SpritePixels.Make(game, px, w, h, key, left);
                made.name = frame;
            }
            AtlasServed++;
            return UnityEngine.Object.Instantiate(made);
        }

        static bool GetSpritePre(SpriteAtlas __instance, string name, ref Sprite __result, out bool __state)
        {
            __state = false;
            try
            {
                lock (gate)
                {
                    var m = AtlasOf(__instance);
                    if (m == null || name == null) return true;
                    if (!m.TryGetValue(name, out var e)) return true;    // a frame we don't have: the game's own
                    var spr = Make(__instance.name + "/" + name, e);
                    if (spr == null) return true;
                    __result = UnityEngine.Object.Instantiate(spr);
                    NoteAtlasFrame(__result, __instance, name, e);
                    __state = true;
                    AtlasServed++;
                    return false;
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art GetSprite", ex); return true; }
        }

        static void GetSpritePost(SpriteAtlas __instance, string name, ref Sprite __result, bool __state)
        {
            try
            {
                if (__state || name == null || __result == null) return;
                lock (gate) __result = Repainted(__instance, name, __result) ?? __result;
                if (liveAtlas == null || !liveAtlas(__instance.name ?? "")) return;
                lock (gate) NoteAtlasFrame(__result, __instance, name);
            }
            catch (Exception ex) { Hooks.WarnOnce("art track atlas frame", ex); }
        }

        // Keep the atlas's own count and order. Art packs often omit blank poses; changing spriteCount to
        // the number of replacement frames made field loaders allocate too few slots and hang in ChangeMap.
        static void GetSpritesPost(SpriteAtlas __instance, Il2CppReferenceArray<Sprite> sprites, int __result)
        {
            try
            {
                lock (gate)
                {
                    var m = AtlasOf(__instance);
                    if (sprites == null) return;
                    bool live = liveAtlas?.Invoke(__instance.name ?? "") == true;
                    if (m == null && !live && grades.Count + pieced.Count == 0) return;
                    int changed = 0;
                    for (int i = 0; i < Math.Min(__result, sprites.Length); i++)
                    {
                        var original = sprites[i];
                        var name = original?.name;
                        if (name == null) continue;
                        if (name.EndsWith("(Clone)", StringComparison.Ordinal))
                            name = name.Substring(0, name.Length - "(Clone)".Length);
                        if (live) NoteAtlasFrame(original, __instance, name);
                        if (m == null || !m.TryGetValue(name, out var entry))
                        {
                            sprites[i] = Repainted(__instance, name, original) ?? original;
                            continue;
                        }
                        var spr = Make(__instance.name + "/" + name, entry);
                        if (spr == null) continue;
                        var copy = UnityEngine.Object.Instantiate(spr);
                        NoteAtlasFrame(copy, __instance, name, entry, live ? original : null);
                        sprites[i] = copy;
                        changed++;
                    }
                    AtlasServed += changed;
                }
            }
            catch (Exception ex) { Hooks.WarnOnce("art GetSprites", ex); }
        }
    }
}
