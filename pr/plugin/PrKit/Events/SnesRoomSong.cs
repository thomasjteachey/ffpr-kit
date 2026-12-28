using System;
using HarmonyLib;
using Last.Management;
using Last.Map;
using Object = UnityEngine.Object;

namespace PrKit.Events
{
    // The song of a room the event VM owns, as the SNES game has it: a map that loads starts its own song (the package's
    // Room.Song) and leaves it alone when it already plays; with the dialect's KeepSongBit set the song that plays goes on.
    // The PR picks a room's music otherwise: the room's row, and for some rooms a load script that goes by the PR's own
    // story flags, which a mod's story doesn't set. So once the room and that script are done the room's song is put
    // right. Rooms the VM doesn't own keep the PR's music, unless an event brought the party there (the scene is the mod's) or a
    // song goes on.
    // A world map's song goes by one event bit (WorldSongs); the PR's goes by its own story flags too, so it is told the
    // SNES game's whenever it asks (walking in, leaving a vehicle, after a load).
    // In a game whose events load maps without their songs (the dialect's EventKeepsSong) the song that plays goes on there.
    // A song that is a place's sound (the package's Ambience: birds at night) is the PR's sound on its ambient channel,
    // with no music under it.
    //
    // Game thread only.
    public static class SnesRoomSong
    {
        const int Tries = 300;      // frames the song's asset may take to load

        static int current = -1;    // the PR bgm the mod asked for last (0: silence; -1: nothing yet)
        static int wanted = -1, tries;
        static int ambience;        // the place's sound the mod asked for last (0: none)

        // an event plays a song (0: stops it) or a place's sound -> the place's sound that played
        public static int Asked(int bgm, int place)
        {
            int before = ambience;
            current = bgm; ambience = place; wanted = -1;
            return before;
        }

        static bool GoesOn => SnesEventRunner.Dialect is { } d && (d.EventKeepsSong && SnesEventRunner.Busy
            || d.KeepSongBit >= 0 && SnesEventRunner.State != null && SnesEventRunner.State.Bit(d.KeepSongBit));

        static int Plays(AudioManager audio) => audio.IsPlaying(BgmChannel.Primary) ? audio.GetPlayingBgmId(BgmChannel.Primary) : 0;

        // the PR id of an SNES map's own song (-1: the PR's business), and the place's sound (0: none)
        static int SongOf(int snesMap, out int place)
        {
            var p = SnesEventRunner.Package;
            place = 0;
            if (p == null || !p.Maps.TryGetValue(snesMap, out var room) || !p.Songs.TryGetValue(room.Song, out int bgm)) return -1;
            p.Ambience.TryGetValue(room.Song, out place);
            return bgm;
        }

        // An event warps to an SNES map: the field starts the PR room's own song while it loads. It gets the right one
        // instead, so a song that goes on isn't started again and another isn't heard for a moment.
        public static void Leaving(int snesMap)
        {
            harmony ??= Hook();
            if (GoesOn && current < 0 && AudioManager.Instance is { } audio) current = Plays(audio);
            coming = GoesOn ? current : SongOf(snesMap, out _);
        }

        static int coming = -1;     // the song of the room an event's warp loads (-1: none, or the PR's business)
        static Harmony harmony;

        static Harmony Hook()
        {
            var h = new Harmony("prkit.roomsong");
            Hooks.Patch(h, typeof(FieldController), nameof(FieldController.PlayBgm), typeof(SnesRoomSong), nameof(PlayBgm_Prefix),
                args: new[] { typeof(int), typeof(bool) });
            Hooks.Patch(h, typeof(FieldController), nameof(FieldController.StopBgm), typeof(SnesRoomSong), nameof(StopBgm_Prefix),
                args: Type.EmptyTypes);
            return h;
        }

        public static void InstallWorldSongs(Harmony h) =>
            Hooks.Patch(h, typeof(MapModel), nameof(MapModel.GetBgmId), typeof(SnesRoomSong), null, nameof(GetBgmId_Postfix));

        public static void GetBgmId_Postfix(MapModel __instance, ref int __result)
        {
            if (!(SnesEventRunner.Package is { } p) || p.WorldSongs.Count == 0 || SnesEventRunner.State == null) return;
            foreach (var c in p.Candidates(__instance.GetId()))
                if (p.WorldSongs.TryGetValue(c.SnesMap, out var w))
                {
                    if (p.Songs.TryGetValue(SnesEventRunner.State.Bit(w.Bit) ? w.With : w.Without, out int bgm)) __result = bgm;
                    return;
                }
        }

