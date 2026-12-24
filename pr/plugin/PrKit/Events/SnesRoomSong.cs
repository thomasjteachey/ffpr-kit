using System;
using Last.Management;
using Last.Map;
using Object = UnityEngine.Object;

namespace PrKit.Events
{
    // The song of a room the event VM owns, as the SNES game has it: a map that loads starts its own song (the package's
    // Room.Song) and leaves it alone when it already plays; with the dialect's KeepSongBit set the song that plays goes on.
    // The PR picks a room's music otherwise: the room's row, and for some rooms a load script that goes by the PR's own
    // story flags, which a mod's story doesn't set. So once the room and that script are done the room's song is put
    // right. Rooms the VM doesn't own keep the PR's music, unless an event brought the party there: the scene is the mod's.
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

        static bool GoesOn => SnesEventRunner.Dialect is { KeepSongBit: >= 0 } d && SnesEventRunner.State != null
            && SnesEventRunner.State.Bit(d.KeepSongBit);

        static int Plays(AudioManager audio) => audio.IsPlaying(BgmChannel.Primary) ? audio.GetPlayingBgmId(BgmChannel.Primary) : 0;

        // an event leaves the room -> whether the song that plays goes on in the next one
        public static bool Leaving()
        {
            if (!GoesOn) return false;
            if (current < 0 && AudioManager.Instance is { } audio) current = Plays(audio);
            return true;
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
            var p = SnesEventRunner.Package;
            if (p == null || !byEvent && !p.Owned.Contains(snesMap)) { Left(); return; }
            if (!GoesOn)
            {
                int song = p.Maps.TryGetValue(snesMap, out var room) ? room.Song : -1;
                if (song < 0 || !p.Songs.TryGetValue(song, out current)) current = -1;
                Place(p.Ambience.TryGetValue(song, out var se) ? se : 0);
            }
            wanted = current; tries = 0;
        }

        // each frame on the field
        public static void Update()
        {
            if (wanted < 0) return;
            try
            {
                var audio = AudioManager.Instance;
                if (audio == null) return;
                int plays = Plays(audio);
                if (plays == wanted) { wanted = -1; return; }
                if (wanted == 0) audio.Stop(BgmChannel.Primary, 0f);
                else if (tries == 0) Kit.Info($"[snesev] room song: PR bgm {wanted} (played {plays})");
                // the field's own way to start a song: it loads the track, and says when it plays
                bool done = wanted == 0 || (Object.FindObjectOfType<FieldMap>()?.fieldController?.PlayBgm(wanted, false) ?? false);
                if (done || ++tries > Tries) wanted = -1;
            }
            catch (Exception e) { wanted = -1; Hooks.WarnOnce("snesev-room-song", e); }
        }
    }
}
