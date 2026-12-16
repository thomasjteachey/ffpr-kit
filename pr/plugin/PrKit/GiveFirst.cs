#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Management;

namespace PrKit
{
    // SysCall "KIT:get <content>[><content>...]": a progressive reward. Gives the first content of the chain the party
    // lacks (the last when it has them all), through the engine's own GetItem instruction (External.Item.GetItem,
    // run with the call's own operands set to the pick and put back): spells and items alike, as a script's GetItem. Writes the given content's name to LearnAbility.PickedNameKey for the
    // script's line after it (Tag ITEM_N PRKIT_LEARN_PICKED). Any kit plugin answers it: only a port's scripts write it.
    public static class GiveFirst
    {
        public const string Command = "KIT:get";
        static bool enabled;

        public static void Enable(Harmony h)
        {
            if (enabled) return;
            enabled = true;
            SysCalls.Register(h, Command, (args, mc) => { Kit.Info("[kit] " + Run(args, mc)); return 0; });
        }

        // a content the party has (PartyContent: an item held or worn, a spell or ability known); no such content: skip it
        static bool Has(int content) => PartyContent.Know(content) ?? Master.Get<Last.Data.Master.Content>(content) == null;

        static bool IsAbility(Last.Data.Master.Content c) => c.TypeId == (int)Last.Defaine.Content.ContentType.Ability;

        public static string Run(string[] args, Last.Interpreter.MainCore mc)
        {
            if (args.Length == 0) return Command + ": no content";
            var chain = args[0].Split('>');
            string pick = chain[chain.Length - 1];
            foreach (var step in chain)
                if (int.TryParse(step, out int sc) && !Has(sc)) { pick = step; break; }
            if (!int.TryParse(pick, out int content)) return $"{Command} {args[0]}: '{pick}' is not a content id";
            var c = Master.Get<Last.Data.Master.Content>(content);
            if (c == null) return $"{Command} {args[0]}: no content {content}";
            var iv = mc?.op?.iValues;
            if (iv == null || iv.Length < 2) return $"{Command} {args[0]}: no operands to give {content} with";
            int was0 = iv[0], was1 = iv[1];
            iv[0] = content;
            iv[1] = 1;
            try { Last.Interpreter.Instructions.External.Item.GetItem(mc); }
            finally { iv[0] = was0; iv[1] = was1; }
            if (c.MesIdName != null) GameText.Set(LearnAbility.PickedNameKey, GameText.Get(c.MesIdName) ?? c.MesIdName);
            return $"{Command} {args[0]} -> {content}{(IsAbility(c) ? $" (ability {c.TypeValue}; party has it: {Has(content)})" : "")}";
        }
    }
}
#endif
