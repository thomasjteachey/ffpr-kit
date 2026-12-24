#if PRKIT_PORTS
using System;

namespace PrKit
{
    // A battle rule an installed port asks for in its combat.json (CombatRules.PortSetting): hooked by one plugin a
    // process, the one that ships the port (PortClaim), and only when a port names it. A port installed while the game
    // runs is looked at again (FeatureHost.ReloadPort); once hooked, the rule reads the setting as it plays.
    public sealed class PortRule
    {
        readonly string name, setting;
        bool started;

        public PortRule(string name, string setting) { this.name = name; this.setting = setting; }

        public string State { get; private set; } = "not started";

        // install: hooks the rule, returns what went wrong or null
        public void Start(Func<string> install)
        {
            if (started) return;
            if (CombatRules.PortSetting(setting) == null) { State = $"no port's {CombatRules.PackageFile} names it: not hooked"; return; }
            string folder = CombatRules.PortFolder;
            started = true;
            var turn = PortClaim.Check(folder, () => Start(install), out string why);
            if (turn != PortClaim.Turn.Claim)
            {
                State = why;
                if (turn == PortClaim.Turn.Wait) started = false;   // the retry starts it again on the first frame
                return;
            }
            string key = "prkit.port_rule." + name;
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (d.GetData(key) != null) { State = PortClaim.Taken(name, d.GetData(key) as string, folder); return; }
                d.SetData(key, Kit.ModName);
            }
            string error = install();
            State = error == null ? $"hooked in {Kit.ModName}" : $"off: {error}";
            if (error == null) Kit.Info($"[port] {name}: {State}");
            else Kit.Warn($"[port] {name}: {State}");
        }
    }
}
#endif
