using Last.Battle;
using Last.Defaine.Master;

namespace PrKit
{
    public static class BattleItemUse
    {
        // The generic Item command opens the inventory without a command ability.
        // Tools, Throw, and other abilities can also select items and carry an item list.
        public static bool IsItemCommand(BattleActData act)
        {
            if (act == null) return false;
            var command = act.Command;
            if (command != null)
                return command.ListType == (int)CommandListType.Item && command.AbilityId == 0;

            // Scripted item actions may carry the payload without a command row.
            return act.CurrentUseType == BattleActData.UseType.Item || (act.itemList?.Count ?? 0) > 0;
        }
    }
}
