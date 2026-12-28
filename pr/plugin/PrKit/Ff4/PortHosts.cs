#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
namespace PrKit
{
    // What FF IV's build adds to the kit's port hosts (FeatureHost.StartPortHosts).
    public sealed partial class FeatureHost
    {
        partial void RegisterGameAi()
        {
            Ff4.SnesAiFf4.Register();
            Ff4.EggCount.Enable(Harmony);
        }

        partial void StartGameHosts()
        {
            Ff4.Vehicles.Enable(Harmony);
            try { Ff4.SnesBattle.Start(Harmony); }
            catch (System.Exception e) { Kit.Error($"[ff4battle] host: {e}"); }
        }

        partial void UpdateGameHosts() => Safe("ff4 battle", Ff4.SnesBattle.Update);
    }
}

namespace PrKit.Events
{
    public static partial class SnesEventRunner
    {
        static partial void EnableForGame(HarmonyLib.Harmony h, System.Func<bool> loaded)
        {
            Ff4.PartyMembers.Enable(h, loaded);
            Ff4.StoryAgain.Enable(h, loaded);
        }
    }
}
#endif
