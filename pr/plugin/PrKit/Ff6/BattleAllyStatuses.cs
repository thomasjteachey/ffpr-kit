using System;
using System.Collections.Generic;
using Last.Battle;
using Last.Defaine;
using UnityEngine;
using InputKey = Il2CppSystem.Input.Key;

namespace PrKit.Ff6
{
    public sealed class BattleAllyStatuses : Feature
    {
        readonly Func<bool> isActive;
        readonly List<(ConditionType Type, string Label)> conditions = new();
        readonly List<string> lines = new();
        bool held;
        GUIStyle style;

        public bool IsVisible => held && lines.Count != 0;

        public BattleAllyStatuses(Func<bool> isActive, IReadOnlyDictionary<string, string> labels)
        {
            this.isActive = isActive;
            foreach (var entry in labels)
                if (Enum.TryParse<ConditionType>(entry.Key, true, out var type) && !string.IsNullOrWhiteSpace(entry.Value))
                    conditions.Add((type, entry.Value));
        }

        public override void Update()
        {
            try
            {
                var battle = isActive() ? BattlePlugManager.Instance() : null;
                bool pressed = battle != null && battle.IsBattle() && SelectHeld();
                if (pressed && (!held || Time.frameCount % 6 == 0)) Refresh(battle);
                held = pressed;
            }
            catch (Exception e)
            {
                held = false;
                Hooks.WarnOnce("battle-ally-status", e);
            }
        }

        static bool SelectHeld()
        {
            try
            {
                if (MenuKeys.Held(InputKey.Select)) return true;
            }
            catch (Exception) { }
            // The game's binding may miss the controller's Select button on Steam Deck.
            try { return UnityEngine.InputSystem.Gamepad.current?.selectButton?.isPressed == true; }
            catch (Exception) { return false; }
        }

        void Refresh(BattlePlugManager battle)
        {
            lines.Clear();
            var players = battle?.GetPlayerUnits();
            if (players == null) return;
            var active = new List<string>();
            foreach (var unit in players)
            {
                var player = unit?.TryCast<global::BattlePlayerData>();
                if (player == null) continue;
                active.Clear();
                var confirmed = unit.BattleUnitDataInfo?.GetConfirmedConditionType();
                foreach (var (type, label) in conditions)
                    if (confirmed != null && confirmed.Contains(type)) active.Add(label);
                lines.Add($"{player.ownedCharacterData?.Name ?? "?"}: {(active.Count == 0 ? "-" : string.Join(", ", active))}");
            }
        }

        public string Describe()
        {
            Refresh(BattlePlugManager.Instance());
            return string.Join(" | ", lines);
        }

        public override void OnGUI()
        {
            if (!IsVisible) return;
            try
            {
                if (style == null)
                {
                    style = new GUIStyle { alignment = TextAnchor.UpperLeft, wordWrap = false };
                    style.normal.textColor = Color.white;
                }
                style.fontSize = Math.Max(14, Screen.height / 40);
                var text = new GUIContent(string.Join("\n", lines));
                var size = style.CalcSize(text);
                float padding = style.fontSize * 0.6f;
                var box = new Rect(Screen.width * 0.02f, Screen.height * 0.03f, size.x + padding * 2, size.y + padding * 2);
                GUI.Box(box, "");
                GUI.Box(box, "");
                GUI.Label(new Rect(box.x + padding, box.y + padding, size.x, size.y), text, style);
                Hooks.NoteOnce("battle-ally-status-shown", () => $"ally statuses shown (Select held): {string.Join(" | ", lines)}");
            }
            catch (Exception e) { Hooks.WarnOnce("battle-ally-status-gui", e); }
        }
    }
}
