#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
namespace PrKit
{
    // What FF VI's build adds to the kit's port hosts (FeatureHost.StartPortHosts).
    public sealed partial class FeatureHost
    {
        partial void RegisterGameAi() => Ff6.SnesAiPortFf6.Register();
        partial void RegisterGameEngine() => Ff6.SnesEngineFf6.Register();
        partial void RegisterGameRewards() => PortRewards.Install = (harmony, mod) => Ff6.SnesBattleRewards.Apply(harmony, mod);
    }
}
#endif
