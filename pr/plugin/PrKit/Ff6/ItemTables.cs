using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using Il2CppInterop.Runtime;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Data.User;
using ItemTableCommand = System.Func<string, object[], object>;

namespace PrKit.Ff6
{
    // Where the game keeps one of its hard-coded item tables.
    public enum ItemTableStorage { Missing = 0, Static = 1, Constant = 2, Instance = 3 }

    // Id: one static int. Array: a static int[]. Dict: one key of a static Dictionary<int, int[]>.
    public enum ItemTableKind { Id = 0, Array = 1, Dict = 2 }

    // The state of one table for its owner. The ints are shared by source-built copies of the kit.
    public static class ItemTableState
    {
        public const int Pending = 0, Remapped = 1, Unchanged = 2, Unexpected = 3, Reader = 4, Unsupported = 5,
                         Yielded = 6, Missing = 7, Failed = 8;

        public static string Name(int state) => state switch
        {
            Pending => "pending", Remapped => "remapped", Unchanged => "unchanged", Unexpected => "unexpected",
            Reader => "reader", Unsupported => "unsupported", Yielded => "yielded", Missing => "missing",
            Failed => "failed", _ => "state " + state,
        };
    }

    // An item as both its weapon or armor id and its content id. The game uses either space, table by table.
    // An ItemId of 0 marks a replacement the game's own list can't name (the effect on a weapon, where the list
    // holds accessories by armor id): a verified reader counts it by its content id.
    public readonly record struct ItemRef(int ItemId, int ContentId, string Name = "");

    // One of the game's hard-coded item tables, the items the caller expects it to hold, and their replacement. An
    // id the game writes in code without a field goes by the reading method's name (ItemTables.Relics.cs lists them).
    public sealed record ItemTable(string TypeName, string Member, ItemTableKind Kind, int? Key,
                                   ItemRef[] Expected, ItemRef[] Replacement)
    {
        public string Name => TypeName.Split('.').Last() + "." + Member + (Key is int k ? $"[{k}]" : "");

        // The effect the table decides, as tools/item_tables.py names it.
        public string Effect { get; init; } = "";
    }

    // FF6 keys some item effects on ids in code. A static field the game reads at run time can be rewritten once;
    // a compile-time constant is inlined into its readers and is remapped by a hook there. Remap classifies the
    // table and does whichever applies. Callers keep their data; the kit owns the interop.
    public static partial class ItemTables
    {
        const string Key = "pr.ff6.item-tables.v1";
        const int FieldStatic = 0x10, FieldLiteral = 0x40;   // IL2CPP FIELD_ATTRIBUTE_*

        // How the game stores Type.Member: a writable static, an inlined constant, an instance field, or nothing.
        public static ItemTableStorage Classify(Type t, string member)
        {
            var ptrField = t?.GetField("NativeFieldInfoPtr_" + member, BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Static);
            if (ptrField == null) return ItemTableStorage.Missing;
            var info = (IntPtr)ptrField.GetValue(null);
            if (info == IntPtr.Zero) return ItemTableStorage.Missing;
            int flags = IL2CPP.il2cpp_field_get_flags(info);
            if ((flags & FieldLiteral) != 0) return ItemTableStorage.Constant;
            return (flags & FieldStatic) != 0 ? ItemTableStorage.Static : ItemTableStorage.Instance;
        }

        // Runs the game's static constructor for an interop type.
        public static void InitClass(Type t)
        {
            var store = typeof(Il2CppClassPointerStore<>).MakeGenericType(t);
            var field = store.GetField("NativeClassPtr", BindingFlags.Public | BindingFlags.Static);
            var ptr = (IntPtr)(field?.GetValue(null) ?? IntPtr.Zero);
            if (ptr == IntPtr.Zero)
            {
                System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(t.TypeHandle);
                ptr = (IntPtr)(field?.GetValue(null) ?? IntPtr.Zero);
            }
            if (ptr != IntPtr.Zero) IL2CPP.il2cpp_runtime_class_init(ptr);
        }

        // Claims a table for owner. The highest priority claim owns it; equal priorities keep registration order.
        // A static table is written when every positive native value is one of Expected (as item or content ids),
        // and its native contents return when the claim is released. A constant is remapped at a verified reader
        // when its native value is one of Expected. Otherwise the game's own table stays. Returns the state now;
        // Pending tables are retried by Update.
        public static int Remap(Harmony h, string owner, ItemTable table, int priority = 0)
        {
            if (table == null) throw new ArgumentNullException(nameof(table));
            if (table.Kind == ItemTableKind.Dict && table.Key == null) throw new ArgumentException("a Dict table needs a Key", nameof(table));
            if (!Game.Is(PrGame.FF6)) return ItemTableState.Unsupported;
            var r = Command("claim", new object[]
            {
                h, owner ?? "", priority, table.TypeName, table.Member, (int)table.Kind, table.Key,
                (table.Expected ?? System.Array.Empty<ItemRef>()).Select(i => i.ItemId).ToArray(),
                (table.Expected ?? System.Array.Empty<ItemRef>()).Select(i => i.ContentId).ToArray(),
                (table.Expected ?? System.Array.Empty<ItemRef>()).Select(i => i.Name ?? "").ToArray(),
                (table.Replacement ?? System.Array.Empty<ItemRef>()).Select(i => i.ItemId).ToArray(),
                (table.Replacement ?? System.Array.Empty<ItemRef>()).Select(i => i.ContentId).ToArray(),
                (table.Replacement ?? System.Array.Empty<ItemRef>()).Select(i => i.Name ?? "").ToArray(),
            });
            return r is int s ? s : ItemTableState.Failed;
        }

