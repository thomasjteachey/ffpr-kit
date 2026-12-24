using UnityEngine;

namespace PrKit
{
    // One of the game's sprites as pixels, and a sprite made from pixels that stands where the game's does. The game's
    // sheets aren't readable, so they are drawn to a target and read back (BattleBackdropTextures.Pixels).
    public static class SpritePixels
    {
        // RGBA rows from the bottom, of the part of its sheet the sprite shows
        public static byte[] Read(Sprite game, out int width, out int height)
        {
            var sheet = game.texture;
            var r = game.packed ? game.textureRect : game.rect;     // in an atlas, `rect` is the place on the lost original
            width = (int)r.width;
            height = (int)r.height;
            var all = BattleBackdropTextures.Pixels(sheet);
            var raw = new byte[4 * width * height];
            for (int y = 0; y < height; y++)
                for (int x = 0; x < width; x++)
                {
                    var p = all[((int)r.y + y) * sheet.width + (int)r.x + x];
                    int at = 4 * (y * width + x);
                    raw[at] = p.r; raw[at + 1] = p.g; raw[at + 2] = p.b; raw[at + 3] = p.a;
                }
            return raw;
        }

        // `left` and `bottom`: the pixels added on those sides, so that the game's part keeps its place
        public static Sprite Make(Sprite game, byte[] rgba, int width, int height, string name, int left = 0, int bottom = 0)
        {
            var px = new Color32[width * height];
            for (int i = 0; i < px.Length; i++) px[i] = new Color32(rgba[4 * i], rgba[4 * i + 1], rgba[4 * i + 2], rgba[4 * i + 3]);
            var tex = new Texture2D(width, height, TextureFormat.RGBA32, false)
            { name = name, filterMode = game.texture.filterMode, wrapMode = TextureWrapMode.Clamp, hideFlags = HideFlags.HideAndDontSave };
            tex.SetPixels32(px);
            tex.Apply(false, false);
            var pivot = game.pivot;
            var sprite = Sprite.Create(tex, new Rect(0, 0, width, height),
                new Vector2((pivot.x + left) / width, (pivot.y + bottom) / height), game.pixelsPerUnit);
            sprite.name = game.name;
            sprite.hideFlags = HideFlags.HideAndDontSave;
            return sprite;
        }
    }
}
