#if PRKIT_PORTS
using System;
using System.Text.Json;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Il2CppSystem.Input;
using Last.Battle;
using Last.Data.Master;
using Last.UI;
using Last.UI.KeyInput;

namespace PrKit.Ff4
{
    // The SNES's X in the battle's command window where a mod gave it a use: the fighter's turn goes by without an act.
    // "pass_turn" of the port's "ff4_battle": {"command": 1, "ability": 226}, an ability that does nothing, as that command's.
    // The key is the game's own menu key, which its command window leaves alone.
    public static class SnesPassTurn
    {
        static int command, ability;
        static bool spent;               // a press lasts some frames, and the next fighter's window can be open by then
        static int seen;                 // the frame the window last ran: a key down since before it opened isn't a press in it

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("pass_turn") is not JsonElement r) return "none";
            (command, ability) = (SnesBattle.Number(r, "command"), SnesBattle.Number(r, "ability"));
            return new HookGroup(h, typeof(SnesPassTurn), "FF IV pass a turn")
                .Add(typeof(BattleCommandSelectController), "NormalUpdate", postfix: nameof(Update_Postfix)).Apply().ToString();
        }

        public static void Update_Postfix()
        {
            try
            {
                bool open = UnityEngine.Time.frameCount - seen <= 5, down = MenuKeys.Held(Key.Menu);
                seen = UnityEngine.Time.frameCount;
                if (!open || !down) { spent = down; return; }
                if (spent) return;
                spent = true;
                var who = BattleUIManager.Instance?.GetSelectedTarget();
                var menu = UnityEngine.Object.FindObjectOfType<BattleMenuController>();
                var (c, a) = (PrKit.Master.Get<Command>(command), PrKit.Master.Get<Ability>(ability));
                if (who == null || menu == null || menu.IsPause || menu.IsSpecialHelpPause || menu.IsAuto || c == null || a == null)
                {
                    SnesBattle.Tell(() => $"no turn passed: {Harness.Who(who)}, menu {(menu == null ? "none" : $"pause {menu.IsPause} help {menu.IsSpecialHelpPause} auto {menu.IsAuto}")}, command {c?.Id}, ability {a?.Id}");
                    return;
                }
                var self = new Il2CppReferenceArray<BattleUnitData>(1);
                self[0] = who;
                var abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
                abilities.Add(a);
                var acts = new Il2CppSystem.Collections.Generic.List<BattleActData>();
                acts.Add(new BattleActData(who, self, c, abilities, BattleActData.ActType.Normal, BattleActData.TargetType.SingleMember, BattleActData.ArmType.Right));
                menu._CommandSelectingInit_b__73_0(acts);        // what the window does once an act is chosen
                SnesBattle.Tell(() => $"{Harness.Who(who)} passes");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 pass turn", e); }
        }
    }
}
#endif