        // Drops owner's claim. The next claim takes over, or the native contents return.
        public static bool Release(string owner, ItemTable table) =>
            table != null && Game.Is(PrGame.FF6) && Command("release", new object[] { owner ?? "", table.TypeName, table.Member, table.Key }) is true;

        // Makes tables the whole of owner's claims: a table it no longer names goes back to the game's own, the others are
        // claimed again. For a mod whose items change with the seed.
        public static void Claim(Harmony h, string owner, IReadOnlyList<ItemTable> tables, int priority = 0)
        {
            if (!Game.Is(PrGame.FF6)) return;
            tables ??= System.Array.Empty<ItemTable>();
            lock (claims)
            {
                if (claims.TryGetValue(owner ?? "", out var before))
                    foreach (var t in before.Where(b => !tables.Any(n => n.TypeName == b.TypeName && n.Member == b.Member && n.Key == b.Key))) Release(owner, t);
                foreach (var t in tables) Remap(h, owner, t, priority);
                claims[owner ?? ""] = tables.ToArray();
            }
        }

        static readonly Dictionary<string, ItemTable[]> claims = new Dictionary<string, ItemTable[]>();

        // The list tools/item_tables.py writes into a mod's data file.
        public static List<ItemTable> Read(System.Text.Json.JsonElement list)
        {
            var tables = new List<ItemTable>();
            if (list.ValueKind != System.Text.Json.JsonValueKind.Array) return tables;
            foreach (var row in list.EnumerateArray())
            {
                ItemRef[] Items(string name) => row.GetProperty(name).EnumerateArray().Select(i =>
                    new ItemRef(i.GetProperty("item_id").GetInt32(), i.GetProperty("content_id").GetInt32(), i.GetProperty("name").GetString())).ToArray();
                var kind = row.GetProperty("kind").GetString();
                tables.Add(new ItemTable(row.GetProperty("type").GetString(), row.GetProperty("member").GetString(),
                    kind == "dict" ? ItemTableKind.Dict : kind == "array" ? ItemTableKind.Array : ItemTableKind.Id,
                    row.TryGetProperty("key", out var key) && key.ValueKind == System.Text.Json.JsonValueKind.Number ? key.GetInt32() : null, Items("game"), Items("mod"))
                    { Effect = row.GetProperty("effect").GetString() });
            }
            return tables;
        }

        // Retries pending tables and rewrites a table whose class initialised late. Call every few seconds.
        public static int Update() => Game.Is(PrGame.FF6) && Command("update", System.Array.Empty<object>()) is int n ? n : 0;

        public static int State(string owner, ItemTable table) =>
            table != null && Command("state", new object[] { owner ?? "", table.TypeName, table.Member, table.Key }) is int s ? s : ItemTableState.Missing;

        // Items a character counts as wearing although no equipment slot holds them (an innate relic), by content id.
        // Every table with a claim counts them, one whose items stay the game's own too, so claim each table whose
        // effect the innate item may have. One provider at a time; null clears it.
        public static void SetInnate(Harmony h, Func<OwnedCharacterData, int[]> contentIds)
        {
            if (Game.Is(PrGame.FF6)) Command("innate", new object[] { h, contentIds });
        }

        // One line per claim: "<table> <owner> <state>: <detail>".
        public static string[] Report() => Command("report", System.Array.Empty<object>()) as string[] ?? System.Array.Empty<string>();

        static object Command(string op, object[] args)
        {
            var domain = AppDomain.CurrentDomain;
            ItemTableCommand command;
            lock (domain)
            {
                command = domain.GetData(Key) as ItemTableCommand;
                if (command == null)
                {
                    command = Engine.Command;
                    domain.SetData(Key, command);
                }
            }
            try { return command(op, args); }
            catch (Exception e) { Hooks.WarnOnce("item-tables." + op, e); return null; }
        }

        // The installed copy's state. Only the copy that first published the command delegate uses it.
        static class Engine
        {
            sealed class Claim
            {
                public string Owner;
                public int Priority, Order, State = ItemTableState.Pending;
                public int[] ExpItem, ExpContent, RepItem, RepContent;
                public string[] ExpNames, RepNames;
                public string Detail = "";
            }

            sealed class Table
            {
                public string TypeName, Member, Id;
                public int Kind;
                public int? DictKey;
                public readonly List<Claim> Claims = new List<Claim>();
                public int[] Native;          // the game's own contents, read before the first write
                public int[] Written;         // what the kit last wrote
                public string Space;          // "item" or "content"
                public ItemTableStorage Storage = ItemTableStorage.Missing;
                public bool Settled;
            }

            static readonly Dictionary<string, Table> tables = new Dictionary<string, Table>();
            static int order;
            static Harmony harmony;
            internal static Func<OwnedCharacterData, int[]> Innate;

