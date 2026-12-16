using System;

namespace PrKit.Ff6
{
    [Flags]
    public enum BattleOpeningTypes
    {
        Front = 1,
        Back = 2,
        Pincer = 4,
        Side = 8,
        Preemptive = 16,
    }

    public sealed class SnesBattleOpeningRules
    {
        public int FrontWeight { get; }
        public int BackWeight { get; }
        public int PincerWeight { get; }
        public int SideWeight { get; }
        public int RollSides { get; }
        public int FrontPreemptiveRolls { get; }
        public int PreemptiveEquipmentMultiplier { get; }
        public int MinimumPartyForSide { get; }

        public SnesBattleOpeningRules(int frontWeight, int backWeight, int pincerWeight, int sideWeight,
            int rollSides, int frontPreemptiveRolls, int preemptiveEquipmentMultiplier, int minimumPartyForSide)
        {
            if (rollSides <= 0 || frontPreemptiveRolls < 0 || frontPreemptiveRolls > rollSides ||
                preemptiveEquipmentMultiplier <= 0 || minimumPartyForSide < 0 ||
                frontWeight <= 0 || backWeight <= 0 || pincerWeight <= 0 || sideWeight <= 0 ||
                ((long)frontWeight + backWeight + pincerWeight + sideWeight) > int.MaxValue / rollSides)
                throw new ArgumentOutOfRangeException(nameof(rollSides), "Invalid battle opening weights or odds.");
            FrontWeight = frontWeight;
            BackWeight = backWeight;
            PincerWeight = pincerWeight;
            SideWeight = sideWeight;
            RollSides = rollSides;
            FrontPreemptiveRolls = frontPreemptiveRolls;
            PreemptiveEquipmentMultiplier = preemptiveEquipmentMultiplier;
            MinimumPartyForSide = minimumPartyForSide;
        }

        // Indices are the PR's PreeMptiveState values. Side remains its own state since it already
        // starts with party initiative, as it does on SNES even without the separate preemptive roll.
        public int[] Weights(BattleOpeningTypes allowed, int partyCount, bool backGuard, bool preemptiveEquipment)
        {
            const BattleOpeningTypes geometry = BattleOpeningTypes.Front | BattleOpeningTypes.Back |
                BattleOpeningTypes.Pincer | BattleOpeningTypes.Side;
            var layouts = allowed & geometry;
            bool preemptive = (allowed & BattleOpeningTypes.Preemptive) != 0;
            if (backGuard)
            {
                layouts = RemoveUnlessOnly(layouts, BattleOpeningTypes.Pincer);
                layouts = RemoveUnlessOnly(layouts, BattleOpeningTypes.Back);
            }
            if (partyCount < MinimumPartyForSide)
                layouts = RemoveUnlessOnly(layouts, BattleOpeningTypes.Side);

            if (layouts == 0)
                return preemptive ? new[] { 0, 1, 0, 0, 0, 0 } : new[] { 1, 0, 0, 0, 0, 0 };

            int front = (layouts & BattleOpeningTypes.Front) != 0 ? FrontWeight : 0;
            long multiplier = preemptiveEquipment ? PreemptiveEquipmentMultiplier : 1;
            int strikes = preemptive ? (int)Math.Min(RollSides, multiplier * FrontPreemptiveRolls) : 0;
            return new[]
            {
                front * (RollSides - strikes),
                front * strikes,
                (layouts & BattleOpeningTypes.Back) != 0 ? BackWeight * RollSides : 0,
                0,
                (layouts & BattleOpeningTypes.Pincer) != 0 ? PincerWeight * RollSides : 0,
                (layouts & BattleOpeningTypes.Side) != 0 ? SideWeight * RollSides : 0,
            };
        }

        static BattleOpeningTypes RemoveUnlessOnly(BattleOpeningTypes allowed, BattleOpeningTypes candidate) =>
            allowed == candidate ? allowed : allowed & ~candidate;
    }
}
