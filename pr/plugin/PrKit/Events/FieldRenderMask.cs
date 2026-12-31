using System;
using System.Collections.Generic;
using UnityEngine;

namespace PrKit.Events
{
    // Sprite looks hidden on the field camera before it draws a frame (Camera.onPreCull), for a look that has to be
    // gone on the first frame a map draws, before any update reaches it (the party on a start map whose event hides
    // it at once; an NPC stand-in that a picture replaces). Each feature owns one mask and arms it only while it may
    // have something to hide: the one shared callback is registered with Unity while some mask is armed, and taken
    // off when none is, so an idle feature costs nothing per camera.
    // A hidden look gets SpriteRenderer.forceRenderingOff (the game's animation can re-enable a renderer, not that)
    // and is remembered, so Restore gives back exactly the looks this mask changed.
    //   var mask = new FieldRenderMask(m => { foreach (var look in Looks()) m.Hide(look); });
    //   mask.Armed = true;  ...  mask.Restore(); mask.Armed = false;
    public sealed class FieldRenderMask
    {
        static readonly List<FieldRenderMask> armed = new List<FieldRenderMask>();
        static Camera.CameraCallback callback;

        readonly Action<FieldRenderMask> beforeDraw;
        readonly HashSet<SpriteRenderer> looks = new HashSet<SpriteRenderer>();
        readonly Dictionary<Camera, int> blank = new Dictionary<Camera, int>();     // cameras that draw nothing -> what they draw
        static Camera drawing;

        // beforeDraw: run before the field camera draws each frame while armed; it calls Hide for what must not show
        public FieldRenderMask(Action<FieldRenderMask> beforeDraw) => this.beforeDraw = beforeDraw;

        public int Count => looks.Count;
        public static bool Registered => callback != null;

        public bool Armed
        {
            get => armed.Contains(this);
            set
            {
                if (value == armed.Contains(this)) return;
                if (value) armed.Add(this); else armed.Remove(this);
                Sync();
            }
        }

        // hides a look; false when it was already off (this mask's or someone else's)
        public bool Hide(SpriteRenderer look)
        {
            if (look == null || look.forceRenderingOff) return false;
            look.forceRenderingOff = true;
            looks.Add(look);
            return true;
        }

        // hides every sprite look under an object (inactive ones too); how many it hid
        public int HideAll(Component root)
        {
            int n = 0;
            if (root == null) return 0;
            foreach (var look in root.GetComponentsInChildren<SpriteRenderer>(true))
                if (Hide(look)) n++;
            return n;
        }

        // beforeDraw only: the camera about to draw draws nothing at all (a map nobody may see yet), until Restore
        public void Blank()
        {
            if (drawing == null || drawing.cullingMask == 0) return;
            blank[drawing] = drawing.cullingMask;
            drawing.cullingMask = 0;
        }

        // shows again every look this mask hid
        public void Restore()
        {
            foreach (var (camera, layers) in blank)
                try { if (camera != null) camera.cullingMask = layers; } catch (Exception) { }
            blank.Clear();
            foreach (var look in looks)
                try { if (look != null) look.forceRenderingOff = false; } catch (Exception) { }
            looks.Clear();
        }

        static void BeforeRender(Camera camera)
        {
            if (camera == null || !camera.name.StartsWith("CameraTileMap", StringComparison.Ordinal)) return;
            drawing = camera;
            for (int i = armed.Count - 1; i >= 0; i--)
            {
                try { armed[i].beforeDraw(armed[i]); }
                catch (Exception e) { Hooks.WarnOnce("field-render-mask", e); }
            }
        }

        static void Sync()
        {
            if (armed.Count > 0 && callback == null)
            {
                callback = new Action<Camera>(BeforeRender);
                var callbacks = Camera.onPreCull;
                Camera.onPreCull = callbacks == null ? callback : callbacks + callback;
            }
            else if (armed.Count == 0 && callback != null)
            {
                var callbacks = Camera.onPreCull;
                if (callbacks != null) Camera.onPreCull = callbacks - callback;
                callback = null;
            }
        }
    }
}