            internal static object Command(string op, object[] a)
            {
                lock (tables)
                {
                    switch (op)
                    {
                        case "claim": return DoClaim(a);
                        case "release": return DoRelease((string)a[0], Id((string)a[1], (string)a[2], (int?)a[3]));
                        case "update":
                        {
                            int pending = 0;
                            foreach (var t in tables.Values) { Apply(t); if (!t.Settled) pending++; }
                            return pending;
                        }
                        case "state":
                        {
                            if (!tables.TryGetValue(Id((string)a[1], (string)a[2], (int?)a[3]), out var t)) return ItemTableState.Missing;
                            var c = t.Claims.FirstOrDefault(x => x.Owner == (string)a[0]);
                            return c?.State ?? ItemTableState.Missing;
                        }
                        case "innate":
                            harmony ??= a[0] as Harmony;
                            Innate = a[1] as Func<OwnedCharacterData, int[]>;
                            foreach (var t in tables.Values) { t.Settled = false; Apply(t); }
                            return true;
                        case "report":
                            return tables.Values.SelectMany(t => t.Claims.Select(c =>
                                $"{t.Id} {c.Owner} {ItemTableState.Name(c.State)}: {c.Detail}")).ToArray();
                    }
                    return null;
                }
            }

            static string Id(string type, string member, int? key) => type.Split('.').Last() + "." + member + (key is int k ? $"[{k}]" : "");

            static object DoClaim(object[] a)
            {
                harmony ??= a[0] as Harmony;
                var c = new Claim
                {
                    Owner = (string)a[1], Priority = (int)a[2], Order = order++,
                    ExpItem = (int[])a[7], ExpContent = (int[])a[8], ExpNames = (string[])a[9],
                    RepItem = (int[])a[10], RepContent = (int[])a[11], RepNames = (string[])a[12],
                };
                string type = (string)a[3], member = (string)a[4];
                int? key = (int?)a[6];
                var id = Id(type, member, key);
                if (!tables.TryGetValue(id, out var t))
                    tables[id] = t = new Table { TypeName = type, Member = member, Kind = (int)a[5], DictKey = key, Id = id };
                t.Claims.RemoveAll(x => x.Owner == c.Owner);
                int at = t.Claims.FindIndex(x => x.Priority < c.Priority);
                t.Claims.Insert(at < 0 ? t.Claims.Count : at, c);
                t.Settled = false;
                Apply(t);
                return c.State;
            }

            static object DoRelease(string owner, string id)
            {
                if (!tables.TryGetValue(id, out var t) || t.Claims.RemoveAll(x => x.Owner == owner) == 0) return false;
                t.Settled = false;
                Apply(t);
                return true;
            }

            static Type FindType(string fullName)
            {
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    var t = asm.GetType(fullName, false);
                    if (t != null) return t;
                }
                return null;
            }

            static string Names(string[] names, int[] ids, int[] pick = null)
            {
                var all = Enumerable.Range(0, ids.Length).Where(i => pick == null || pick.Contains(ids[i])).Select(i => names[i]).ToArray();
                return all.Length == 0 ? "-" : string.Join(", ", all);
            }

            // The owner's state follows the table; later claims yield.
            static void Apply(Table t)
            {
                if (t.Settled) return;
                var owner = t.Claims.FirstOrDefault();
                foreach (var c in t.Claims.Skip(1))
                {
                    c.State = ItemTableState.Yielded;
                    c.Detail = $"owned by {owner.Owner} (priority {owner.Priority})";
                }
                try
                {
                    var reader = Readers.Find(t.TypeName, t.Member);
                    if (reader?.Literal != null)
                    {
                        t.Storage = ItemTableStorage.Constant;
                        ApplyReader(t, owner, reader, reader.Literal);
                        return;
                    }
                    var type = FindType(t.TypeName);
                    var prop = type?.GetProperty(t.Member, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static);
                    t.Storage = type == null ? ItemTableStorage.Missing : Classify(type, t.Member);
                    if (prop == null || t.Storage == ItemTableStorage.Missing || t.Storage == ItemTableStorage.Instance)
                    {
                        Settle(t, owner, ItemTableState.Missing, t.Storage == ItemTableStorage.Instance ? "an instance field" : "not in the game");
                        return;
                    }
                    if (t.Storage == ItemTableStorage.Constant)
                    {
                        int constant;
                        try { constant = (int)prop.GetValue(null); }
                        catch (Exception e) { reader?.Set(null); Settle(t, owner, ItemTableState.Failed, "constant unreadable: " + e.Message); return; }
                        ApplyReader(t, owner, reader, new[] { constant });
                        return;
                    }
                    reader?.Set(null);
                    InitClass(type);
                    var cur = Read(t, prop);
                    if (cur == null) return;   // the class or its dictionary key is not ready: retry
                    if (t.Native == null || (t.Written != null && !cur.SequenceEqual(t.Written) && cur.SequenceEqual(t.Native)))
                    {
                        // first read, or the static constructor ran again and put the native contents back
                        if (t.Native == null) t.Native = cur;
                        t.Written = null;
                    }
                    else if (t.Written != null && !cur.SequenceEqual(t.Written))
                    {
                        Settle(t, owner, ItemTableState.Unexpected, $"changed outside the kit to [{string.Join(", ", cur)}]; left alone");
                        return;
                    }
                    if (owner == null)
                    {
                        if (t.Written != null) { Write(t, prop, t.Native); Kit.Info($"[kit] item table {t.Id}: native [{string.Join(", ", t.Native)}] restored"); }
                        t.Written = null;
                        t.Settled = true;
                        return;
                    }
                    var want = Want(t, owner, t.Native, out var why);
                    if (want == null)
                    {
                        if (t.Written != null) Write(t, prop, t.Native);
                        t.Written = null;
                        Settle(t, owner, why.StartsWith("empty") ? ItemTableState.Unchanged : ItemTableState.Unexpected, why);
                        return;
                    }
                    if (reader != null && Beyond(t, owner) && reader.Install(harmony)) reader.Set(owner.RepContent.Where(v => v > 0).ToArray());
                    if (want.SequenceEqual(t.Native))
                    {
                        if (t.Written != null) Write(t, prop, t.Native);
                        t.Written = null;
                        Settle(t, owner, ItemTableState.Unchanged, $"already [{Names(owner.RepNames, owner.RepItem)}]");
                        return;
                    }
                    if (t.Written == null || !t.Written.SequenceEqual(want))
                    {
                        Write(t, prop, want);
                        t.Written = want;
                        Kit.Info($"[kit] item table {t.Id}: [{Names(owner.ExpNames, t.Space == "item" ? owner.ExpItem : owner.ExpContent, t.Native)}] -> " +
                                 $"[{Names(owner.RepNames, owner.RepItem)}] ({t.Space} ids [{string.Join(", ", t.Native)}] -> [{string.Join(", ", want)}], {owner.Owner})");
                    }
                    Settle(t, owner, ItemTableState.Remapped, $"{t.Space} ids [{string.Join(", ", t.Native)}] -> [{string.Join(", ", want)}]");
                }
                catch (Exception e)
                {
                    Settle(t, owner, ItemTableState.Failed, e.GetType().Name + ": " + e.Message);
                    Kit.Warn($"[kit] item table {t.Id}: {e.GetType().Name}: {e.Message}");
                }
            }

