#if FF4_BUILD || FF5_BUILD || FF6_BUILD   // test-only harness parts: the SNES-era games' builds
using System;
using System.Collections.Generic;
using System.Linq;
using Last.Management;

namespace PrKit
{
    // The harness's `fixture`: put a running game at a point of the story through the game's own calls, so a test
    // (or a screenshot) shows what a player there would have: the party of that point, their levels, gear and jobs,
    // and the story flags of the place. Every step is the engine's (Last.*), so it serves each Pixel Remaster; which
    // characters, levels, items and flags make up a story point is the caller's data (a batch's steps).
    //   fixture                              the party: status id, name, level, job, HP/MP, equipment
    //   fixture join ID [ID ...]             characters (status ids) join the active party (SystemCall.JoinCharacter)
    //   fixture leave ID [ID ...]            characters leave it (the last one stays)
    //   fixture level ID|party LV            experience added (OwnedCharacterClient.AddExp) until that level: the game's
    //                                        own level-ups, so HP, MP and stats grow as they would in play
    //   fixture give CONTENT COUNT [...]     items into the inventory (OwnedItemClient.AddOwnedItem, content ids)
    //   fixture gil N                        the party's gil is N (a price it can or can't pay)
    //   fixture name ID NAME                 a character's name, as the naming window would set it
    //   fixture spells                       the spells the party has learned, as the game keeps them (read only)
    //   fixture optimize ID|party            the game's own Optimize (SetStrongestEquip) from the inventory
    //   fixture job ID JOB [ABP]             a job released and taken (ReleaseJob + SwitchJob; FF V), with that much ABP
    //   fixture jobs                         the released jobs (the game's list: crystals, events; read only)
    //   fixture learn ID ABILITY [...]       abilities learned (OwnedCharacterClient.LearningAbility)
    //   fixture abilities ID|party           the learned abilities as the game keeps them (read only)
    //   fixture flags CAT:I=V [...]          story flags / variables (DataStorage: ScenarioFlag1-4, TreasureFlag1-4, ...)
    //   fixture vehicle ID X Y               a vehicle on a cell of this map (the scripts' SetVehicle), for `mount` to board
    //   fixture mount NAME                   onto a vehicle (the event call GetOn<NAME>, without its animation if it has one)
    //   fixture dismount                     off a chocobo or ship (the event call with no animation)
    //   fixture heal                         the party's HP and MP full
    //   fixture cure ID|party [CONDITION..]  their lasting conditions off (all, or these ConditionTypes: 607 Magitek armor), as the
    //                                        scripts' RemoveCondition does
    //   fixture saves LIST                   the mod's current save list gets that list's saves (ModSaves; a sandbox only)
    // Test runs only (a test run never saves); nothing calls it in a player's game.
    public static class HarnessFixture
    {
        static bool registered;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("pace", Pace, "pace [KEY1 KEY2 [frames [seconds]]]: walk back and forth (up/down, 24 frames each way) " +
                "until the place's own random encounter starts or the time is up (90 s)");
            Harness.Register("fixture", Run,"fixture [join|leave ID.. | level ID|party LV | give CONTENT COUNT.. | gil N | name ID NAME | optimize ID|party | " +
                "job ID JOB | spells | learn ID ABILITY.. | abilities ID|party | flags CAT:I=V.. | heal | hurt [HP] | hurt ID|party HP MP [CONDITION..] | cure ID|party [CONDITION..] | items CONTENT.. | vehicles | mount NAME | dismount | saves LIST]: put the game at a story point through its own calls " +
                "(party, levels by experience, items, Optimize, jobs, flags); items: how many of each content the party holds, " +
                "and its gil (read only; gil N sets it); vehicles: the save's vehicles as the game stores them (read only); no argument: the party");
        }

        static List<Last.Data.User.OwnedCharacterData> Owned() => PartyRecords.Met();

        internal static List<Last.Data.User.OwnedCharacterData> Party()
        {
            var udm = UserDataManager.Instance();
            var party = udm?.GetOwnedCharactersClone(false);
            return party == null ? new List<Last.Data.User.OwnedCharacterData>() : party.ToArray().Where(c => c != null).ToList();
        }

        // "party" or a status id -> the owned characters it names
        static List<Last.Data.User.OwnedCharacterData> Pick(string who)
        {
            if (who == "party") return Party();
            if (!int.TryParse(who, out int status)) return null;
            return Owned().Where(c => c.characterStatusId == status).ToList();
        }

