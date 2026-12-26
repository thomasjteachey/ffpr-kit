using System.Collections.Generic;
using Last.Battle;
using Last.Data.Master;
using Last.Defaine;
using Last.Systems;

namespace PrKit.Ff6
{
    // Which of the attacker's damage increments (DamageIncrementRules) the game has multiplied into a physical hit.
    // Morph's x2 is not among them: ports differ on it, and the game applies it to spells and heals too.
    public static class DamageIncrements
    {
        const int JumpType = 15, JumpLandType = 16;
        const int SpearCategory = 6;            // weapon.csv: the SNES's spears for Jump

        public static int[] Applied(CalcControllerProvider c, bool critical)
        {
            var steps = new List<int>(4);
            var ability = c?.ability;
            int type = ability?.TypeId ?? 0;
            if (type == JumpType || type == JumpLandType)
                steps.Add(Spear(c.calcInfo?.userRightWeapon) || Spear(c.calcInfo?.userLeftWeapon) ? 2 : 1);
            if (Berserk(c)) steps.Add(1);
            if (critical) steps.Add(2);
            return steps.ToArray();
        }

        public static bool Berserk(CalcControllerProvider c)
        {
            var list = c?.GetUnitData(c.attack)?.BattleUnitDataInfo?.GetConfirmedConditionType();
            return list != null && list.Contains(ConditionType.Bersak);
        }

        static bool Spear(Weapon w) => w != null && w.CategoryType == SpearCategory;
    }
}
