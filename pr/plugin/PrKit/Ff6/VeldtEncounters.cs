using System.Collections.Generic;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Map.Encount;

namespace PrKit.Ff6
{
    public static class VeldtEncounters
    {
        // Use the native encounter update so the opened formations persist in the save.
        public static int OpenParties(BeastFieldEncount veldt, IEnumerable<string> partyIds)
        {
            int count = 0;
            foreach (string value in partyIds)
            {
                if (!int.TryParse(value, out int party)) continue;
                veldt.EncounterMonsterParty(party);
                count++;
            }
            return count;
        }

        public static void ClearOpened(BeastFieldEncount veldt)
        {
            // Loading an empty save alone leaves the field singleton's live flags set.
            var flags = veldt.openFlags;
            for (int i = 0; i < flags.Length; i++) flags[i] = false;
            veldt.openGroupList.Clear();
            veldt.Initialize(new Il2CppStructArray<int>(0), 0);
        }

        public static void OpenAllParties(BeastFieldEncount veldt)
        {
            // The installed encounter table determines what parties the native flags can open.
            foreach (var party in veldt.targetGroupPartyIdTable)
                veldt.EncounterMonsterParty(party.Key);
        }
    }
}
