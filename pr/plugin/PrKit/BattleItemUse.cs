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

            // Scripted item actions may come without a command row: trust their use type, not an item list
            // (Throw and Tools carry one too).
            return act.CurrentUseType == BattleActData.UseType.Item;
        }
    }
}