        // the character's learned abilities as the game keeps them (OwnedCharacterData.LearningAbilitys)
        internal static List<int> Learned(Last.Data.User.OwnedCharacterData c)
        {
            var list = new List<int>();
            var l = c?.LearningAbilitys;
            if (l != null) for (int i = 0; i < l.Count; i++) list.Add(l[i]);
#if FF4_BUILD
            // (no jobs here: that list stays empty. A spell is known when it is owned: its skill has no steps, the most is 0)
            if (c?.OwnedAbilityList != null)
                foreach (var a in c.OwnedAbilityList)
                    if (a?.Ability != null && !list.Contains(a.Ability.Id)) list.Add(a.Ability.Id);
#endif
            return list;
        }

        static List<int> Conditions(Last.Data.User.OwnedCharacterData c)
        {
            var list = new List<int>();
            var l = c?.Parameter?.CurrentConditionList;
            if (l != null) foreach (var x in l) if (x != null) list.Add(x.ConditionType);
            return list;
        }

        static string Describe()
        {
            var party = Party();
            if (party.Count == 0) return "fixture: no party (start or load a game first)";
            return "fixture: party " + string.Join("; ", party.Select(c =>
            {
                var p = c.Parameter;
                var ids = new List<int>();
                if (c.EquipmentData != null)
                    foreach (var kv in c.EquipmentData)
                        if (kv.Value != null) ids.Add(kv.Value.ContentId);
                var eq = string.Join(",", ids);
                return $"{c.characterStatusId} {c.Name} Lv{p?.ConfirmedLevel()} job {c.JobId} HP {p?.CurrentHP}/{p?.ConfirmedMaxHp()} " +
                       $"MP {p?.CurrentMP}/{p?.ConfirmedMaxMp()} equip [{eq}] exp {c.CurrentExp}";
            }));
        }

        internal static void Join(int status)
        {
#if FF6_BUILD
            Last.Interpreter.Instructions.SystemCall.Current.JoinCharacter(status, -1, Last.Defaine.User.CorpsId.Front, true, false, false);
#else
            Last.Interpreter.Instructions.SystemCall.Current.JoinCharacter(status, -1, Last.Defaine.User.CorpsId.Front, true, false);
#endif
        }

        internal static void Leave(int status)
        {
#if FF6_BUILD
            Last.Interpreter.Instructions.SystemCall.Current.SecedeCharacter(status, false);
#else
            Last.Interpreter.Instructions.SystemCall.Current.SecededCharacter(status, false);
#endif
        }

        // a game's own way to put a party together (characters a plain join doesn't bring, places of their own); false: not
        // this one, the plain way
        internal static Func<IReadOnlyList<int>, bool> Arranging;

        // The party is these, in this order, and nobody else; all well
        internal static void Arrange(IReadOnlyList<int> want)
        {
            if (Arranging?.Invoke(want) != true) Put(want);
            Cure();
        }

        internal static void Put(IReadOnlyList<int> want)
        {
            foreach (int who in Party().Select(c => c.characterStatusId).Except(want).ToList()) Leave(who);
#if FF5_BUILD
            // the remaster keeps who walks for the party by their place, and its calls want somebody there
            if (Last.Map.SaveMapManager.Instance?.SaveData is { } map) map.PlayableCharacterCorpsId = 0;
#endif
            var places = PartyRecords.Places();
            foreach (int who in want.Except(places).ToList()) Join(who);
            var corps = Last.Management.CorpsClient.Instance();
            for (int i = 0; i < places.Count; i++)
                if (i < want.Count) corps.Set(i, Owned().Find(o => o.characterStatusId == want[i]).Id, Last.Defaine.User.CorpsId.Front);
                else corps.Remove(i);
        }

        // everybody well: no condition, HP and MP full
        static void Cure()
        {
            var chars = new OwnedCharacterClient();
            foreach (var c in Party())
            {
                foreach (var k in c.Parameter?.CurrentConditionList?.ToArray() ?? Array.Empty<Last.Data.Master.Condition>())
                    if (k != null) chars.RemoveCondition(c.Id, k.Id);
                chars.AddHp(c.Id, 99999);
                chars.AddMp(c.Id, 9999);
            }
        }

