using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace PrKit.Ai
{
    // The SNES monster AI for players, game-free half (docs/one-button-porting.md, phase 3): a port's monster scripts
    // (snes_ai.json in its Magicite folder, written at port time) run on any SNES-era PR with no plugin of the mod's own.
    //  - This side knows the PR: which monster acts, the battle's units, queueing the chosen ability at the chosen
    //    targets, the lines shown with it (SnesAiPortHooks). It knows no SNES format.
    //  - A dialect knows one game's SNES AI format (script layout, conditions, targets) and nothing of the PR: it gets
    //    the battle as SnesAiUnits and answers with a plan. Each game's module registers its own (PrKit/Ff4 ...).
    //  - The port's monsters run a shim script in the game's own shape: one Act row (their turn) and one CounterAct
    //    row (after a hit), each naming only an idle act. The host knows them by monster id (ISnesAiDialect.Runs), so
    //    the rows carry no marker. Monsters the port didn't change keep the PR's own AI.
    // Harness: `snesai` (state, the last turn and counter).
    public sealed class SnesAiUnit
    {
        public bool Party;          // a party member (else a monster)
        public int Slot;            // party: its battle slot; monsters: the slot the dialect gave it (SnesAiBattle.Slots)
        public int PrId;            // party: character_status id; monsters: monster id
        public int Cell;            // monsters: the PR party cell (uniqueId)
        public int Hp, MaxHp, Mp, Level;
        public bool Alive, Present, BackRow;
        public HashSet<int> Conditions = new HashSet<int>();   // Last.Defaine.ConditionType values
        internal Last.Battle.BattleUnitData Pr;

        public bool Has(int condition) => Conditions.Contains(condition);
        public override string ToString() => (Party ? "char" : "mon") + $"{Slot}({PrId})";
    }

    // what hit a monster (its counter's conditions)
    public sealed class SnesAiHit
    {
        public SnesAiUnit Attacker;
        public int Ability = -1, Item = -1, Command = -1;   // PR ids (Command: the act's PR command id when known)
        public bool Damaged;
    }

    public sealed class SnesAiAct
    {
        public int Ability;                     // PR ability id
        public List<SnesAiUnit> Targets;        // null: the PR's own pick
        public override string ToString() => Targets == null ? $"{Ability}" : $"{Ability}->{string.Join("+", Targets)}";
    }

    public sealed class SnesAiPlan
    {
        public readonly List<SnesAiAct> Acts = new List<SnesAiAct>();
        public readonly List<string> Lines = new List<string>();   // message keys shown with the first act
        public string Trace = "";
        public override string ToString() => $"{Trace} => {(Acts.Count == 0 ? "nothing" : string.Join(", ", Acts))}" +
                                             (Lines.Count > 0 ? $" [{string.Join(" ", Lines)}]" : "");
    }

    // one battle as a dialect sees it
    public sealed class SnesAiBattle
    {
        public int Party;                                // PR monster party id
        public int PrMap;                                // the field map the battle started from (PR map id)
        public readonly List<SnesAiUnit> Units = new List<SnesAiUnit>();
        public readonly Random Rng = new Random();
        public readonly Dictionary<string, object> State = new Dictionary<string, object>();   // the dialect's own, per battle
        public int Turns, Counters;
        public IEnumerable<SnesAiUnit> PartyUnits => Units.Where(u => u.Party);
        public IEnumerable<SnesAiUnit> Monsters => Units.Where(u => !u.Party);
        public T Get<T>(string key) where T : class, new()
        {
            if (State.TryGetValue(key, out var o) && o is T t) return t;
            var n = new T();
            State[key] = n;
            return n;
        }
    }

    public interface ISnesAiDialect
    {
        string Game { get; }                                     // "ff4", "ff5", "ff6": the package's game
        void Load(JsonElement dialectData);                      // the package's "dialect" object
        bool Runs(int prMonster);                                // the port gave this monster a SNES script
        void Start(SnesAiBattle b);                              // a new battle (slots, variables)
        SnesAiPlan Turn(SnesAiBattle b, SnesAiUnit self);
        SnesAiPlan Counter(SnesAiBattle b, SnesAiUnit self, SnesAiHit hit);   // null or empty: no counter
    }

    public static class SnesAiPort
    {
        public const string PackageFile = "snes_ai.json";
        const string ClaimKey = "prkit.ai.port";

        static readonly Dictionary<string, Func<ISnesAiDialect>> dialects = new Dictionary<string, Func<ISnesAiDialect>>(StringComparer.OrdinalIgnoreCase);
        public static void Register(string game, Func<ISnesAiDialect> make) => dialects[game] = make;

        // A game whose kit already has a whole battle host of its own (its own hooks, not a dialect's turn and counter)
        // registers that instead: start(harmony, package root, folder) returns a status line, or null when it can't run
        // the package; update runs every frame while it hosts.
        public delegate string HostStart(HarmonyLib.Harmony h, JsonElement package, string folder);
        static readonly Dictionary<string, (HostStart Start, Action Update)> hosts = new Dictionary<string, (HostStart, Action)>(StringComparer.OrdinalIgnoreCase);
        public static void RegisterHost(string game, HostStart start, Action update) => hosts[game] = (start, update);
        static Action hostUpdate;

        // every frame (Features.Update): a whole host's own frame work
        public static void Update() => hostUpdate?.Invoke();

        public static string State { get; private set; } = "not started";
        public static ISnesAiDialect Dialect { get; private set; }
        public static string Folder { get; private set; }
        static bool started;

        public static void Start(HarmonyLib.Harmony h)
        {
            if (started) return;
            started = true;
            try
            {
                var dir = MagiciteDir.ImportDir;
                var found = Directory.Exists(dir)
                    ? Directory.GetDirectories(dir).Where(f => File.Exists(Path.Combine(f, PackageFile))).OrderBy(f => f).ToArray()
                    : Array.Empty<string>();
                if (found.Length == 0) { State = "no port AI in " + dir; started = false; return; }   // Start may look again
                if (found.Length > 1) { State = "several ports' AI, none run: " + string.Join(", ", found.Select(Path.GetFileName)); Kit.Warn("[snesai] " + State); return; }
                var turn = PortClaim.Check(found[0], () => Start(h), out string why);
                if (turn != PortClaim.Turn.Claim)
                {
                    State = why;
                    if (turn == PortClaim.Turn.Wait) started = false;   // the retry starts it again on the first frame
                    return;
                }
                var d = AppDomain.CurrentDomain;
                lock (d)
                {
                    if (d.GetData(ClaimKey) != null) { State = PortClaim.Taken("snesai", d.GetData(ClaimKey) as string, found[0]); return; }
                    d.SetData(ClaimKey, Kit.ModName);
                }
                Folder = found[0];
                using var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(Folder, PackageFile)));
                var root = doc.RootElement;
                string game = root.TryGetProperty("game", out var g) ? g.GetString() ?? "" : "";
                if (!string.Equals(game, Game.Current.ToString(), StringComparison.OrdinalIgnoreCase))
                { State = $"{Path.GetFileName(Folder)}: AI for {game}, the game is {Game.Current}: off"; Kit.Warn("[snesai] " + State); return; }
                if (hosts.TryGetValue(game, out var host))
                {
                    string status = host.Start(h, root, Folder);
                    if (status == null) { State = $"{Path.GetFileName(Folder)}: the {game} host can't run its AI: off"; Kit.Warn("[snesai] " + State); return; }
                    hostUpdate = host.Update;
                    Harness.Register("snesai", Command, "snesai [status|auto]: the installed port's SNES monster AI (SnesAiPort)");
                    State = $"hosting {Path.GetFileName(Folder)} in {Kit.ModName}: {game} host, {status}";
                    Kit.Info("[snesai] " + State);
                    Kit.Info("[combat] " + CombatRules.Status());
                    return;
                }
                if (!dialects.TryGetValue(game, out var make))
                { State = $"{Path.GetFileName(Folder)}: no {game} AI dialect in {Kit.ModName}: off"; Kit.Warn("[snesai] " + State); return; }
                var dialect = make();
                dialect.Load(root.GetProperty("dialect"));
                Dialect = dialect;
                SnesAiPortHooks.Patch(h);
                Harness.Register("snesai", Command, "snesai [status|last|verbose on|off|auto]: the installed port's SNES monster AI (SnesAiPort)");
                State = $"hosting {Path.GetFileName(Folder)} in {Kit.ModName}: {game} dialect";
                Kit.Info("[snesai] " + State);
                Kit.Info("[combat] " + CombatRules.Status());
            }
            catch (Exception e)
            {
                State = $"error: {e.GetType().Name}: {e.Message}";
                Kit.Warn("[snesai] " + State);
            }
        }

        // a headless battle freezes in Wait mode (party menus open, nobody answers): Active mode, the party on auto at 9999 HP
        static string Auto()
        {
            var battle = Last.Battle.BattlePlugManager.Instance();
            if (battle == null || !battle.IsBattle()) return "error: not in battle";
            var cfg = Last.Management.UserDataManager.Instance()?.Config;
            if (cfg != null) cfg.BattleModeIndex = 0;
            Last.UI.BattleUIManager.Instance?.SetIsAuto(true);
            foreach (var pu in battle.GetPlayerUnits())
            {
                var pr = pu?.BattleUnitDataInfo?.Parameter;
                if (pr != null && pr.CurrentHP > 0) { if (pr.BaseMaxHp < 9999) pr.BaseMaxHp = 9999; pr.CurrentHP = 9999; }
            }
            return "snesai auto: Active mode, the party on auto at 9999 HP";
        }

        static string Command(string[] a)
        {
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "status";
            switch (sub)
            {
                case "status": return Dialect == null ? $"snesai: {State}"   // a whole host logs its own turns
                    : $"snesai: {State}; turns {SnesAiPortHooks.Turns}, counters {SnesAiPortHooks.Counters}, passes {SnesAiPortHooks.Passes}";
                case "last": return $"snesai last turn: {SnesAiPortHooks.LastTurn}; last counter: {SnesAiPortHooks.LastCounter}";
                case "verbose": SnesAiPortHooks.Verbose = a.Length < 2 || a[1] != "off"; return "snesai verbose " + SnesAiPortHooks.Verbose;
                case "auto": return Auto();
                default: return $"error: snesai {sub}?";
            }
        }
    }
}
