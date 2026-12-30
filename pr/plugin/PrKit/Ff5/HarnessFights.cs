#if FF5_BUILD   // test-only: FF V's part of the harness's `fights`
using Last.Battle;
using Last.Management;
using Last.Data.Master;
using Il2CppInterop.Runtime.InteropTypes.Arrays;

namespace PrKit
{
    public static partial class HarnessFights
    {
        // An attack on every monster at once, for a fight blows at one of them do nothing to (three images of a monster,
        // where only what hits all three hurts it): Mega Flare, which has no element. The game's own rules decide what it
        // does to them.
        const int AttackCommand = 1, MegaFlare = 191;

        static partial void PreferHitAll(Fight fight) => fight.NoBlows = true;

        static partial void HitAll(BattlePlugManager battle, BattlePlayerData who, BattleUnitData[] foes, ref bool done)
        {
            var masters = MasterManager.Instance;
            var command = masters?.GetData<Command>(AttackCommand);
            var ability = masters?.GetData<Ability>(MegaFlare);
            if (command == null || ability == null) return;
            var at = new Il2CppReferenceArray<BattleUnitData>(foes);
            var with = new Il2CppSystem.Collections.Generic.List<Ability>();
            with.Add(ability);
            battle.BattleActExection.SetBattleActData(new BattleActData(who, at, command, with, BattleActData.ActType.Interrupt,
                BattleActData.TargetType.AllEnemy, BattleActData.ArmType.Right, (BattleActData.ActAbilityType)0, false));
            done = true;
        }
    }
}
#endif
