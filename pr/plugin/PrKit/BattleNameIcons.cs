using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Management;
using KeyBanner = Last.UI.KeyInput.BattleCommandMessageController;

namespace PrKit
{
    // Icons in front of an act's name in the battle banner (the top window naming what a unit does), as the SNES
    // prints a spell's white/black/grey dot there: its name's first character. The Pixel Remaster's menu names
    // carry the icon as a leading tag (MSG_MAGIC_NAME_10 "<IC_BMGC>Fire"), and the banner can draw one:
    // BattleCommandMessageController.SetMessage parses a leading tag with IconTextUtility and sets its
    // IconTextView's image. But the banner is filled from BattleUIManager.SetCommadnMessage(messageId) through
    // BattleSystemMessageProvider.ConvertMessage, whose text arrives without the tag (decompiled FF V, same engine:
    // tools/decomp_ff5/all Last.UI.BattleUIManager.c, Last.Battle.ActFunctionProvider.c ViewMessage, which picks
    // the content's mes_id_battle, else its mes_id_name). Here: the message id is remembered, and when the
    // banner's text is that message without its leading tag, and the tag is one the mod lists, the tag goes back in
    // front, so the game's own SetMessage draws the icon.
    //   PrKit.BattleNameIcons.Tags.UnionWith(new[] { "<IC_WMGC>", "<IC_BMGC>", "<IC_IMGC>" });
    //   PrKit.BattleNameIcons.Apply(harmony);
    // No tags listed: nothing changes. Harness "nameicons" reports the last banner.
    public static class BattleNameIcons
    {
        public static readonly HashSet<string> Tags = new HashSet<string>();   // the leading icon tags to keep
        public static string Last = "no banner yet";
        public static int Shown;

        static bool applied;
        static string pendingId;

        public static void Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return;
            applied = true;
            bool a = Hooks.Patch(h, typeof(Last.UI.BattleUIManager), "SetCommadnMessage", typeof(BattleNameIcons),
                prefix: nameof(Id_Prefix));
            bool b = Hooks.Patch(h, typeof(KeyBanner), "SetMessage", typeof(BattleNameIcons), prefix: nameof(Banner_Prefix));
            Kit.Info($"{logTag} battle name icons: {(a && b ? "in" : "NOT in")} ({string.Join(" ", Tags)})");
            Harness.Register("nameicons", _ => $"nameicons: {Last} (shown {Shown})",
                "nameicons: the last battle banner, its message id and whether its icon went back in");
        }

        public static void Id_Prefix(string messageId) => pendingId = messageId;

        public static void Banner_Prefix(ref string message)
        {
            var id = pendingId;
            pendingId = null;
            if (Tags.Count == 0 || string.IsNullOrEmpty(id) || string.IsNullOrEmpty(message)) return;
            try
            {
                var raw = MessageManager.Instance?.GetMessage(id, false);
                string tag = LeadingTag(raw);
                if (tag == null) { Last = $"{id}: '{message}', no icon in its name"; return; }
                if (message.StartsWith("<IC_", StringComparison.Ordinal)) { Last = $"{id}: '{message}' has its icon already"; return; }
                if (!Tags.Contains(tag)) { Last = $"{id}: {tag} not listed"; return; }
                if (raw.Substring(tag.Length).Trim() != message.Trim()) { Last = $"{id}: '{message}' isn't its name '{raw}'"; return; }
                message = tag + message;
                Shown++;
                Last = $"{id}: {message}";
                Hooks.NoteOnce("kit-name-icons", () => "[kit] battle name icon: " + Last);
            }
            catch (Exception e) { Hooks.WarnOnce("BattleNameIcons.Banner", e); }
        }

        static string LeadingTag(string s)
        {
            if (s == null || !s.StartsWith("<IC_", StringComparison.Ordinal)) return null;
            int end = s.IndexOf('>');
            return end < 0 ? null : s.Substring(0, end + 1);
        }
    }
}
