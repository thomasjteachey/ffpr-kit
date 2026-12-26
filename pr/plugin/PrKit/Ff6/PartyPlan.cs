using System.Collections.Generic;
using System.Linq;

namespace PrKit.Ff6
{
    // Who is in which of the three parties after an event's changes, as lists of character ids (game-free: FieldParty
    // applies it, PrKit.Tests runs it).
    public static class PartyPlan
    {
        // The SNES's 3F, several at once: each character to party 1-3, or out of the parties (0). `active`: the party on
        // the field, which never empties. `stay`: whose removal waits because it would have emptied it; they go with the
        // first change that brings someone in, and count only while they still head the list (whatever else changed the
        // lineup since then ends that).
        public static List<int>[] Assign(IReadOnlyList<int>[] parties, int active, IEnumerable<(int Who, int Party)> changes,
            List<int> stay)
        {
            var now = parties.Select(p => p.ToList()).ToArray();
            var before = now[active].ToList();
            if (!before.Take(stay.Count).SequenceEqual(stay)) stay.Clear();
            now[active].RemoveAll(stay.Contains);
            foreach (var (who, party) in changes)
            {
                if (party >= 1 && party <= now.Length && now[party - 1].Contains(who)) continue;
                foreach (var list in now) list.Remove(who);
                if (party >= 1 && party <= now.Length && now[party - 1].Count < 4) now[party - 1].Add(who);
            }
            stay.Clear();
            if (now[active].Count == 0)
            {
                now[active] = before.Where(who => !now.Any(list => list.Contains(who))).ToList();
                stay.AddRange(now[active]);
                if (now[active].Count == 0 && before.Count > 0)      // they all went to other parties: one stays
                {
                    foreach (var list in now) list.Remove(before[0]);
                    now[active].Add(before[0]);
                }
            }
            return now;
        }

        // The SNES's 3C: these members first, in this order; nobody enters or leaves.
        public static List<int>[] Order(IReadOnlyList<int>[] parties, int active, IReadOnlyCollection<int> wanted)
        {
            var now = parties.Select(p => p.ToList()).ToArray();
            now[active] = wanted.Where(now[active].Contains).Distinct()
                .Concat(now[active].Where(who => !wanted.Contains(who))).ToList();
            return now;
        }
    }
}
