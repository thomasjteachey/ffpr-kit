#if FF6_BUILD   // test-only: FF VI's part of the harness's `fights`
using System.Linq;
using Last.Battle;
using Last.Management;
using Last.Data.Master;
using Il2CppInterop.Runtime.InteropTypes.Arrays;

namespace PrKit
{
    public static partial class HarnessFights
    {
        // A blow of the test's own for a party that hurts nobody: auto battle repeats everybody's last command, and after the
        // Cultists' Tower, where only magic works, that is Defend for the rest of the story.
        const int FightCommand = 1, FightAbility = 1;

        static partial void HitAll(BattlePlugManager battle, BattlePlayerData who, BattleUnitData[] foes, ref bool done)
        {
            var masters = MasterManager.Instance;
            var command = masters?.GetData<Command>(FightCommand);
            var ability = masters?.GetData<Ability>(FightAbility);
            if (command == null || ability == null) return;
            var at = new Il2CppReferenceArray<BattleUnitData>(new[] { foes.OrderBy(f => f.BattleUnitDataInfo.Parameter.CurrentHP).First() });
            var with = new Il2CppSystem.Collections.Generic.List<Ability>();
            with.Add(ability);
            battle.BattleActExection.SetBattleActData(new BattleActData(who, at, command, with, BattleActData.ActType.Interrupt,
                BattleActData.TargetType.SingleEnemy, BattleActData.ArmType.Right, (BattleActData.ActAbilityType)0, 1, false));
            done = true;
        }
    }
}
#endif
