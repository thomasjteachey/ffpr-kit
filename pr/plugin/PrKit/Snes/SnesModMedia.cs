using System;
using System.IO;
using HarmonyLib;

namespace PrKit.Snes
{
    // A ported SNES mod's own songs and art, as the porter makes them for any mod (pr/docs/porter.md "Songs and art";
    // tools/port.py --rom): <dir>/music (tools/snes_music.py: songs.json + songs.bin, the mod's own songs; bgm.json,
    // BgmRules: a new song's PR bgm id 1000 + n, a vanilla slot the mod filled takes over that song's PR tracks, area
    // songs) and <dir>/art (tools/snes_mod_art.py + port_sprites "snes": art.json + PNGs of its cast, townsfolk,
    // portraits and monsters, ArtSwap's format). <dir> is the port's folder (its Magicite folder,
    // MagiciteDir.FolderPath("<Mod>")). A plugin:
    //   SnesModMedia.Patch(harmony, "<Mod>", () => modActive);   // once, at load
    //   SnesModMedia.Load(MagiciteDir.FolderPath("<Mod>"));      // before the first map
    //   SnesModMedia.Update();                                    // every frame
    // Either part may be missing (a mod whose songs are all vanilla's: the game's own music). Harness "<tag>music" is
    // the kit's SnesBgm one (play SLOT, stop, state ...).
    public static class SnesModMedia
    {
        public static string State = "not loaded";
        public static bool MusicLoaded { get; private set; }
        public static bool ArtLoaded { get; private set; }
        static bool patched;

        public static void Patch(Harmony h, string tag, Func<bool> on = null)
        {
            if (patched) return;
            patched = true;
            var t = (tag ?? "mod").ToLowerInvariant();
            SnesBgm.Tag = $"[{t} music]";
            SnesBgm.Name = $"{t} music";
            SnesBgm.On = () => MusicLoaded && (on == null || on());
            SnesBgm.Patch(h);
            SnesBgm.RegisterHarness(t + "music");
            ArtSwap.Tag = $"[{t} art]";
            ArtSwap.Install(h);
        }

        // Loads <dir>/music and <dir>/art (null or missing: the game's own). Returns State, also logged.
        public static string Load(string dir)
        {
            var music = dir == null ? null : Path.Combine(dir, "music");
            var art = dir == null ? null : Path.Combine(dir, "art");
            string m, a;
            try
            {
                if (music != null && File.Exists(Path.Combine(music, "songs.json")) && File.Exists(Path.Combine(music, "bgm.json")))
                {
                    var pack = SongPack.Load(music);
                    var rules = BgmRules.Load(File.ReadAllText(Path.Combine(music, "bgm.json")));
                    SnesBgm.SetMusic(pack, rules);
                    MusicLoaded = true;
                    m = $"{pack.Songs.Count} songs, {pack.SampleCount} samples, {rules.Tracks.Count} tracks, {rules.Maps.Count} area songs, " +
                        $"{rules.Battles.Count} battles";
                }
                else
                {
                    if (MusicLoaded) SnesBgm.SetMusic(null, null);
                    MusicLoaded = false;
                    m = "no song pack: the game's own music";
                }
            }
            catch (Exception e)
            {
                MusicLoaded = false;
                SnesBgm.SetMusic(null, null);
                m = $"songs: {e.GetType().Name}: {e.Message}; the game's own music";
            }
            try
            {
                var has = art != null && File.Exists(Path.Combine(art, "art.json"));
                a = ArtSwap.Load(has ? art : null);
                ArtLoaded = has;
                if (!has) a = "no art: the game's own";
            }
            catch (Exception e)
            {
                ArtLoaded = false;
                a = $"art: {e.GetType().Name}: {e.Message}; the game's own";
            }
            State = $"{m}; {a} ({dir})";
            if (MusicLoaded || ArtLoaded) Kit.Info($"[mod media] {State}");
            else Kit.Warn($"[mod media] {State}");
            return State;
        }

        public static void Update()
        {
            if (MusicLoaded) SnesBgm.Update();
        }
    }
}
