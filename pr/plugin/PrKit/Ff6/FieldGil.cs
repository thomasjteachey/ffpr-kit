using Last.Management;

namespace PrKit.Ff6
{
    internal static class FieldGil
    {
        // The native field RemoveGil takes a product group. Literal awards use the inventory client.
        internal static int Award(int amount)
        {
            new OwnedItemClient().AddGil(amount);
            return UserDataManager.Instance()?.OwendGil ?? 0;
        }

        internal static bool TrySpend(int amount, out int? balance)
        {
            var data = UserDataManager.Instance();
            bool paid = amount >= 0 && data != null && data.OwendGil >= amount;
            if (paid)
                new OwnedItemClient().RemoveGil(amount);
            balance = data?.OwendGil;
            return paid;
        }
    }
}
