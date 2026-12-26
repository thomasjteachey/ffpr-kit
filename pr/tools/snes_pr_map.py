"""Link a SNES game's records to the Pixel Remaster's rows, and learn how each field converts
(kit tool, any game).

The PRs keep most of the SNES data but renumber some tables (FF IV's weapons are grouped by type),
retranslate every name and rebalance some values (FF IV PR halves gil). Two questions follow for a
porter, and both are answered from the vanilla ROM and the vanilla PR data, not by hand:

1. Which PR row is SNES record k? `match()` scores every pair on equal fields and name
   similarity and assigns greedily, best pairs first (each row used once).
2. How does a SNES field's value become the PR column's? `fit()` looks at the vanilla pairs:
   identity (most equal), a constant ratio, or a lookup table of the values seen.
   `Fit.convert(snes_value, pr_vanilla, snes_vanilla)` then turns a mod's value into PR units.

    import snes_pr_map as SM
    pairs = SM.match(snes_items, pr_rows, [("attack", "attack", 3), ("attackPct", "accuracy_rate", 2)],
                     snes_name=lambda s: s.name, pr_name=lambda r: names[r["id"]])
    f = SM.fit([(s.attack, int(r["attack"])) for s, r in pairs])
    f.kind, f.convert(120)
"""
import difflib
import re
from collections import Counter
from dataclasses import dataclass, field


