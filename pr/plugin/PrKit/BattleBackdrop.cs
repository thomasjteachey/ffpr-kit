using System;
using Last.Battle;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // A mod's own version of one battle background picture, shown in place of the game's: a battle prefab holds its
    // background sprite directly (BattleBackgroundController's SpriteRenderer), so a Magicite file under the
    // picture's name never reaches it. When the running battle's background sprite is `Name`, Show gives that renderer
    // a readable copy made from the mod's pixels (the same size, rect, pivot and pixels per unit, so the game's
    // placement and scrolling stay), which the mod may repaint during the battle (Paint); Restore (at the battle's end,
    // or when the mod turns it off) puts the game's own sprite back. Used for a picture drawn into a battle's backdrop,
    // e.g. a final battle whose boss is part of the background.
    public sealed class BattleBackdrop
    {
        public readonly string Name;
        public string Note = "no battle checked";
        public Texture2D Texture { get; private set; }   // the shown copy (readable), null when the game's own shows
        public bool Decided { get; private set; }         // this battle's background checked (Restore starts over)
        public int W, H;                                  // the game's texture size (rows of Paint's pixels)
        SpriteRenderer renderer;
        Sprite original, made;

        public BattleBackdrop(string name) { Name = name; }

        public bool Showing => Texture != null && renderer != null && renderer.sprite == made;

        // Each frame of a battle until Decided: true while the mod's picture shows. make(w, h): the picture as top-down
        // RGBA of the game's texture size (null: none, the game's own stays).
        public bool Show(Func<int, int, byte[]> make)
        {
            if (Showing) return true;
            if (Decided) return false;
            try
            {
                var bg = Object.FindObjectOfType<BattleBackgroundController>();
                var r = bg?.GetSpriteObj()?.GetComponentInChildren<SpriteRenderer>(true);
                var sprite = r?.sprite;
                if (sprite == null) return false;                     // not built yet: next frame
                Decided = true;
                if (!string.Equals(sprite.name, Name, StringComparison.OrdinalIgnoreCase))
                {
                    Note = $"background {sprite.name}, not {Name}";
                    return false;
                }
                var src = sprite.texture;
                var rect = sprite.rect;
                if (src == null) { Note = $"{Name}: no texture"; return false; }
                W = src.width; H = src.height;
                var rgba = make(W, H);
                if (rgba == null) { Note = $"{Name}: no picture of the mod's ({W}x{H})"; return false; }
                if (rgba.Length != W * H * 4)
                {
                    // e.g. another mod already put a picture of its own under this name
                    Note = $"{Name}: the game's picture is {W}x{H}, the mod's isn't";
                    return false;
                }
                var tex = new Texture2D(W, H, TextureFormat.RGBA32, false)
                { filterMode = src.filterMode, wrapMode = src.wrapMode, name = Name };
                tex.SetPixels32(Rows(rgba, W, H));
                tex.Apply(false, false);
                tex.hideFlags = HideFlags.HideAndDontSave;
                made = Sprite.Create(tex, rect, new Vector2(sprite.pivot.x / rect.width, sprite.pivot.y / rect.height),
                    sprite.pixelsPerUnit, 0, SpriteMeshType.FullRect);
                made.name = sprite.name;
                made.hideFlags = HideFlags.HideAndDontSave;
                renderer = r;
                original = sprite;
                Texture = tex;
                r.sprite = made;
                Note = $"{Name}: the mod's picture shows ({W}x{H}, rect {rect.width}x{rect.height})";
                return true;
            }
            catch (Exception e)
            {
                Decided = true;
                Note = $"{Name}: error {e.Message}";
                Kit.Warn("[backdrop] " + Note);
                Restore();
                return false;
            }
        }

        // Pixels of the shown copy repainted: rgba top-down, x0..x0+w, y0..y0+h (top-down rows) of the picture.
        public void Paint(byte[] rgba, int x0, int y0, int w, int h)
        {
            if (Texture == null) return;
            var px = Texture.GetPixels32();
            for (int y = 0; y < h; y++)
                for (int x = 0; x < w; x++)
                {
                    int k = 4 * (y * w + x);
                    if (rgba[k + 3] == 0) continue;
                    px[(H - 1 - (y0 + y)) * W + x0 + x] = new Color32(rgba[k], rgba[k + 1], rgba[k + 2], 255);
                }
            Texture.SetPixels32(px);
            Texture.Apply(false, false);
        }

        // The game's own sprite back (the battle ended, or the mod's picture turned off); the next Show checks again.
        public void Restore()
        {
            try
            {
                if (renderer != null && original != null && renderer.sprite == made) renderer.sprite = original;
                if (made != null) Object.Destroy(made);
                if (Texture != null) Object.Destroy(Texture);
            }
            catch (Exception) { }
            renderer = null;
            original = made = null;
            Texture = null;
            Decided = false;
        }

        // top-down RGBA -> the texture's bottom-up Color32 rows
        static Color32[] Rows(byte[] rgba, int w, int h)
        {
            var px = new Color32[w * h];
            for (int y = 0; y < h; y++)
            {
                int row = (h - 1 - y) * w, k = 4 * y * w;
                for (int x = 0; x < w; x++, k += 4)
                    px[row + x] = new Color32(rgba[k], rgba[k + 1], rgba[k + 2], rgba[k + 3]);
            }
            return px;
        }
    }
}
