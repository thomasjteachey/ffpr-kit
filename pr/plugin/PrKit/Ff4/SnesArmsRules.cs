using System;

namespace PrKit.Ff4
{
    // The arithmetic of SnesArms: 03/9C90-9D13, no sum over 255.
    public static class SnesArmsRules
    {
        const int Most = 255, Right = 1, Left = 2;      // character_status.csv dominant_arm: 1 the right one, 2 the left, 3 either

        public static int Fists(int level, int power, int bonus) => Math.Min(Most, level * 2 + power / 4 + bonus);
        public static int One(int weapon, int level, int power) => Math.Min(Most, weapon + level / 4 + power / 4);
        public static int Two(int right, int left, int level, int power) => Math.Min(Most, right + left + 2 * (level / 4 + power / 4));

        // handy: the bow is in a hand he does everything with
        public static int Bow(int bow, int arrow, int power, bool handy)
        {
            int attack = Math.Min(Most, bow / 2 + arrow + power / 4);
            return handy ? attack - attack / 5 : attack;
        }

        public static bool Handy(int dominant, bool bowLeft) => (dominant & (bowLeft ? Left : Right)) != 0;
    }
}