def norm_name(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def name_score(a, b):
    """0..1: how alike two names are (SNES abbreviations against PR's full names)."""
    wa = [norm_name(w) for w in re.findall(r"[A-Z]?[a-z0-9']+|[A-Z]+(?![a-z])", a or "")]
    wb = [norm_name(w) for w in re.findall(r"[A-Z]?[a-z0-9']+|[A-Z]+(?![a-z])", b or "")]
    a, b = norm_name(a), norm_name(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    r = difflib.SequenceMatcher(None, a, b).ratio()
    # one name starts the other, or starts one of its words (Rat / Rat Tail, Excalbur / Excalibur)
    if b.startswith(a) or a.startswith(b) or any(w and w.startswith(a) for w in wb) or any(
            w and w.startswith(b) for w in wa):
        r = max(r, 0.8)
    # an abbreviation: a's letters in order in b (Excalbur / Excalibur, Bersk / Berserk)
    it = iter(b)
    if all(ch in it for ch in a):
        r = max(r, 0.75)
    return r


def _get(obj, key):
    if callable(key):
        return key(obj)
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key)


def match(snes, pr, features, snes_name=None, pr_name=None, name_weight=3.0, min_score=2.0,
          snes_id=lambda s: s.id, pr_id=lambda r: int(r["id"]), prior=None, prior_weight=1.5, pair_score=None):
    """[(snes record, pr row, score)] one-to-one. features: [(snes key, pr key, weight)] where a key
    is a field name or a function; equal values score the weight, near values (within 10%) half.
    prior(snes id) -> expected PR id (an order the tables share) adds prior_weight when it holds.
    pair_score(snes record, pr row) adds other evidence (votes from tables that pair them up)."""
    scored = []
    for s in snes:
        for r in pr:
            sc = 0.0
            for sk, pk, w in features:
                a, b = _get(s, sk), _get(r, pk)
                try:
                    a, b = float(a), float(b)
                except (TypeError, ValueError):
                    sc += w if a == b and a is not None else 0
                    continue
                if a == b:
                    sc += w
                elif max(abs(a), abs(b)) and abs(a - b) <= 0.1 * max(abs(a), abs(b)):
                    sc += w / 2
            if snes_name and pr_name:
                sc += name_weight * name_score(snes_name(s), pr_name(r))
            if pair_score:
                sc += pair_score(s, r)
            if prior:
                want = prior(snes_id(s))
                if want == pr_id(r):
                    sc += prior_weight
                elif want is not None and abs(want - pr_id(r)) == 1:
                    sc += prior_weight / 2
            if sc >= min_score:
                scored.append((sc, snes_id(s), pr_id(r), s, r))
    scored.sort(key=lambda t: (-t[0], t[1], t[2]))
    used_s, used_r, out = set(), set(), []
    for sc, si, ri, s, r in scored:
        if si in used_s or ri in used_r:
            continue
        used_s.add(si); used_r.add(ri)
        out.append((s, r, sc))
    out.sort(key=lambda t: snes_id(t[0]))
    return out


def order_prior(pairs, strong=5.0, snes_id=lambda s: s.id, pr_id=lambda r: int(r["id"]), names=None):
    """prior(snes id) -> PR id expected from the nearest confident pair's offset (tables that keep
    an order in runs: FF IV's consumables are SNES id - 205 / - 204 / - 141 in stretches)."""
    anchors = sorted((snes_id(s), pr_id(r) - snes_id(s)) for s, r, sc in pairs
                     if sc >= strong and (names is None or name_score(names[0](s), names[1](r)) >= 0.75))

    def prior(i):
        if not anchors:
            return None
        k = min(anchors, key=lambda a: (abs(a[0] - i), a[0]))
        return i + k[1]
    return prior


def match_ordered(snes, pr, features, strong=5.0, **kw):
    """match(), then again with an order prior learned from the first pass's confident pairs."""
    first = match(snes, pr, features, **kw)
    kw = dict(kw)
    names = (kw["snes_name"], kw["pr_name"]) if kw.get("snes_name") and kw.get("pr_name") else None
    kw["prior"] = order_prior(first, strong, kw.get("snes_id", lambda s: s.id), kw.get("pr_id", lambda r: int(r["id"])), names)
    kw.setdefault("prior_weight", 2.5)
    return match(snes, pr, features, **kw)


def match_runs(snes, pr, snes_name, pr_name, window=6, min_name=0.75, agree=None, min_votes=3, confirm=None,
               snes_id=lambda s: s.id, pr_id=lambda r: int(r["id"])):
    """[(snes record, pr row, votes)] for a table the PR keeps in the SNES order in runs, each run with
    its own shift (a block of skills moved as a whole), and with names too unlike to trust alone.

    Every SNES record votes for the shift (PR id - SNES id) of each PR row whose name matches it
    (name_score >= min_name, and agree(s, r) when given). A record then takes the shift with the most
    votes from itself (counted three times) and its neighbours within `window` ids, and the PR row at
    that shift: so a record whose own name matches nothing, or matches a copy elsewhere, still lands
    where its run puts it, as long as the run holds on both sides of it (a run doesn't spill past its
    end) or confirm(s, r) vouches for the pair (a run's first or last record). Rows are used once; ties go to the record's own vote, then the smaller shift."""
    rows = {pr_id(r): r for r in pr}
    names = {i: pr_name(r) for i, r in rows.items()}
    own = {}
    for s in snes:
        sn, k = snes_name(s), snes_id(s)
        own[k] = {i - k for i, n in names.items() if n and name_score(sn, n) >= min_name
                  and (agree is None or agree(s, rows[i]))}
    out, used = [], set()
    for s in sorted(snes, key=snes_id):
        k = snes_id(s)
        tally = Counter()
        for j in range(k - window, k + window + 1):
            for d in own.get(j, ()):
                tally[d] += 3 if j == k else 1
        for d, n in sorted(tally.items(), key=lambda t: (-t[1], t[0] not in own[k], abs(t[0]))):
            if n < min_votes:
                break
            r = rows.get(k + d)
            both_sides = (any(d in own.get(j, ()) for j in range(k - window, k)) and
                          any(d in own.get(j, ()) for j in range(k + 1, k + window + 1)))
            if d not in own[k] and not both_sides and not (r is not None and confirm and confirm(s, r)):
                continue
            if r is not None and k + d not in used:
                used.add(k + d)
                out.append((s, r, float(n)))
                break
    return out


def votes(pairs_of_sets):
    """{(a, b): share} from co-occurrences: each (A set, B set) pair (a SNES monster's drops and its
    PR row's drops) gives every (a, b) 1/len(B); shares are per a."""
    from collections import defaultdict
    raw = defaultdict(float)
    tot = defaultdict(float)
    for A, B in pairs_of_sets:
        A, B = [x for x in A if x is not None], [x for x in B if x is not None]
        for a in set(A):
            for b in set(B):
                raw[a, b] += 1.0 / len(set(B))
            tot[a] += 1.0
    return {k: v / tot[k[0]] for k, v in raw.items()}


def learn_map(pairs, snes_fn, pr_col, names=None, min_name=0.75):
    """{snes value: PR value} for a categorical field (element bits -> attribute id, effect -> function
    group), by majority over the confident pairs of a first match (names agreeing when given)."""
    by = {}
    for s, r, sc in pairs:
        if names and name_score(names[0](s), names[1](r)) < min_name:
            continue
        by.setdefault(snes_fn(s), Counter())[_get(r, pr_col)] += 1
    return {k: c.most_common(1)[0][0] for k, c in by.items()}


class GroupTable:
    """A PR group table (condition_group, attribute_group: rows of group_id + a member) read as
    SNES bit masks. learn() finds each SNES bit's member from vanilla (mask, group id) pairs;
    group_for(mask) then gives the group holding exactly those members, adding one when no
    group does. Members are the row's columns other than id and group_id."""

    def __init__(self, table, key="group_id"):
        self.t, self.key = table, key
        self.cols = [c for c in table.columns[1:] if c != key]
        self.groups = {}
        for r in table.rows.values():
            self.groups.setdefault(int(r[key]), set()).add(tuple(r[c] for c in self.cols))
        self.bits, self.zero, self.agree = {}, None, 0.0

    def learn(self, pairs, min_share=0.7, min_lift=0.5):
        """Each bit's members. Masks with one unknown bit explain it directly (their group minus
        the known bits' members, kept where min_share of such masks agree); bits never alone fall
        back to members min_lift more common with the bit than without. Repeats while bits resolve."""
        pairs = [(m, g) for m, g in pairs if g in self.groups or g == 0]
        self.zero = 0 if any(not m and g == 0 for m, g in pairs) else None
        top = max((m for m, _ in pairs), default=0).bit_length()
        while True:
            found = {}
            for b in range(top):
                if b in self.bits:
                    continue
                res = []
                for m, g in pairs:
                    others = [k for k in range(top) if m >> k & 1 and k != b]
                    if m >> b & 1 and all(k in self.bits for k in others):
                        known = set().union(*(self.bits[k] for k in others)) if others else set()
                        res.append(self.groups.get(g, set()) - known)
                if res:
                    got = {mem for mem in set().union(*res) if sum(mem in r for r in res) / len(res) >= min_share}
                    if got:
                        found[b] = got
            if not found:
                break
            self.bits.update(found)
        for b in range(top):
            if b in self.bits:
                continue
            with_b = [self.groups.get(g, set()) for m, g in pairs if m >> b & 1]
            without = [self.groups.get(g, set()) for m, g in pairs if not m >> b & 1]
            if not with_b:
                continue
            got = set()
            for mem in set().union(*with_b):
                a = sum(mem in s for s in with_b) / len(with_b)
                z = sum(mem in s for s in without) / len(without) if without else 0.0
                if a >= min_share and a - z >= min_lift:
                    got.add(mem)
            if got:
                self.bits[b] = got
        ok = sum(self.group_for(m, add=False) == g for m, g in pairs)
        self.agree = ok / len(pairs) if pairs else 0.0
        return self

    def know(self, bits, pairs=()):
        """Each bit's members as given, where vanilla's pairs leave them open (bits only ever set together)."""
        self.bits = {b: set(m) for b, m in bits.items()}
        self.zero = 0 if any(not m and g == 0 for m, g in pairs) else None
        ok = sum(self.group_for(m, add=False) == g for m, g in pairs)
        self.agree = ok / len(pairs) if pairs else 0.0
        return self

    def members(self, mask):
        out = set()
        for b in range(mask.bit_length()):
            if mask >> b & 1:
                if b not in self.bits:
                    return None
                out |= self.bits[b]
        return out

    def change(self, old_mask, new_mask, old_group, add=True):
        """The group for new_mask made from the row's own PR group: members of removed bits out,
        of added bits in (what the PR adds beyond the SNES bits stays). A member a kept bit also
        gives stays. None for an unknown bit."""
        if not new_mask and self.zero is not None:
            return self.zero
        gone, new = self.members(old_mask & ~new_mask), self.members(new_mask & ~old_mask)
        if gone is None or new is None:
            return None
        kept = set().union(*(self.bits[b] for b in range(new_mask.bit_length())
                             if new_mask >> b & old_mask >> b & 1 and b in self.bits))
        mem = (self.groups.get(old_group, set()) - (gone - kept)) | new
        return self._group(mem, add)

    def _group(self, mem, add=True):
        if not mem:
            return 0
        for g in sorted(self.groups):
            if self.groups[g] == mem:
                return g
        if not add:
            return None
        g = max(self.groups) + 1
        for m in sorted(mem):
            self.t.add({self.key: g, **dict(zip(self.cols, m))})
        self.groups[g] = mem
        return g

    def group_for(self, mask, add=True):
        """The group id for a SNES mask; None when a bit has no learned member."""
        if not mask and self.zero is not None:
            return self.zero
        mem = self.members(mask)
        return None if mem is None else self._group(mem, add)


class BitIds:
    """A SNES bit mask the PR keeps as one id, not a group (a weapon's elements -> its attribute_id).
    learn() takes each bit's id from vanilla's one-bit masks (majority); id_for(mask) is then the id of
    the mask's lowest bit that has a nonzero one (a bit the PR drops, as the air of a fire-and-air
    weapon, gives 0), 0 for no bits, None when a set bit was never seen alone and no bit gives an id."""

    def __init__(self):
        self.bits, self.agree, self.n = {}, 0.0, 0

    def learn(self, pairs):
        by = {}
        for mask, pid in pairs:
            if mask and not mask & (mask - 1):
                by.setdefault(mask.bit_length() - 1, Counter())[pid] += 1
        self.bits = {b: c.most_common(1)[0][0] for b, c in by.items()}
        self.n = len(pairs)
        self.agree = sum(self.id_for(m) == p for m, p in pairs) / self.n if pairs else 0.0
        return self

    def id_for(self, mask):
        if not mask:
            return 0
        unknown = False
        for b in range(mask.bit_length()):
            if mask >> b & 1:
                if b not in self.bits:
                    unknown = True
                elif self.bits[b]:
                    return self.bits[b]
        return None if unknown else 0

    def describe(self):
        return f"{len(self.bits)} bits ({self.agree:.0%} of {self.n})"


@dataclass
class Fit:
    kind: str                     # identity / ratio / table / none
    ratio: float = 1.0
    table: dict = field(default_factory=dict)
    agree: float = 0.0            # share of vanilla pairs the conversion reproduces
    n: int = 0

    def convert(self, value, pr_vanilla=None, snes_vanilla=None):
        """A mod's SNES value in PR terms. Unchanged values keep the PR's own (its rebalance stays)."""
        if snes_vanilla is not None and value == snes_vanilla and pr_vanilla is not None:
            return pr_vanilla
        if self.kind == "identity":
            return value
        if self.kind == "ratio":
            return int(round(value * self.ratio))
        if self.kind == "table":
            if value in self.table:
                return self.table[value]
            return value
        return pr_vanilla if pr_vanilla is not None else value

    def describe(self):
        if self.kind == "ratio":
            return f"ratio {self.ratio:.3g} ({self.agree:.0%} of {self.n})"
        if self.kind == "table":
            return f"table of {len(self.table)} values ({self.agree:.0%} of {self.n})"
        return f"{self.kind} ({self.agree:.0%} of {self.n})"


def fit(pairs, min_agree=0.6):
    """The conversion that best reproduces vanilla's (snes, pr) value pairs. A PR column that never
    varies, or a SNES field that never does, gives no conversion ('none') unless every pair is equal."""
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    n = len(pairs)
    if not n:
        return Fit("none")
    same = sum(1 for a, b in pairs if a == b) / n
    if same >= min_agree:
        return Fit("identity", agree=same, n=n)
    if len({b for _, b in pairs}) < 2 or len({a for a, _ in pairs}) < 2:
        return Fit("none", agree=same, n=n)
    nz = [(a, b) for a, b in pairs if a and b]
    if len(nz) >= n / 2:
        ratios = sorted(b / a for a, b in nz)
        r = ratios[len(ratios) // 2]
        ok = sum(1 for a, b in pairs if abs(round(a * r) - b) <= max(1, 0.02 * abs(b))) / n
        if ok >= min_agree:
            return Fit("ratio", ratio=r, agree=ok, n=n)
    by = {}
    for a, b in pairs:
        by.setdefault(a, Counter())[b] += 1
    table = {a: c.most_common(1)[0][0] for a, c in by.items()}
    ok = sum(1 for a, b in pairs if table[a] == b) / n
    if ok >= min_agree and len(table) <= n / 2 and len(set(table.values())) >= 2:
        return Fit("table", table=table, agree=ok, n=n)
    return Fit("none", agree=max(same, ok), n=n)
