using System;
using System.Collections.Generic;
using System.Linq;
using PrKit.Ff6;

// PrKit/Ff6/SpellEffectRules.cs: the rules of a mod's spell effects, without the game.
static class SpellEffectChecks
{
    const string List = @"[
        {""ability_id"": 75, ""hits"": {""base"": 2, ""extra"": [84, 36]}},
        {""ability_id"": 189, ""hits"": {""base"": 8, ""random"": true}},
        {""ability_id"": 130, ""single"": true},
        {""ability_id"": 90, ""status"": {""draws"": 4}},
        {""ability_id"": 108, ""status"": ""one""},
        {""ability_id"": 230, ""status"": {""chance"": 4}},
        {""ability_id"": 139, ""times"": {""own_hp"": ""stamina""}},
        {""ability_id"": 95, ""times"": {""humans"": 2}},
        {""ability_id"": 373, ""times"": {""part"": 4}},
        {""ability_id"": 218, ""amount"": {""steps"": 41}},
        {""ability_id"": 335, ""amount"": {""level"": 42}},
        {""ability_id"": 311, ""amount"": {""mp"": 15, ""of"": ""current""}, ""only"": 24},
        {""ability_id"": 334, ""keep"": 2},
        {""ability_id"": 229, ""steal"": 2},
        {""ability_id"": 7194, ""hits"": {""base"": 2}},
        {""ability_id"": 7210, ""amount"": {""fixed"": 1000}}]";

    static Dictionary<int, SpellEffectRule> Rules() => SpellEffectRule.Parse(List).ToDictionary(r => r.AbilityId);

    static void Eq<T>(T want, T got, string what)
    {
        if (!EqualityComparer<T>.Default.Equals(want, got)) throw new Exception($"{what}: {got}, expected {want}");
    }

    // the numbers a test wants drawn, in turn
    static Func<int, int> Draw(params int[] numbers)
    {
        var left = new Queue<int>(numbers);
        return n => left.Dequeue() is int x && x < n ? x : throw new Exception($"{n} sides can't roll that");
    }

    public static void Reading()
    {
        var r = Rules();
        Eq(16, r.Count, "every entry read");
        Eq((2, 2, false), (r[75].BaseHits, r[75].ExtraHits.Length, r[75].RandomTargets), "hits on the same targets");
        Eq((8, true, true), (r[189].BaseHits, r[189].RandomTargets, r[189].PicksTargets), "hits on random targets");
        Eq((15, false, 24, true), (r[311].MpShare, r[311].MpOfMax, r[311].OnlyCondition, r[311].OwnAmount), "a share of MP on one status");
        Eq((true, false, false), (r[130].Single, r[130].ChangesStatus, r[130].Scales), "an ability the game repeats");
        foreach (var bad in new[] { @"[{""ability_id"": 1, ""hits"": {""bse"": 2}}]", @"[{""ability_id"": 1, ""status"": ""two""}]",
                                    @"[{""ability_id"": 1, ""keep"": 0}]", @"[{""ability_id"": 1, ""times"": {""own_hp"": ""speed""}}]", @"{}" })
        {
            bool read = true;
            try { SpellEffectRule.Parse(bad); } catch (FormatException) { read = false; }
            Eq(false, read, bad);
        }
    }

    public static void Math()
    {
        var r = Rules();
        Eq("2 3 4", string.Join(" ", new[] { 84, 83, 35 }.Select(x => r[75].Strikes(Draw(x)))), "one more hit for each threshold over the roll");
        Eq(1, r[90].Strikes(Draw()), "no roll without thresholds");
        Eq((2, false), (r[7194].Strikes(Draw()), r[7194].PicksTargets), "two hits on the same targets");
        Eq((true, 1000, 999), (r[7210].OwnAmount, r[7210].Amount(0, 0, 50, 50, 9999), r[7210].Amount(0, 0, 0, 0, 999)), "a set amount");
        Eq("5,0,3", string.Join(",", r[189].Spread(3, Draw(0, 2, 0, 0, 2, 0, 2, 0))), "each attack picks its target");
        Eq("1,3", string.Join(",", r[334].Stay(new[] { false, false, false, false }, Draw(1, 0, 1, 0))), "each target stays one time in two");
        Eq("1", string.Join(",", r[311].Stay(new[] { false, true, false }, Draw())), "only the targets with the status");

        int[] ids = { 3, 6, 8 };
        var rolls = r[90].StatusRolls(2, Draw(0, 1, 1, 5, 0, 4, 0, 2));   // unit then status, four times
        Eq("6,8", string.Join(",", r[90].Pick(ids, rolls[0]).OrderBy(x => x)), "four draws: the first unit's");
        Eq("8", string.Join(",", r[90].Pick(ids, rolls[1])), "and the second's");
        Eq(0, r[90].Pick(ids, new int[0]).Length, "a unit no draw named gets nothing");
        rolls = r[108].StatusRolls(2, Draw(2, 3));
        Eq("8|3", string.Join("|", rolls.Select(x => string.Join(",", r[108].Pick(ids, x)))), "one status for each target");
        rolls = r[230].StatusRolls(2, Draw(0, 3));
        Eq("3,6,8|", string.Join("|", rolls.Select(x => string.Join(",", r[230].Pick(ids, x)))), "all of them, one time in four");
        Eq(null, r[75].StatusRolls(2, Draw()), "no rule about statuses: all of them");

        Eq((int?)487, r[218].Amount(20000, 0, 0, 0, 32000), "steps / 41");
        Eq((int?)32000, r[218].Amount(9000000, 0, 0, 0, 32000), "up to the game's limit");
        Eq((int?)2100, r[335].Amount(0, 50, 0, 0, 32000), "level x 42");
        Eq((int?)93, r[311].Amount(0, 0, 100, 999, 32000), "15/16 of the MP it has");
        Eq((int?)null, r[95].Amount(1, 1, 1, 1, 9999), "the ability's own power");

        // 2 x Stamina 50 at half HP: 100 x (5 + 1) / (10 + 1) = 54; 1000 x 54 / 64 + 1
        Eq(844, r[139].Scale(1000, false, 30, 50, 1300, 2600), "the caster's HP and Stamina");
        Eq((2000, 1000), (r[95].Scale(1000, true, 1, 1, 1, 1), r[95].Scale(1000, false, 1, 1, 1, 1)), "twice on a human");
        Eq((25, 0), (r[373].Scale(103, false, 1, 1, 1, 1), r[373].Scale(0, true, 1, 1, 1, 1)), "a quarter, and nothing of nothing");
    }

    // each value: the game's own factors, times the correction, against the SNES's 1 + steps / 2
    public static void Increments()
    {
        Eq(1.0, DamageIncrementRules.Factor(0), "nothing");
        Eq(1.0, DamageIncrementRules.Factor(0, 2), "a critical hit alone: the game's x2 stands");
        Eq(2.5, 1.5 * 2 * DamageIncrementRules.Factor(0, 1, 2), "Berserk and a critical hit");
        Eq(3.0, 2.0 * 2 * DamageIncrementRules.Factor(0, 2, 2), "a jump with a spear and a critical hit");
        Eq(1.5, DamageIncrementRules.Factor(1), "one step the game does not apply");
        Eq(2.5, 1.5 * DamageIncrementRules.Factor(2, 1), "Berserk under a grip of two steps");
        Eq(4132 + 4999 * 255 / 256, DamageIncrementRules.LostHp(4132 + 5998, 4999, 1, 31), "lost HP counts once, with the hit's roll");
        Eq(8264 + 2 * 4999 * 224 / 256, DamageIncrementRules.LostHp(8264 + 5998, 4999, 2, 0), "a critical hit doubles it");
        Eq(4132, DamageIncrementRules.LostHp(4132, 0, 1, 5), "no HP lost");
    }

    public static void Dice()
    {
        Eq("1 1", string.Join(" ", SnesDiceRules.Faces(2, 0, 0)), "two dice of one number");
        Eq("4 4", string.Join(" ", SnesDiceRules.Faces(2, 0x9F, 0)), "15 and $90 left of a division by six");
        Eq("6 6 3", string.Join(" ", SnesDiceRules.Faces(3, 0x5B, 20)), "the third by the timer");
        var seen = new int[7];
        for (int n = 0; n < 256; n++) seen[SnesDiceRules.Faces(2, n, 0)[1]]++;
        Eq("48 48 48 48 32 32", string.Join(" ", seen.Skip(1)), "5 and 6 come up less often");
        Eq(3 * 3 * 2 * 40, SnesDiceRules.Damage(new[] { 3, 3 }, 40), "nothing more for a pair");
        Eq(216 * 6 * 2 * 40, SnesDiceRules.Damage(new[] { 6, 6, 6 }, 40), "three alike");
    }
}
