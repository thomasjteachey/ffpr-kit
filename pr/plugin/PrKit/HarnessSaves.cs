#if PRKIT_PORTS
using System;
using Last.Interpreter;
using Last.Management;
using Last.Map;

namespace PrKit
{
    // The harness's `memsave`: the state now as the game would save it, put into a slot of the game's own list in memory
    // (test runs never write a save). `load <slot>` on the field then loads it like any other: what a mod changed in the
    // party, the bag, the story or its sidecars has to come back. The slot passes through the game's own encoding, as a
    // file would. The sidecars of the slot are written too (BepInEx/test-sidecars). Test runs only.
    public static class HarnessSaves
    {
        public static void Register()
        {
            Harness.Register("memsave", (a, _) => a.Length == 1 && int.TryParse(a[0], out int slot) && slot is > 0 and < 21 ? Save(slot) : "error: memsave <slot 1-20>",
                "memsave <slot 1-20>: the state now as a save in that slot, in memory only (`load <slot>` on the field loads it)");
        }

        static string Save(int slot)
        {
            var manager = SaveSlotManager.Instance();
            var (user, map) = (UserDataManager.Instance(), SaveMapManager.Instance);
            if (manager?.SaveSlotDataList is not { } list || user == null || map == null) return "error: nothing to save";
            var data = new SaveSlotData
            {
                Id = slot, PictureData = "", MapData = map.ToJson(false), UserData = user.ToJSON(false), ConfigData = user.ConfigToJSON(),
                DataStorage = DataStorage.Instance.Serialize(), TimeStamp = DateTime.Now.ToString(), PlayTime = user.PlayTime
            };
            data = SaveSlotManager.CloudConvertSlotData(SaveSlotManager.CloudConvertEncryptData(data));
            if (data == null) return "error: the game can't read the save it made";
            int at = -1;
            for (int i = 0; i < list.Count; i++) if (list[i]?.Id == slot) at = i;
            if (at < 0) list.Add(data); else list[at] = data;
            int beside = SaveSidecars.WriteAll(slot);
            return $"memsave {slot}: {data.UserData?.Length ?? 0} of the party's, {data.MapData?.Length ?? 0} of the map's, {data.DataStorage?.Length ?? 0} of the story's; {beside} sidecars";
        }
    }
}
#endif
