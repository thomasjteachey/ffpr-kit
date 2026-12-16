using Last.Management;
using Last.Systems;

namespace PrKit.Ff6
{
    public static class HarnessShop
    {
        public static void Register() =>
            Harness.Register("shopbuy", Buy, "shopbuy <content id> [buy]: read the open shop's product and optionally buy one");

        static string Buy(string[] args)
        {
            if (args.Length == 0 || !int.TryParse(args[0], out int id))
                return "error: shopbuy <content id> [buy]";
            var shop = ShopUIManager.Instance;
            if (shop == null || !shop.IsOpen || shop.controller?.productDataList == null)
                return "shopbuy: waiting for shop products";

            foreach (var product in shop.controller.productDataList)
            {
                if (product.ContentId != id) continue;
                string result = $"shopbuy: {product.ProductName} content {id}, product {product.ProductId}, listed {product.Buy}, sell {product.Sell}";
                if (args.Length == 1 || args[1] != "buy") return result;
                var user = UserDataManager.Instance();
                int beforeGil = user.OwendGil;
                int beforeCount = user.SearchOwnedItem(id)?.Count ?? 0;
                if (!ShopUtility.BuyItem(product, 1)) return $"error: {result}, purchase rejected";
                int received = (user.SearchOwnedItem(id)?.Count ?? 0) - beforeCount;
                return $"{result}, charged {beforeGil - user.OwendGil}, received {received}";
            }

            return $"shopbuy: content {id} absent from the open shop";
        }
    }
}