            static void Settle(Table t, Claim owner, int state, string detail)
            {
                t.Settled = true;
                if (owner == null) return;
                bool changed = owner.State != state || owner.Detail != detail;
                owner.State = state;
                owner.Detail = detail;
                if (changed && state != ItemTableState.Remapped)
                    Kit.Info($"[kit] item table {t.Id}: {ItemTableState.Name(state)} ({detail}, {owner.Owner})");
            }

            // The replacement in the id space the native values use, or null with the reason.
            static int[] Want(Table t, Claim c, int[] native, out string why)
            {
                var vals = native.Where(v => v > 0).ToArray();
                why = null;
                if (vals.Length == 0) { why = "empty in the game; nothing to remap"; return null; }
                if (vals.All(v => c.ExpItem.Contains(v))) t.Space = "item";
                else if (vals.All(v => c.ExpContent.Contains(v))) t.Space = "content";
                else
                {
                    why = $"holds [{string.Join(", ", native)}], not the expected [{Names(c.ExpNames, c.ExpItem)}]";
                    return null;
                }
                var want = (t.Space == "item" ? c.RepItem : c.RepContent).Where(v => v > 0).ToArray();
                if (t.Kind == (int)ItemTableKind.Id)
                {
                    if (want.Length > 1 && Readers.Find(t.TypeName, t.Member) == null)
                        Kit.Warn($"[kit] item table {t.Id}: one id, {want.Length} replacements; using {c.RepNames[0]}");
                    return new[] { want.Length > 0 ? want[0] : -1 };
                }
                int mark = Readers.AccessoryMark(t.Member, t.DictKey);
                if (mark != 0 && Beyond(t, c) && Readers.AccessoryCount.Install(harmony))
                {
                    Readers.AccessoryContent[mark] = c.RepContent.Where(v => v > 0).ToArray();
                    want = want.Append(mark).ToArray();
                }
                return want;
            }

            // Whether the game's own list can't express the claim: an item it can't name, a second item for one id,
            // or an innate item.
            static bool Beyond(Table t, Claim c) =>
                Innate != null || c.RepItem.Any(i => i <= 0) || (t.Kind == (int)ItemTableKind.Id && c.RepContent.Length > 1);

            static int[] Read(Table t, PropertyInfo prop)
            {
                switch ((ItemTableKind)t.Kind)
                {
                    case ItemTableKind.Id: return new[] { (int)prop.GetValue(null) };
                    case ItemTableKind.Array: return (prop.GetValue(null) as Il2CppStructArray<int>)?.ToArray();
                    case ItemTableKind.Dict:
                    {
                        var dict = prop.GetValue(null) as Il2CppSystem.Collections.Generic.Dictionary<int, Il2CppStructArray<int>>;
                        int key = t.DictKey ?? 0;
                        return dict != null && dict.ContainsKey(key) ? dict[key].ToArray() : null;
                    }
                }
                return null;
            }

            static void Write(Table t, PropertyInfo prop, int[] values)
            {
                switch ((ItemTableKind)t.Kind)
                {
                    case ItemTableKind.Id: prop.SetValue(null, values[0]); break;
                    case ItemTableKind.Array: prop.SetValue(null, new Il2CppStructArray<int>(values)); break;
                    case ItemTableKind.Dict:
                        var dict = (Il2CppSystem.Collections.Generic.Dictionary<int, Il2CppStructArray<int>>)prop.GetValue(null);
                        dict[t.DictKey ?? 0] = new Il2CppStructArray<int>(values);
                        break;
                }
            }

            // --- constants: remapped at a verified reader -------------------------------------------------------

            static bool Same(int[] a, int[] b) => a.OrderBy(v => v).SequenceEqual(b.OrderBy(v => v));