        // knocked out, as a fight or a script leaves one (the scripts' condition 5 takes the HP too)
        internal static void KnockOut(int status)
        {
            if (Party().Find(c => c.characterStatusId == status) is { } c)
                Last.Interpreter.Instructions.External.Character.AddCondition(c.Id, (int)Last.Defaine.ConditionType.UnableFight);
        }

#if FF5_BUILD
        // the one who walks for the party on the field (the player's own choice in the menu)
        internal static void Lead(int status) => Last.Interpreter.Instructions.SystemCall.Current.ChangePlayableCharacterCommon(status);
#endif

        // a level at a time through the battle result's own provider (the one a won battle runs: its level-ups grow HP,
        // MP and stats and teach what a level teaches); AddExp alone only adds experience
        static string Level(Last.Data.User.OwnedCharacterData c, int target)
        {
            var provider = BattleResultProviderInstanceManager.Instance()?.GetCurrentProvider();
            if (provider == null) return $"{c.Name}: no battle result provider";
            int id = c.Id, start = c.Parameter.ConfirmedLevel(), guard = 0, still = 0;
            while (c.Parameter.ConfirmedLevel() < target && guard++ < 200)
            {
                int before = c.Parameter.ConfirmedLevel();
                var one = new Il2CppSystem.Collections.Generic.List<Last.Data.User.OwnedCharacterData>();
                one.Add(c);
                var result = provider.Genelate(one.Cast<Il2CppSystem.Collections.Generic.IEnumerable<Last.Data.User.OwnedCharacterData>>(),
                    Math.Max(1, c.GetNextExp()) * (1 + still), 0, new Il2CppSystem.Collections.Generic.List<Last.Data.DropItemData>(), null);
                // the levelled copy, as the result screen keeps it (Genelate alone moves the experience, not the stats)
                if (result?.CharacterList != null)
                    foreach (var row in result.CharacterList)
                        if (row?.AfterData != null && row.AfterData.Id == id) new OwnedCharacterClient().SetOwnedCharacter(row.AfterData);
                c = Owned().FirstOrDefault(o => o.Id == id) ?? c;
                still = c.Parameter.ConfirmedLevel() == before ? still + 1 : 0;      // (the result may take a part of it off)
                if (still > 3) return $"{c.Name}: stuck at Lv{before} (exp {c.CurrentExp}, next {c.GetNextExp()})";
            }
            return $"{c.Name} Lv{start}->{c.Parameter.ConfirmedLevel()} HP {c.Parameter.ConfirmedMaxHp()} MP {c.Parameter.ConfirmedMaxMp()}";
        }

        // pace: the player walks as a player hunting for a battle does, so the battle that comes is one the field's own
        // encounter table picked (its monsters, its background), not a chosen formation
        static float paceStart;
        static int paceNext, paceLeg;

        static string Pace(string[] a, int tick)
        {
            string k1 = a.Length > 1 ? a[0] : "up", k2 = a.Length > 1 ? a[1] : "down";
            int frames = a.Length > 2 && int.TryParse(a[2], out int f) && f > 0 ? f : 24;
            float limit = a.Length > 3 && float.TryParse(a[3], System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture, out float s) && s > 0 ? s : 90f;
            int now = UnityEngine.Time.frameCount;
            if (tick == 0)
            {
                paceStart = UnityEngine.Time.realtimeSinceStartup;
                paceNext = now;
                paceLeg = 0;
            }
            if (Last.Battle.BattlePlugManager.Instance()?.IsBattle() == true) return $"pace: battle after {paceLeg} legs";
            if (UnityEngine.Time.realtimeSinceStartup - paceStart > limit) return $"error: pace: no battle in {limit:0} s ({paceLeg} legs)";
            if (now >= paceNext)
            {
                // the way back is two thirds of the way out: the party drifts away from where it came in (a door or
                // stairs it arrived on would take it out of the room)
                int leg = paceLeg % 2 == 0 ? frames : Math.Max(1, frames * 2 / 3);
                var error = Harness.HoldKey(paceLeg % 2 == 0 ? k1 : k2, leg);
                if (error != null) return error;
                paceLeg++;
                paceNext = now + leg + 2;
            }
            return null;
        }

        static string VehicleCall(string verb, params string[] names)
        {
            var m = names.Select(n => HarmonyLib.AccessTools.Method(typeof(Last.Interpreter.Instructions.SystemCall.Current), n)).FirstOrDefault(x => x != null);
            if (m == null) return $"error: this game has no {names[0]}";
            try { return $"fixture {verb}: {m.Name} {m.Invoke(null, new object[] { null })}"; }
            catch (Exception e) { return $"error: {verb}: {(e.InnerException ?? e).Message}"; }
        }

