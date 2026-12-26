#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.Collections.Generic;
using System.Linq;
using PrKit.Events;

namespace PrKit.Seeds
{
    // A seed mod's Track (SeedScreen.ShowPages, opened from the field menu): the hosted port's own pages, and the seed in play.
    public static class TrackPages
    {
        // PortTrack's: Progress, In Reach, Key Items, Worlds, Checks, Hints
        public static List<SeedScreen.ListPage> Port() => PortTrack.Pages().Select(p => new SeedScreen.ListPage
        {
            Title = p.Title,
            Rows = () => p.Rows().ConvertAll(r => new SeedScreen.Row { Label = r.Label, Value = r.Value, Help = r.Help, Header = r.Header, Disabled = r.Dim }),
        }).ToList();

        public static SeedScreen.ListPage Seed(SeedLibrary lib) => new SeedScreen.ListPage { Title = "Seed", Rows = () => Rows(lib.Active) };

        static List<SeedScreen.Row> Rows(SeedInfo s) => s == null
            ? new List<SeedScreen.Row> { new SeedScreen.Row { Label = "No seed", Disabled = true } }
            : new List<SeedScreen.Row>
            {
                new SeedScreen.Row { Label = "Seed", Value = s.SeedText },
                new SeedScreen.Row { Label = "Hash", Value = s.Hash ?? "" },
                new SeedScreen.Row { Label = "Options", Value = s.Flags ?? "", Help = s.Flags ?? "" },
                new SeedScreen.Row { Label = "Made", Value = s.Created ?? "" },
            };
    }
}
#endif
