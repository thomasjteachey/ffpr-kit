#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using HarmonyLib;
using Last.Battle;
using Last.Interpreter;
using Native = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff5
{
    // SysCall "KIT:next_form <party>": a fight goes on as another monster_party (a boss's next form). The steps are the
    // game's own for the last fight's second half (SystemCall.Current.NeoExDeathInBattle, which always takes party 608):
    // load the party, take the old monsters away, create the new ones, start their AI. The port writes the battle scripts
    // that call it (tools/ff5_battle_forms.py).
    public static class BattleForms
    {
        const string Command = "KIT:next_form";
        const int DownVariable = 1;     // the script variable the game's HP check sets (1 = the monster is down)

        public static void Enable(Harmony h)
        {
            if (!Game.Require(PrGame.FF5)) return;
            SysCalls.Register(h, Command, (args, mc) => args.Length == 1 && int.TryParse(args[0], out int party) ? Next(party, mc) : 0);
            Hooks.Patch(h, typeof(Native), "ActEndPantheraCallBack", typeof(BattleForms), prefix: nameof(Pantera_Prefix));
        }

        // The PR copies Pantera's lowest HP to its images. At zero it looks up a living image to remove the
        // others. A lethal blow before the split (party 428) leaves no such unit and the callback dereferences null.
        public static bool Pantera_Prefix()
        {
            var enemies = BattlePlugManager.Instance()?.GetEnemyUnits();
            if (enemies == null || enemies.Length == 0) return true;
            foreach (var enemy in enemies)
                if (enemy?.BattleUnitDataInfo?.Parameter?.CurrentHP != 0) return true;
            Kit.Info("[kit] Pantera: no surviving image at the end of the act");
            return false;
        }

        static int Next(int party, MainCore mc)
        {
            var battle = BattlePlugManager.Instance();
            var make = battle.InstantiateManager;
            if (mc.IsFirstClock())
            {
                make.SetMonstarParty(party);
                make.LoadEnemyAssets();
            }
            if (!make.UpdateLoad()) return 1;       // the script engine calls again next frame
            Native.RemoveBeforeUnit();
            Native.InitEnemyStatus();
            var scripts = Integrator.Instance;
            scripts.PurgeBattleAI();
            scripts.BattleAICoreEntry();
            scripts.ExecuteBattleAICores();
            battle.BattleConditionController.SetStartEnemyCondition();
            DataStorage.Instance.Set(DataStorage.Category.kScriptLocalVariable, DownVariable, 0);
            Kit.Info($"[kit] battle: the fight goes on as party {party}");
            return 0;
        }
    }
}
#endif