        // the field ends the music on its way to a room with another song of its own
        public static bool StopBgm_Prefix(ref bool __result)
        {
            if (coming <= 0 || !SnesEventRunner.Busy || !(AudioManager.Instance is { } audio) || Plays(audio) != coming) return true;
            __result = true;
            return false;
        }

        public static bool PlayBgm_Prefix(ref int __0, ref bool __result)
        {
            if (coming < 0 || !SnesEventRunner.Busy) return true;
            __0 = coming;
            if (coming > 0 && !(AudioManager.Instance is { } audio && Plays(audio) == coming)) return true;
            __result = true;        // silence, or it plays already: nothing to start
            return false;
        }

        // the party walked into a room the VM doesn't own
        public static void Left() { current = wanted = -1; Place(0); }

        static void Place(int se)
        {
            int before = ambience;
            ambience = se;
            var audio = AudioManager.Instance;
            if (audio == null || se == 0 && before == 0 || se == before && audio.IsPlaying(EnvSeChannel.Primary)) return;
            audio.Stop(EnvSeChannel.Primary);
            if (se > 0 && audio.PlayEnvSe(se) <= 0) ambience = 0;
            Kit.Info($"[snesev] room song: ambient sound {ambience} (asked {se}, played {before})");
        }

        // the party is on an SNES map, the room's own load script done: it walked there, or an event's warp put it there
        public static void Entered(int snesMap, bool byEvent)
        {
            coming = -1;
            var p = SnesEventRunner.Package;
            // (a song that goes on does so through the rooms the VM doesn't own too: the escape from Karnak Castle)
            bool mine = p != null && (byEvent || p.Owned.Contains(snesMap)
                || GoesOn && current > 0 && p.Maps.TryGetValue(snesMap, out var room) && room.Song >= 0);
            if (!mine) { Left(); return; }
            if (!GoesOn)
            {
                current = SongOf(snesMap, out int place);
                Place(place);
            }
            wanted = current; tries = 0;
        }

        // A landing on the same map need not load a room or start a BGM (in particular,
        // when the world has only ambient sound). Restore its music once control returns.
        static int ridingRevision = -1;
        static void Landed()
        {
            var p = SnesEventRunner.Package;
            if (p == null || p.WorldSongs.Count == 0 || FieldMaps.Active is not { } field) return;
            if (ridingRevision != field.Revision) ridingRevision = -1;
            if (SnesEventRunner.Busy || MapScripts.Busy || SnesEventRunner.Host?.Quantity(null, "riding") is not int ride) return;
            if (ride != 0) { ridingRevision = field.Revision; return; }
            if (ridingRevision < 0) return;
            ridingRevision = -1;
            if (GoesOn || SnesEventRunner.State == null) return;
            foreach (var c in p.Candidates(field.MapId))
                if (p.WorldSongs.TryGetValue(c.SnesMap, out var w))
                {
                    int song = SnesEventRunner.State.Bit(w.Bit) ? w.With : w.Without;
                    if (!p.Songs.TryGetValue(song, out int bgm)) return;
                    p.Ambience.TryGetValue(song, out int place);
                    Place(place);
                    current = wanted = bgm;
                    tries = 0;
                    return;
                }
        }

        // each frame on the field
        public static void Update()
        {
            try
            {
                Landed();
                if (wanted < 0) return;
                var audio = AudioManager.Instance;
                if (audio == null) return;
                int plays = Plays(audio);
                if (plays == wanted) { wanted = -1; return; }
                if (wanted == 0) audio.Stop(BgmChannel.Primary, 0f);
                else if (tries == 0) Kit.Info($"[snesev] room song: PR bgm {wanted} (played {plays})");
                // the field's own way to start a song: it loads the track, and says when it plays
                bool done = wanted == 0 || (FieldMaps.Controller?.PlayBgm(wanted, false) ?? false);
                if (done || ++tries > Tries) wanted = -1;
            }
            catch (Exception e) { wanted = -1; Hooks.WarnOnce("snesev-room-song", e); }
        }
    }
}
