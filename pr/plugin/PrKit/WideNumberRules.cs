using System;

namespace PrKit
{
    // The arithmetic of numbers too long for the games' places (WideNumbers), apart from the game (offline tests).
    public static class WideNumberRules
    {
        // the digits a number is drawn with, its sign left out
        public static int Digits(int value)
        {
            int digits = 1;
            for (long left = Math.Abs((long)value); left > 9; left /= 10) digits++;
            return digits;
        }

        // the longest run of digits in a text that is only numbers ("14999", "149", " 842/14999"); 0 for any other text
        public static int Longest(string s)
        {
            if (s == null || s.Length > 24) return 0;
            int most = 0, run = 0;
            foreach (char c in s)
            {
                if (c >= '0' && c <= '9') { most = Math.Max(most, ++run); continue; }
                if (c != ' ' && c != '/' && c != ',') return 0;
                run = 0;
            }
            return most;
        }

        // the font size at which a text this wide ends inside its field, half its own at the least
        public static int SizeFor(int size, float need, float room) =>
            need <= room || need <= 0 ? size : Math.Max(size / 2, (int)(size * room / need));
    }
}
