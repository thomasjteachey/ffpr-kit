#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
namespace PrKit
{
    // What FF IV's build adds to the kit's port hosts (FeatureHost.StartPortHosts).
    public sealed partial class FeatureHost
    {
        partial void RegisterGameAi() => Ff4.SnesAiFf4.Register();
    }
}
#endif
