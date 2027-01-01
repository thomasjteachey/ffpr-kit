using System.Collections.Generic;
using System.Linq;
using Last.Data.Master;
using Last.Defaine;

namespace PrKit.Ff6
{
    // What an ability or a used item does in battle. The answer is in its function group (battle_function_group_id),
    // not in condition_group_id: that column lists the conditions that stop the ability from being used (Silence, Imp...),
    // so reading it as "what it inflicts" always answers Silence.
    public sealed class BattleFunctions
    {
        // FunctionGroup function ids this reader knows. Values 1-3 are named where they are read below.
        public const int Recover = 1, AddStatus = 9, AddStatuses = 10, CureStatus = 11, CureStatuses = 12, Absorb = 13,
                         Leave = 16, Sneeze = 66;
        const int Physical = 2, Magic = 3;
        internal const int LeaveBattle = 2;
        const int RecoverHp = 2, RecoverMp = 3, AbsorbHp = 1, AbsorbMp = 2;

        static readonly HashSet<ConditionType> NoStatus = new HashSet<ConditionType>();
        static readonly Dictionary<int, BattleFunctions> cache = new Dictionary<int, BattleFunctions>();

        public static readonly BattleFunctions None = new BattleFunctions(0);

        public int GroupId { get; }
        public IReadOnlyCollection<ConditionType> Inflicts { get; private set; } = NoStatus;
        public IReadOnlyCollection<ConditionType> Cures { get; private set; } = NoStatus;
        public bool RestoresHp { get; private set; }     // by formula or in full
        public bool RestoresMp { get; private set; }
        public bool DrainsHp { get; private set; }       // the user gains what the target loses
        public bool DrainsMp { get; private set; }
        public bool Removes { get; private set; }        // takes its targets out of the battle (Escape, Teleport, Sneeze)
        public bool OnlyHitsAndStatuses { get; private set; } = true;   // no function but damage, healing and giving statuses
        public bool Revives => Cures.Contains(ConditionType.UnableFight);

        BattleFunctions(int groupId) { GroupId = groupId; }

        public static BattleFunctions Of(Ability ability) => Of(ability?.BattleFunctionGroupId ?? 0);
        public static BattleFunctions Of(Item item) => Of(item?.BattleFunctionGroupId ?? 0);

        public static BattleFunctions Of(int groupId)
        {
            if (groupId <= 0) return None;
            lock (cache)
            {
                if (cache.TryGetValue(groupId, out var known)) return known;
                var group = Master.Get<FunctionGroup>(groupId);
                if (group == null) return None;              // not cached: the table may not be loaded yet
                return cache[groupId] = Read(groupId, EquipmentEffects.Functions(group));
            }
        }

        static BattleFunctions Read(int groupId, IEnumerable<(int Id, int Value1, int Value2, int Value3)> functions)
        {
            var read = new BattleFunctions(groupId);
            var inflicts = new HashSet<ConditionType>();
            var cures = new HashSet<ConditionType>();
            foreach (var (id, value1, value2, _) in functions)
            {
                read.OnlyHitsAndStatuses &= id is Recover or Physical or Magic or AddStatus or AddStatuses;
                switch (id)
                {
                    case Recover:
                        read.RestoresHp |= value2 == RecoverHp;
                        read.RestoresMp |= value2 == RecoverMp;
                        break;
                    case AddStatus: AddType(inflicts, value1); break;
                    case AddStatuses: AddGroup(inflicts, value1); break;
                    case CureStatus: AddType(cures, value1); break;
                    case CureStatuses: AddGroup(cures, value1); break;
                    case Leave: read.Removes |= value1 == LeaveBattle; break;
                    case Sneeze: read.Removes = true; break;
                    case Absorb:
                        read.DrainsHp |= value1 == AbsorbHp;
                        read.DrainsMp |= value1 == AbsorbMp;
                        break;
                }
            }
            read.Inflicts = inflicts;
            read.Cures = cures;
            return read;
        }

        static void AddType(HashSet<ConditionType> into, int conditionId)
        {
            var condition = Master.Get<Condition>(conditionId);
            if (condition != null) into.Add((ConditionType)condition.ConditionType);
        }

        static void AddGroup(HashSet<ConditionType> into, int groupId)
        {
            var all = Master.All<ConditionGroup>();
            if (all == null) return;
            foreach (var row in all)
                if (row.Value != null && row.Value.GroupId == groupId) AddType(into, row.Value.ConditionId);
        }
    }
}
