using System;
using PrKit;

// Numbers too long for the games' places: how many digits, which texts are numbers, how much smaller (WideNumberRules).
static class WideNumberChecks
{
    static void Is(bool ok, string what) { if (!ok) throw new Exception(what); }

    public static void Rules()
    {
        foreach (var (value, digits) in new[] { (0, 1), (9, 1), (10, 2), (9999, 4), (-10000, 5), (999999, 6), (int.MaxValue, 10), (int.MinValue, 10) })
            Is(WideNumberRules.Digits(value) == digits, $"{value}: {WideNumberRules.Digits(value)} digits, want {digits}");

        foreach (var (text, longest) in new[] { ("14999", 5), ("149", 3), (" 842/14999", 5), ("12345/99", 5), ("1,234", 3), ("", 0), (null, 0),
                     ("Lv 149", 0), ("12345 gil", 0), ("-12345", 0), ("1234567890123456789012345", 0) })
            Is(WideNumberRules.Longest(text) == longest, $"'{text}': {WideNumberRules.Longest(text)}, want {longest}");

        Is(WideNumberRules.SizeFor(32, 100, 120) == 32, "what fits keeps its size");
        Is(WideNumberRules.SizeFor(32, 120, 90) == 24, "three quarters of the room, three quarters of the size");
        Is(WideNumberRules.SizeFor(32, 1000, 90) == 16, "never under half");
        Is(WideNumberRules.SizeFor(32, 0, 0) == 32, "a field with no text yet");
    }
}