            static void ApplyReader(Table t, Claim owner, Readers reader, int[] native)
            {
                if (owner == null) { reader?.Set(null); t.Settled = true; return; }
                t.Native = native;
                string held = "constant " + string.Join(", ", native);
                var want = Want(t, owner, t.Native, out var why);
                if (want == null) { reader?.Set(null); Settle(t, owner, ItemTableState.Unexpected, "constant " + why); return; }
                bool same = Innate == null && Same(owner.ExpItem, owner.RepItem) && Same(owner.ExpContent, owner.RepContent);
                if (same) { reader?.Set(null); Settle(t, owner, ItemTableState.Unchanged, $"{held}, already [{Names(owner.RepNames, owner.RepItem)}]"); return; }
                if (reader == null)
                {
                    Settle(t, owner, ItemTableState.Unsupported, $"{held} inlined in its readers; no verified reader hook (the game's own check stays)");
                    return;
                }
                if (!reader.Install(harmony))
                {
                    Settle(t, owner, ItemTableState.Failed, $"{held}: reader hook {reader.Site} not installed (the game's own check stays)");
                    return;
                }
                reader.Set(owner.RepContent.Where(v => v > 0).ToArray(), native[0]);
                Settle(t, owner, ItemTableState.Reader, $"{held} at {reader.Site}: [{Names(owner.ExpNames, owner.ExpItem)}] -> [{Names(owner.RepNames, owner.RepItem)}]");
            }
        }

        // Reader hooks for FF6 constants, verified against the decompiled readers (tools/decomp/item_constants).
        // Each hook abstains (the game's own check runs) while no claim owns its constant.
        internal sealed partial class Readers
        {
            internal string TypeName, Member, Site;
            internal int[] Literal;   // the ids themselves, when the game has them in code only (no constant to read)
            Func<Harmony, bool> install;
            bool? installed;
            internal int[] Content;   // replacement content ids while a claim owns the constant, else null
            internal int Native;      // the constant's own value while a claim owns it (the content id a lend reports)

            internal bool Install(Harmony h)
            {
                if (installed.HasValue) return installed.Value;
                installed = h != null && install(h);
                return installed.Value;
            }

            internal void Set(int[] content, int native = 0) { Content = content; Native = native; }

            static List<Readers> all;   // made by the first Add: the class's initializers run in no fixed order across its files
            internal static Readers Find(string type, string member) => all.FirstOrDefault(r => r.TypeName == type && r.Member == member);

            static Readers Add(string type, string member, string site, Func<Harmony, bool> install, params int[] literal)
            {
                var r = new Readers { TypeName = type, Member = member, Site = site, install = install, Literal = literal.Length > 0 ? literal : null };
                (all ??= new List<Readers>()).Add(r);
                return r;
            }

            // SerialBattleUtility.CanContiniusJumpAttack compares the armor id in both accessory slots with 120.
            internal static readonly Readers Horn = Add("Serial.FF6.Management.SerialBattleUtility", "ArmorIdHornOfDragon",
                "SerialBattleUtility.CanContiniusJumpAttack", h => new HookGroup(h, typeof(ReaderHooks), "FF6 item constant: Dragon Horn")
                    .Add(typeof(Serial.FF6.Management.SerialBattleUtility), "CanContiniusJumpAttack",
                         postfix: nameof(ReaderHooks.Horn_Postfix), priority: Priority.First).Apply().Success);

            // Tamanosuzu.CheckUseItem gates on SpcialFlagProvider.IsMoveHealing (the party wears content 328), then heals
            // each wearer that UseEquipmentTamanosuzu keeps by NaturalVitality / 4 through GiveHealToPartyCharacter.
            // IsMoveHealing and UseEquipmentTamanosuzu take the party by reference and cannot be patched, so the kit
            // runs the same steps with the replacement items in a prefix. Both constants name the same item.
            // One prefix serves both constants: a second copy would run the heal twice.
            static bool? tintinabarInstalled;
            static bool TintinabarHook(Harmony h) => tintinabarInstalled ??= new HookGroup(h, typeof(ReaderHooks), "FF6 item constant: Tintinabar")
                .Add(typeof(Last.Map.Tamanosuzu), "CheckUseItem", prefix: nameof(ReaderHooks.Tintinabar_Prefix)).Apply().Success;
            internal static readonly Readers Tintinabar = Add("Last.Map.Tamanosuzu", "HealingItemId", "Tamanosuzu.CheckUseItem", TintinabarHook);
            internal static readonly Readers TintinabarFlag = Add("Serial.FF6.Management.SpcialFlagData", "HealingItemId", "Tamanosuzu.CheckUseItem", TintinabarHook);

            internal static int[] TintinabarContent => Tintinabar.Content ?? TintinabarFlag.Content;

