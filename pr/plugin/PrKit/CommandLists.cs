#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Battle;
using Last.Data.Master;
using Last.Data.User;
using Last.Management;
using UnityEngine;

namespace PrKit
{
    // Keeps every character's battle commands as their row says. The game writes a character's list once, when they join (and
    // into the save), so a port whose commands change with the story (SwitchRows on character_status), or that is updated in a
    // running game, would keep the old ones. A port's combat.json asks for it:
    //   "command_lists": {"by_job": {"<character_status>": {"<job>": [command, ..]}}}
    // by_job: a character who has other commands in another job than the row's. Everyone else follows command_id1-6 of the
    // row. Checked on the field twice a second and when a battle begins; never inside one. Harness: `commandlists`.
    public static class CommandLists
    {
        public const string Setting = "command_lists";

        static readonly PortRule rule = new PortRule("command lists", Setting);
        static readonly Dictionary<(int Character, int Job), int[]> byJob = new Dictionary<(int, int), int[]>();
        static bool on;
        static float next;

        public static string State => rule.State;

        public static void Start() => rule.Start(() =>
        {
            if (CombatRules.PortSetting(Setting) is not { ValueKind: JsonValueKind.Object } data) return $"{Setting} is no object";
            byJob.Clear();
            if (data.TryGetProperty("by_job", out var characters))
                foreach (var c in characters.EnumerateObject())
                    foreach (var j in c.Value.EnumerateObject())
                        byJob[(int.Parse(c.Name), int.Parse(j.Name))] = j.Value.EnumerateArray().Select(x => x.GetInt32()).ToArray();
            on = true;
            Harness.Register("commandlists", _ => "commandlists: " + string.Join("; ", Owned().Select(c => $"{c.Name} job {c.JobId} [{string.Join(" ", Now(c))}]")),
                "commandlists: every character's battle commands");
            return null;
        });

        static IEnumerable<OwnedCharacterData> Owned()
        {
            var list = UserDataManager.Instance()?.OwnedCharacterList;
            return list == null ? Enumerable.Empty<OwnedCharacterData>() : list.ToArray().Where(c => c != null);
        }

        static List<int> Now(OwnedCharacterData c)
        {
            var ids = new List<int>();
            if (c.CommandList != null) foreach (var x in c.CommandList) if (x != null) ids.Add(x.Id);
            return ids;
        }

        static int[] Wanted(OwnedCharacterData c)
        {
            if (byJob.TryGetValue((c.characterStatusId, c.JobId), out var own)) return own;
            var row = Master.Get<CharacterStatus>(c.characterStatusId);
            return row == null ? null : new[] { row.CommandId1, row.CommandId2, row.CommandId3, row.CommandId4, row.CommandId5, row.CommandId6 }.Where(i => i > 0).ToArray();
        }

        public static void Update()
        {
            if (!on || Time.realtimeSinceStartup < next || !Master.Ready || BattlePlugManager.Instance()?.IsBattle() == true) return;
            next = Time.realtimeSinceStartup + 0.5f;
            Sync();
        }

        public static void Sync()
        {
            foreach (var c in Owned())
            {
                var wanted = Wanted(c);
                var now = Now(c);
                if (wanted == null || wanted.Length == 0 || wanted.SequenceEqual(now)) continue;
                var rows = wanted.Select(i => Master.Get<Command>(i)).Where(r => r != null).ToList();
                if (rows.Count != wanted.Length || c.CommandList == null) { Hooks.WarnOnce("command lists", new Exception($"{c.Name}: no row for a command of {string.Join(" ", wanted)}")); continue; }
                c.CommandList.Clear();
                foreach (var r in rows) c.CommandList.Add(r);
                Kit.Info($"[command lists] {c.Name}: {string.Join(" ", now)} -> {string.Join(" ", wanted)}");
            }
        }
    }
}
#endif