        // off a vehicle without its animation; FF II-IV have the same call as "... without a change of music" (the game's spelling)
        internal static string Dismount() => VehicleCall("dismount", "GetOffTransportationBackground", "GetOffTransportationNotChnageBGM");

        static string Run(string[] a)
        {
            if (a.Length > 0 && a[0] == "saves") return a.Length == 2 ? ModSaves.TakeSaves(a[1]) : "error: fixture saves LIST";
            if (UserDataManager.Instance() == null) return "error: no game data (start or load a game first)";
            if (a.Length == 0) return Describe();
            var chars = new OwnedCharacterClient();
            switch (a[0])
            {
                case "join":
                case "leave":
                {
                    foreach (var arg in a.Skip(1))
                    {
                        if (!int.TryParse(arg, out int id) || id < 1) return $"error: '{arg}' is not a character status id";
                        bool inParty = Party().Any(c => c.characterStatusId == id);
                        if (a[0] == "join" && !inParty) Join(id);
                        if (a[0] == "leave" && inParty && Party().Count > 1) Leave(id);
                    }
                    return Describe();
                }
                case "level":
                {
                    if (a.Length != 3 || !int.TryParse(a[2], out int lv) || lv < 1 || lv > 255) return "error: fixture level ID|party LV";   // the game stops at its own highest
                    var who = Pick(a[1]);
                    if (who == null || who.Count == 0) return $"error: no owned character {a[1]}";
                    return "fixture level: " + string.Join("; ", who.Select(c => Level(c, lv)));
                }
                case "items":
                {
                    var udm = UserDataManager.Instance();
                    var counts = new List<string> { $"gil {udm.OwendGil}" };
                    foreach (var s in a.Skip(1))
                    {
                        if (!int.TryParse(s, out int content)) return $"error: '{s}' is not a content id";
                        // key items are in their own list
                        int n = udm.SearchOwnedItem(content)?.Count ?? 0;
                        if (n == 0 && udm.importantOwendItems != null && udm.importantOwendItems.TryGetValue(content, out var imp)) n = imp?.Count ?? 0;
                        counts.Add($"{content}x{n}");
                    }
                    return "fixture items: " + string.Join(" ", counts);
                }
                case "gil":
                {
                    if (a.Length != 2 || !int.TryParse(a[1], out int want) || want < 0) return "error: fixture gil N";
                    var udm = UserDataManager.Instance();
                    var client = new Last.Management.OwnedItemClient();
                    if (want > udm.OwendGil) client.AddGil(want - udm.OwendGil); else client.RemoveGil(udm.OwendGil - want);
                    return $"fixture gil: {udm.OwendGil}";
                }
                case "give":
                {
                    if (a.Length < 3 || a.Length % 2 == 0) return "error: fixture give CONTENT COUNT [CONTENT COUNT ...]";
                    var items = new OwnedItemClient();
                    var given = new List<string>();
                    for (int i = 1; i + 1 < a.Length; i += 2)
                    {
                        if (!int.TryParse(a[i], out int content) || !int.TryParse(a[i + 1], out int count) || count < 1)
                            return $"error: '{a[i]} {a[i + 1]}' is not CONTENT COUNT";
                        items.AddOwnedItem(content, count);
                        given.Add($"{content}x{count}");
                    }
                    return "fixture give: " + string.Join(" ", given);
                }
                case "name":
                {
                    var who = a.Length == 3 ? Pick(a[1]) : null;
                    if (who == null || who.Count == 0) return "error: fixture name ID NAME";
                    foreach (var c in who) c.Name = a[2];
                    return Describe();
                }
                case "optimize":
                {
                    var who = a.Length == 2 ? Pick(a[1]) : null;
                    if (who == null || who.Count == 0) return "error: fixture optimize ID|party";
                    foreach (var c in who) chars.SetStrongestEquip(c.Id);
                    return Describe();
                }
                case "job":
                {
                    int abp = 0;
                    if (a.Length < 3 || a.Length > 4 || !int.TryParse(a[2], out int job) || (a.Length > 3 && !int.TryParse(a[3], out abp)))
                        return "error: fixture job ID JOB [ABP]";
                    var who = Pick(a[1]);
                    if (who == null || who.Count == 0) return $"error: no owned character {a[1]}";
                    // released as a crystal releases it (the game's list of released jobs), then taken
                    var released = UserDataManager.Instance().ReleasedJobs;
                    var master = Master.Get<Last.Data.Master.Job>(job);
                    if (master == null) return $"error: no job {job}";
                    bool known = false;
                    foreach (var j in released) if (j != null && j.Id == job) known = true;
                    if (!known) released.Add(master);
                    foreach (var c in who)
                    {
                        chars.ReleaseJob(c.Id, job);
                        chars.SwitchJob(c.Id, job);
                        foreach (var own in c.OwnedJobDataList) if (abp > 0 && own != null && own.Id == job) own.CurrentProficiency = abp;   // its level follows
                    }
                    return Describe();
                }
                case "jobs":
                {
                    var ids = new List<int>();
                    foreach (var j in UserDataManager.Instance().ReleasedJobs) if (j != null) ids.Add(j.Id);
                    ids.Sort();
                    return $"fixture jobs: released [{string.Join(",", ids)}]";
                }
                case "spells":
                {
                    var list = UserDataManager.Instance().OwnedMagicList;
                    var ids = new List<int>();
                    if (list != null) foreach (var id in list) ids.Add(id);
                    ids.Sort();
                    return $"fixture spells: [{string.Join(",", ids)}]";
                }
                case "learn":
                {
                    if (a.Length < 3) return "error: fixture learn ID ABILITY [ABILITY ...]";
                    var who = Pick(a[1]);
                    if (who == null || who.Count == 0) return $"error: no owned character {a[1]}";
                    var learned = new List<string>();
                    foreach (var c in who)
                        foreach (var arg in a.Skip(2))
                            if (int.TryParse(arg, out int ability))
                                learned.Add($"{c.characterStatusId}:{ability}={(chars.LearningAbility(c.Id, ability) ? "ok" : "no")}");
                    return "fixture learn: " + string.Join(" ", learned);
                }
                case "abilities":
                {
                    var who = a.Length == 2 ? Pick(a[1]) : null;
                    if (who == null || who.Count == 0) return "error: fixture abilities ID|party";
                    return "fixture abilities: " + string.Join("; ", who.Select(c => $"{c.characterStatusId} [{string.Join(",", Learned(c))}]"));
                }
                case "flags":
                {
                    var ds = Last.Interpreter.DataStorage.Instance;
                    if (ds == null) return "error: no DataStorage";
                    var done = new List<string>();
                    foreach (var arg in a.Skip(1))
                    {
                        int colon = arg.IndexOf(':'), eq = arg.IndexOf('=');
                        if (colon < 1 || eq < colon + 2 || !int.TryParse(arg.Substring(colon + 1, eq - colon - 1), out int i) ||
                            !int.TryParse(arg.Substring(eq + 1), out int v))
                            return $"error: '{arg}' is not CAT:INDEX=VALUE";
                        string cat = arg.Substring(0, colon);
                        int old;
                        try { old = ds.Get(cat, i); }
                        catch (Exception e) { return $"error: {cat} {i}: {e.Message}"; }
                        ds.Set(cat, i, v);
                        done.Add($"{cat}:{i} {old}->{ds.Get(cat, i)}");
                    }
                    return "fixture flags: " + string.Join(" ", done);
                }
                case "dismount":
                {
                    // off a chocobo or ship as an event's "get off the vehicle (no animation or music)" does; looked up by
                    // name: not every game has it
                    return Dismount();
                }
                case "mount":
                {
                    // onto a vehicle as an event's "get on" does, by the name in the game's own call (GetOn<name>)
                    return a.Length == 2 ? VehicleCall("mount", $"GetOn{a[1]}Background", $"GetOn{a[1]}") : "error: fixture mount NAME (AirShip, Chocobo, Ship ...)";
                }
                case "vehicle":
                {
                    // a vehicle put on a cell of this map (the scripts' own SetVehicle), so `mount` finds it there
                    var at = new int[3];
                    if (a.Length != 4 || !int.TryParse(a[1], out at[0]) || !int.TryParse(a[2], out at[1]) || !int.TryParse(a[3], out at[2]))
                        return "error: fixture vehicle ID X Y (transportation.csv)";
                    if (MapScripts.Busy) return "error: a script runs";
                    var put = new Events.PrScriptBuilder("fixture_vehicle");
                    put.Add("SetVehicle", new object[] { at[0], MapScripts.MapId, at[1], at[2], 0, 3 });      // (facing left, as the remaster's scenes park an airship)
                    Last.Interpreter.Integrator.Instance.Execute(put.ToJson(), new Last.Battle.EventCallBacks().Cast<Last.Interpreter.ICallbacks>(), true);
                    return $"fixture vehicle: {at[0]} at {at[1]},{at[2]} of map {MapScripts.MapId}";
                }
                case "vehicles":
                {
                    // the save's vehicles (OwnedTransportationList): id, map, cell, shown ...
                    var list = Last.Management.UserDataManager.Instance()?.OwnedTransportationList;
                    if (list == null) return "fixture vehicles: none";
                    var rows = new List<string>();
                    foreach (var v in list.ToArray()) if (v != null) rows.Add(v.ToJSON());
                    return "fixture vehicles: " + string.Join(" ", rows);
                }
                case "riding":
                {
                    // the field's own picture of the vehicle the party is on, and how far a take-off or landing got
                    var fc = FieldMaps.Controller;
                    if (fc?.player == null) return "error: no field";
                    var now = fc.transportation?.CurrentTransportation;
                    var before = fc.transportation?.oldTransport;
                    var bird = fc.birdViewController;
                    return $"fixture riding: row {now?.Id ?? 0} (before {before?.Id ?? 0}), on map {now?.StayMapId ?? -1}; the party moves as {fc.player.moveState}; " +
                        $"view {bird?.GetCurrentMode()}, take-off state {bird?.transportState?.Current}, height {bird?.heightNormalize:0.00}, {bird?.elapsedSeconds:0.0} s; " +
                        $"field {FieldMaps.Current?.playerStateMachine?.Current}; script {MapScripts.Busy}";
                }
                case "heal":
                {
                    foreach (var c in Party())
                    {
                        chars.AddHp(c.Id, 99999);
                        chars.AddMp(c.Id, 9999);
                    }
                    return Describe();
                }
                case "hurt":
                {
                    // no one named: everyone owned, the reserve too, down to this HP (1): what an inn or a full heal then has to do
                    int left = 1;
                    if (a.Length <= 1 || a.Length == 2 && int.TryParse(a[1], out left))
                    {
                        foreach (var c in Owned())
                            if (c.Parameter != null) c.Parameter.CurrentHP = Math.Min(c.Parameter.CurrentHP, left);
                        return Describe();
                    }
                    // a field member's HP and MP set, and conditions added by their row in the condition table (KO: 5), for
                    // the field menu's heals and revives; the list printed holds condition types, as cure's does
                    var who = Pick(a[1]);
                    if (who == null || who.Count == 0 || a.Length < 4 || !int.TryParse(a[2], out int hp) || !int.TryParse(a[3], out int mp))
                        return "error: fixture hurt [HP], or hurt ID|party HP MP [CONDITION ...]";
                    var asked = a.Skip(4).Where(x => int.TryParse(x, out _)).Select(int.Parse).ToList();
                    return "fixture hurt: " + string.Join("; ", who.Select(c =>
                    {
                        foreach (int t in asked) chars.AddCondition(c.Id, t);
                        c.Parameter.CurrentHP = hp;
                        c.Parameter.CurrentMP = mp;
                        return $"{c.characterStatusId} HP {c.Parameter.CurrentHP}/{c.Parameter.ConfirmedMaxHp()} MP {c.Parameter.CurrentMP}/{c.Parameter.ConfirmedMaxMp()} [{string.Join(",", Conditions(c))}]";
                    }));
                }
                case "cure":
                {
                    var who = a.Length > 1 ? Pick(a[1]) : null;
                    if (who == null || who.Count == 0) return "error: fixture cure ID|party [CONDITION ...]";
                    var remove = HarmonyLib.AccessTools.Method(Hooks.TypeByName("Last.Interpreter.Instructions.External+Character"), "RemoveCondition");
                    if (remove == null) return $"error: {Game.Current} has no RemoveCondition";
                    var asked = a.Skip(2).Where(x => int.TryParse(x, out _)).Select(int.Parse).ToList();
                    return "fixture cure: " + string.Join("; ", who.Select(c =>
                    {
                        var before = Conditions(c);
                        foreach (int t in before.Where(t => asked.Count == 0 || asked.Contains(t)))
                            remove.Invoke(null, new object[] { c.characterStatusId, t, null });
                        return $"{c.characterStatusId} [{string.Join(",", before)}] -> [{string.Join(",", Conditions(c))}]";
                    }));
                }
            }
            return "error: fixture [join|leave|level|give|gil|name|optimize|job|spells|learn|flags|heal|hurt|cure]";
        }
    }
}
#endif
