namespace PrKit.Ff6
{
    // The SNES's damage increments (C2/370B, its counter $BC): each one adds half of the base hit, and those of one
    // group are summed before the one multiplication. There are two groups:
    //   the attacker's   a jump 1 (with a spear 2), Berserk 1 on a physical hit, Morph 2, a critical hit 2, a
    //                    monster's special attack by its power
    //   the target's     a hit in the back 1, the weapons with a bonus on some targets 2
    // The Pixel Remaster multiplies a factor for each bonus instead: Berserk with a critical hit is x1.5 x 2 = x3 there
    // and x(1 + 3/2) = x2.5 on the SNES. Its factors match the SNES's for one bonus alone, and the two groups multiply
    // each other in both games.
    public static class DamageIncrementRules
    {
        // one group's factor
        public static double Solo(int steps) => (2.0 + steps) / 2;

        // What to multiply the game's result by. applied: the steps the game has already multiplied in, one factor
        // each; added: steps it does not apply at all.
        public static double Factor(int added, params int[] applied)
        {
            int sum = added;
            double game = 1.0;
            foreach (int k in applied)
            {
                if (k <= 0) continue;
                sum += k;
                game *= Solo(k);
            }
            return Solo(sum) / game;
        }
    }
}
