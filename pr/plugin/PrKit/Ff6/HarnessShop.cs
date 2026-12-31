using Last.Management;
using Last.Systems;

namespace PrKit.Ff6
{
    public static class HarnessShop
    {
        public static void Register()
        {
            Events.SnesEventStory.ShopWares = Wares;
            Events.SnesEventStory.ShopBuy = id =>
            {
                string said = Buy(new[] { id.ToString(), "buy" });
                return said.Contains(", received 1") ? null : said;
            };
            Harness.Register("shopbuy", Buy, "shopbuy <content id> [buy]: read the open shop's product and optionally buy one");
            Harness.Register("shopopen", Open, "shopopen <product group>: open that shop on the field, as its keeper would");
            Harness.Register("shoplist", _ => List(), "shoplist: the open shop's wares: content id, name, price");
        }

        // the open shop's wares, "content:price ..."; "" while it opens, null when none is open
        static string Wares()
        {
            var shop = ShopUIManager.Instance;
            if (shop == null || !shop.IsOpen) return null;
            var told = new System.Collections.Generic.List<string>();
            if (shop.controller?.productDataList is { } wares) foreach (var p in wares) told.Add($"{p.ContentId}:{p.Buy}");
            return string.Join(" ", told);
        }

        static string Open(string[] args) =>
            args.Length == 1 && int.TryParse(args[0], out int group)
                ? $"shopopen: product group {group}, the game answers {(global::Last.Interpreter.Instructions.SystemCall.Current.OpenShopCommon(group, true))}"
                : "error: shopopen <product group>";

        static string List()
        {
            var shop = ShopUIManager.Instance;
            if (shop == null || !shop.IsOpen || shop.controller?.productDataList == null) return "shoplist: no shop open";
            var wares = new System.Collections.Generic.List<string>();
            foreach (var p in shop.controller.productDataList) wares.Add($"{p.ContentId} {p.ProductName} {p.Buy}");
            return $"shoplist: {wares.Count} wares: {string.Join("; ", wares)}";
        }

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