            // SpcialFlagData looks for content 329 (Sprint Shoes) in CanDash, 321 (Moogle Charm: no random battles) in
            // IsEncount and 322 (Charm Bangle: the step value / 1.5) in GetEncountValue, through closures that LINQ's
            // Any runs over each party member's equipment. Neither end can be hooked: the closures take the entry
            // by value (Il2CppInterop's trampoline for a by-value KeyValuePair<EquipSlotType, OwnedItemData> throws
            // a NullReferenceException on every call), and IsEncount, GetEncountValue and EncounterLot.CheckEncount
            // take the party by reference ("in List"), which Harmony can't wrap. An item's content id is its Content
            // master's, so the kit lends masters instead: around CanDash() and around the step's
            // FootMonitoring.ImmediatelyBeforeMoveingAction (which copies the party with SetupCharacterData, then
            // calls IsEncount and CheckEncount), every owned character's equipped replacement item reports the
            // constant and an item that is the constant natively but not a replacement reports content 1. A finalizer
            // puts the ids back, in the owned items and in the step's party copies. The save screen's
            // SaveContentController.SetData calls keep the game's ids.
            static bool? dashInstalled, stepInstalled;
            static bool DashHook(Harmony h) => dashInstalled ??= new HookGroup(h, typeof(ReaderHooks), "FF6 item constant: Sprint Shoes")
                .Add(typeof(Serial.FF6.Management.SpcialFlagData), "CanDash", prefix: nameof(ReaderHooks.Dash_Prefix),
                     finalizer: nameof(ReaderHooks.Lend_Finalizer), priority: Priority.Last).Apply().Success;
            static bool StepHook(Harmony h) => stepInstalled ??= new HookGroup(h, typeof(ReaderHooks), "FF6 item constant: encounter relics")
                .Add(typeof(Last.Map.FootMonitoring), "ImmediatelyBeforeMoveingAction", prefix: nameof(ReaderHooks.Step_Prefix),
                     finalizer: nameof(ReaderHooks.Step_Finalizer), priority: Priority.Last).Apply().Success;
            internal static readonly Readers Dash = Add("Serial.FF6.Management.SpcialFlagData", "DashItemId",
                "SpcialFlagData.CanDash (ids lent)", DashHook);
            internal static readonly Readers NoEncounter = Add("Serial.FF6.Management.SpcialFlagData", "NonEncountItemId",
                "FootMonitoring.ImmediatelyBeforeMoveingAction (ids lent to IsEncount)", StepHook);
            internal static readonly Readers HalfEncounter = Add("Serial.FF6.Management.SpcialFlagData", "EncountDownItemId",
                "FootMonitoring.ImmediatelyBeforeMoveingAction (ids lent to GetEncountValue)", StepHook);

            // PassiveContentProvider.GetPreeMptiveWeight collects the targets' equipped content ids. Unless told to
            // skip it, 324 (Alarm Piercing / Back Guard) returns 0 for states 2 and 4 (back and pincer attacks). Then
            // 325 (Gale Hairpin) with preeMptiveFlags[1] == 1 gives Max(base - 13, 0) for state 0 and
            // Min(base + 13, 100) for state 1. Every argument is by value, so one prefix runs the same steps with
            // either constant's replacement items.
            static bool? preemptiveInstalled;
            static bool PreemptiveHook(Harmony h) => preemptiveInstalled ??= new HookGroup(h, typeof(ReaderHooks), "FF6 item constant: preemptive relics")
                .Add(typeof(Serial.FF6.Management.PassiveContentProvider), "GetPreeMptiveWeight", prefix: nameof(ReaderHooks.Preemptive_Prefix)).Apply().Success;
            internal static readonly Readers Alarm = Add("Serial.FF6.Management.PassiveContentProvider", "ContentIdAlarmPiercing",
                "PassiveContentProvider.GetPreeMptiveWeight", PreemptiveHook);
            internal static readonly Readers Gale = Add("Serial.FF6.Management.PassiveContentProvider", "ContentIdGaleHairpin",
                "PassiveContentProvider.GetPreeMptiveWeight", PreemptiveHook);

            // UniqueUpdateParameterProvider compares the used item's Item id with 19 in UseItemSuperBall (whether
            // HitCalc runs HitCalcSuperBall) and inline at the end of UpdateParameter (the hit lowers the target's
            // temporary parameter 2 by its damage), which reads the item for nothing else. A postfix answers the
            // first. For the second, a prefix sets the provider's item to null while UpdateParameter runs (a native
            // Super Ball that is no longer one) or lends a replacement item the Super Ball's Item master (a
            // replacement that is not one natively); a finalizer restores both.
            static bool? superBallInstalled;
            static bool SuperBallHook(Harmony h) => superBallInstalled ??= new HookGroup(h, typeof(ReaderHooks), "FF6 item constant: Super Ball")
                .Add(typeof(Serial.FF6.Calc.UniqueUpdateParameterProvider), "UseItemSuperBall", postfix: nameof(ReaderHooks.SuperBall_Postfix), priority: Priority.First)
                .Add(SuperBallUpdate(), prefix: nameof(ReaderHooks.SuperBallUpdate_Prefix),
                     finalizer: nameof(ReaderHooks.SuperBallUpdate_Finalizer)).Apply().Success;
            // the battle's UpdateParameter(attackUnit, targetUnit, results, attack results, uniqueKey); the other
            // overload (CharacterParameterBase) is an empty stub
            static MethodBase SuperBallUpdate() => AccessTools.GetDeclaredMethods(typeof(Serial.FF6.Calc.UniqueUpdateParameterProvider))
                .FirstOrDefault(m => m.Name == "UpdateParameter" && m.GetParameters().Length == 5
                                     && m.GetParameters()[0].ParameterType == typeof(Last.Battle.BattleUnitData));
            internal static readonly Readers SuperBall = Add("Serial.FF6.Calc.UniqueUpdateParameterProvider", "ItemIdSuperBall",
                "UniqueUpdateParameterProvider.UseItemSuperBall and UpdateParameter", SuperBallHook);
            internal const int SuperBallItemId = 19;
        }

