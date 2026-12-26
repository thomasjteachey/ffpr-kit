#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.Collections.Generic;
using System.Linq;
using Last.Data.User;
using Last.Management;

namespace PrKit
{
    // Who the player has met and where each stands in the party, from the save's own records. A character is named by the
    // character_status.csv id, as the PR's scripts name one.
    static class PartyRecords
    {
        // everybody the player has met, with the party or not
        internal static List<OwnedCharacterData> Met() =>
            UserDataManager.Instance()?.OwnedCharacterList?.ToArray().Where(m => m != null).ToList() ?? new List<OwnedCharacterData>();

        internal static OwnedCharacterData Of(int who) => Met().Find(m => m.characterStatusId == who);

        // The party's places in order: who is there, 0 for nobody (somebody can be with the player and have no place: the
        // game's own list of who is there counts them all the same)
        internal static List<int> Places()
        {
            var met = Met();
            return UserDataManager.Instance()?.GetCorpsListClone()?.ToArray()
                .Select(c => c == null ? 0 : met.Find(m => m.Id == c.CharacterId)?.characterStatusId ?? 0).ToList() ?? new List<int>();
        }
    }
}
#endif
