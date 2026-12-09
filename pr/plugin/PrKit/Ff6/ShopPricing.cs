using System.Collections.Generic;
using HarmonyLib;
using Last.Data;

namespace PrKit.Ff6
{
    public static class ShopPricing
    {
        static IReadOnlyDictionary<int, int> buyMultipliers;

        public static void Patch(Harmony harmony, IReadOnlyDictionary<int, int> multipliers)
        {
            if (multipliers.Count == 0) return;
            buyMultipliers = multipliers;
            Hooks.Patch(harmony, typeof(ShopProductData), nameof(ShopProductData.SetData),
                typeof(ShopPricing), prefix: nameof(ApplyBuyMultiplier));
        }

        // The purchase and the shop list both use this product's initialized buy price.
        static void ApplyBuyMultiplier(int productId, ref int buy)
        {
            if (buy > 0 && buyMultipliers.TryGetValue(productId, out int multiplier) &&
                multiplier > 1 && buy <= int.MaxValue / multiplier)
                buy *= multiplier;
        }
    }
}