        // The items a character has without wearing them, or none.
        static int[] InnateOf(OwnedCharacterData c)
        {
            if (Engine.Innate == null || c == null) return System.Array.Empty<int>();
            try { return Engine.Innate(c) ?? System.Array.Empty<int>(); }
            catch (Exception e) { Hooks.WarnOnce("item-tables.innate", e); return System.Array.Empty<int>(); }
        }

        // How many of a character's items, worn in any slot or innate, are among content.
        static int Count(OwnedCharacterData c, int[] content)
        {
            var equipment = c?.EquipmentData;
            if (equipment == null || content == null || content.Length == 0) return 0;
            int n = InnateOf(c).Count(content.Contains);
            foreach (var it in equipment.Values)
                if (it != null && content.Contains(it.ContentId)) n++;
            return n;
        }

        static bool Wears(OwnedCharacterData c, int[] content) => Count(c, content) > 0;

        static partial class ReaderHooks
        {
            // A remapped item may be another kind of armor, so every equipment slot counts.
            public static void Horn_Postfix(Last.Battle.BattleUnitData battleUnitData, ref bool __result)
            {
                var content = Readers.Horn.Content;
                if (content == null) return;
                try { __result = Wears(battleUnitData?.GetOwnedCharacterData(), content); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.horn", e); }
            }

            public static bool Tintinabar_Prefix(Last.Map.Tamanosuzu __instance, Last.Map.IFootMonitorFunction footAccessor, ref bool __result)
            {
                var content = Readers.TintinabarContent;
                if (content == null || footAccessor == null || !Hooks.IsA<Last.Map.Tamanosuzu>(__instance)) return true;
                try
                {
                    __result = false;
                    var party = footAccessor.GetDuringTheMoveList();
                    if (party == null) return false;
                    var wearers = new List<OwnedCharacterData>();
                    foreach (var c in party)
                        if (c != null && Wears(c, content)) wearers.Add(c);
                    if (wearers.Count == 0) return false;
                    __result = true;
                    foreach (var c in wearers)
                    {
                        var who = c;
                        if (__instance.CheckCharacterInvalid(ref who)) continue;
                        var p = c.Parameter;
                        if (p == null) continue;
                        int heal = UnityEngine.Mathf.FloorToInt(p.NaturalVitality() * 0.25f);
                        __instance.GiveHealToPartyCharacter(footAccessor, c.Id, heal);
                    }
                    return false;
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.tintinabar", e); return true; }
            }

            // One lent id: the item it was lent to, whose equipment slot, and its own and lent Content masters.
            // OwnedItemData.ContentId reads the item's Content master (not its save data), so the lend swaps that
            // reference; the master data itself is never written.
            public sealed class Lent
            {
                public OwnedItemData Item;
                public int Character;
                public Last.Defaine.EquipSlotType Slot;
                public Last.Data.Master.Content Was, Now;
            }

            static int lending;   // nested lends (CanDash inside a step) leave the outer one in charge
            const int Neutral = 1;   // the content an item that is no longer the constant reports (no constant uses it)

            static Last.Data.Master.Content ContentMaster(int id) =>
                Last.Data.Master.MasterManager.Instance?.GetData<Last.Data.Master.Content>(id);

            // Lend the claimed readers' ids to the owned characters' equipment; null when nothing changed.
            internal static List<Lent> Lend(params Readers[] readers)
            {
                if (lending > 0 || !readers.Any(r => r.Content != null)) return null;
                var owned = Last.Management.UserDataManager.Instance()?.OwnedCharacterList;
                if (owned == null) return null;
                List<Lent> lent = null;
                foreach (var c in owned) LendOne(c, readers, ref lent);
                if (lent != null) lending++;
                return lent;
            }

            // The same for one character only.
            internal static List<Lent> LendTo(OwnedCharacterData c, params Readers[] readers)
            {
                if (lending > 0 || !readers.Any(r => r.Content != null)) return null;
                List<Lent> lent = null;
                LendOne(c, readers, ref lent);
                if (lent != null) lending++;
                return lent;
            }

            static void LendOne(OwnedCharacterData c, Readers[] readers, ref List<Lent> lent)
            {
                var equipment = c?.EquipmentData;
                if (equipment == null) return;
                // an innate item has no slot: a slot whose item no reader looks for reports its id
                var innate = InnateOf(c);
                var spare = innate.Length == 0 ? null
                    : new Queue<int>(readers.Where(r => r.Content != null && innate.Any(r.Content.Contains)).Select(r => r.Native));
                foreach (var kv in equipment)
                {
                    var item = kv.Value;
                    var was = item?.Content;
                    if (was == null) continue;
                    int id = item.ContentId, to = id;
                    var r = readers.FirstOrDefault(x => x.Content != null && x.Content.Contains(id));
                    if (r != null) to = r.Native;
                    else if (spare != null && spare.Count > 0) to = spare.Dequeue();
                    else if (readers.Any(x => x.Content != null && x.Native == id)) to = Neutral;
                    if (to == id) continue;
                    var now = ContentMaster(to);
                    if (now == null) continue;
                    item.Content = now;
                    (lent ??= new List<Lent>()).Add(new Lent { Item = item, Character = c.Id, Slot = kv.Key, Was = was, Now = now });
                }
            }

            // Put the Content masters back, in the owned items and in copies of the party made while they were lent.
            internal static void Return(List<Lent> lent, Il2CppSystem.Collections.Generic.List<OwnedCharacterData> copies = null)
            {
                if (lent == null) return;
                lending = Math.Max(0, lending - 1);
                foreach (var l in lent)
                    if (l.Item.Content?.Pointer == l.Now.Pointer) l.Item.Content = l.Was;
                if (copies == null) return;
                foreach (var c in copies)
                {
                    var equipment = c?.EquipmentData;
                    if (equipment == null) continue;
                    foreach (var kv in equipment)
                    {
                        var item = kv.Value;
                        if (item == null) continue;
                        var l = lent.FirstOrDefault(x => x.Character == c.Id && x.Slot == kv.Key);
                        if (l != null && item.Content?.Pointer == l.Now.Pointer) item.Content = l.Was;
                    }
                }
            }

            public static void Dash_Prefix(out List<Lent> __state)
            {
                __state = null;
                if (Readers.Dash.Content == null) return;
                try { __state = Lend(Readers.Dash); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.dash", e); }
            }

            public static Exception Lend_Finalizer(List<Lent> __state, Exception __exception)
            {
                try { Return(__state); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.lend-return", e); }
                return __exception;
            }

            public static void Step_Prefix(out List<Lent> __state)
            {
                __state = null;
                if (Readers.NoEncounter.Content == null && Readers.HalfEncounter.Content == null) return;
                try { __state = Lend(Readers.NoEncounter, Readers.HalfEncounter); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.encounter", e); }
            }

            public static Exception Step_Finalizer(Last.Map.FootMonitoring __instance, List<Lent> __state, Exception __exception)
            {
                try { Return(__state, __state == null ? null : __instance?.duringTheMoveList); }
                catch (Exception e) { Hooks.WarnOnce("item-tables.encounter-return", e); }
                return __exception;
            }

            const int NativeAlarm = 324, NativeGale = 325;

            public static bool Preemptive_Prefix(Il2CppReferenceArray<OwnedCharacterData> targetDatum, Last.Battle.BattlePopPlug.PreeMptiveState preeMptiveState, int baseValue,
                                                 Il2CppStructArray<int> preeMptiveFlags, bool isExceptAlarmEarrings, ref int __result)
            {
                int[] alarm = Readers.Alarm.Content, gale = Readers.Gale.Content;
                int state = (int)preeMptiveState;
                if (alarm == null && gale == null) return true;
                try
                {
                    alarm ??= new[] { NativeAlarm };
                    gale ??= new[] { NativeGale };
                    var worn = new HashSet<int>();
                    if (targetDatum != null)
                        foreach (var c in targetDatum)
                        {
                            worn.UnionWith(InnateOf(c));
                            var equipment = c?.EquipmentData;
                            if (equipment == null) continue;
                            foreach (var it in equipment.Values) if (it != null) worn.Add(it.ContentId);
                        }
                    __result = baseValue;
                    if (!isExceptAlarmEarrings && alarm.Any(worn.Contains) && (state == 2 || state == 4))
                    {
                        __result = 0;
                        return false;
                    }
                    if (gale.Any(worn.Contains) && preeMptiveFlags != null && preeMptiveFlags.Length >= 2 && preeMptiveFlags[1] == 1)
                    {
                        if (state == 0) __result = Math.Max(baseValue - 13, 0);
                        else if (state == 1) __result = Math.Min(baseValue + 13, 100);
                    }
                    return false;
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.preemptive", e); return true; }
            }

            public static void SuperBall_Postfix(Serial.FF6.Calc.UniqueUpdateParameterProvider __instance, ref bool __result)
            {
                var content = Readers.SuperBall.Content;
                if (content == null) return;
                try
                {
                    var item = __instance?.item;
                    __result = item != null && content.Contains(item.ContentId);
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.super-ball", e); }
            }

            public sealed class SuperBallSwap
            {
                public OwnedItemData Item;
                public Last.Data.Master.Item Master;
                public bool Cleared;
            }

            public static void SuperBallUpdate_Prefix(Serial.FF6.Calc.UniqueUpdateParameterProvider __instance, out SuperBallSwap __state)
            {
                __state = null;
                var content = Readers.SuperBall.Content;
                if (content == null || __instance == null) return;
                try
                {
                    var item = __instance.item;
                    if (item == null) return;
                    bool native = item.Item != null && item.Item.Id == Readers.SuperBallItemId;
                    bool want = content.Contains(item.ContentId);
                    if (native == want) return;
                    if (native)
                    {
                        __state = new SuperBallSwap { Item = item, Cleared = true };
                        __instance.item = null;
                        return;
                    }
                    var master = Last.Data.Master.MasterManager.Instance?.GetData<Last.Data.Master.Item>(Readers.SuperBallItemId);
                    if (master == null) return;
                    __state = new SuperBallSwap { Item = item, Master = item.Item };
                    item.Item = master;
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.super-ball-update", e); }
            }

            public static Exception SuperBallUpdate_Finalizer(Serial.FF6.Calc.UniqueUpdateParameterProvider __instance, SuperBallSwap __state, Exception __exception)
            {
                if (__state == null) return __exception;
                try
                {
                    if (__state.Cleared) __instance.item = __state.Item;
                    else __state.Item.Item = __state.Master;
                }
                catch (Exception e) { Hooks.WarnOnce("item-tables.super-ball-restore", e); }
                return __exception;
            }
        }
    }
}
