"""A palette's colors changed as a randomizer changes them, as a rule: the writer of PrKit/PaletteSwap.cs's text and its
twin for tests.

    Swap(places, rules)     places: which rule each place holds; rules: [(trade 0-7, degree -90..90)]
      one rule for all:     Swap.all(trade, degree)
      by brightness:        Swap.by_light({place 0-93: rule})      red + green + blue, 5 bits each
      by hue:               Swap.by_hue({place 0-63: rule})        hue(r, g, b)
    .text()                 "swap:<places>:<rules>"
    .map5(r, g, b)          a color of 5 bit parts, as the ROM would hold it
    merged([swaps])         by hue: the first that has a rule of its own for a place holds it

A randomizer only makes rules for the places its palette has. The remaster paints many colors between them, so the other
places take the rule of the nearest: by brightness the closest one; by hue the one with the fewest differing bits, the
most used of those.
"""
NEAR = 1.2


def apart(a, b):
    return max(a, b) / min(a, b) >= NEAR if a > 0 and b > 0 else abs(a - b) > 1


def hue(r, g, b):
    """Which parts are clearly apart (bits 2-0: red-green, red-blue, green-blue), and which is higher of two that aren't
    (bits 5-3)."""
    rg, rb, gb = apart(r, g), apart(r, b), apart(g, b)
    return rg << 2 | rb << 1 | gb | (r >= g and not rg) << 5 | (r >= b and not rb) << 4 | (g >= b and not gb) << 3


class Swap:
    def __init__(self, places, rules, own=()):
        self.places, self.rules = list(places), list(rules)
        self.own = frozenset(own)           # by hue: the places the palette itself had
        if len(self.places) not in (1, 64, 94) or len(self.rules) > 10:
            raise ValueError(f"a swap of {len(self.places)} places and {len(self.rules)} rules")

    @classmethod
    def all(cls, trade, degree):
        return cls([0], [(trade, degree)])

    @classmethod
    def _filled(cls, count, known, nearest):
        rules = sorted(set(known.values()))
        used = {rule: sum(1 for r in known.values() if r == rule) for rule in rules}
        places = [rules.index(known[p] if p in known else known[min(known, key=lambda k: nearest(p, k) + (-used[known[k]], k))])
                  for p in range(count)]
        return cls(places, rules, known)

    @classmethod
    def by_light(cls, known):
        return cls._filled(94, known, lambda p, k: (abs(p - k),))

    @classmethod
    def by_hue(cls, known):
        return cls._filled(64, known, lambda p, k: (bin(p ^ k).count("1"),))

    def text(self):
        if len(set(self.places)) == 1:
            t, d = self.rules[self.places[0]]
            return f"swap:0:{t}{d:+d}"
        used = sorted(set(self.places))
        return "swap:%s:%s" % ("".join(str(used.index(p)) for p in self.places),
                               ",".join("%d%+d" % self.rules[u] for u in used))

    def rule(self, r, g, b):
        place = {1: lambda: 0, 64: lambda: hue(r, g, b), 94: lambda: r + g + b}[len(self.places)]()
        return self.rules[self.places[place]]

    def map5(self, r, g, b):
        trade, degree = self.rule(r, g, b)
        if trade & 4:
            g, b = b, g
        if trade & 2:
            r, b = b, r
        if trade & 1:
            r, g = g, r
        parts = [r, g, b]
        low, middle, high = sorted(parts)
        far = abs(degree) / 90.0
        parts[parts.index(middle)] = int(round((1 - far) * middle + far * (low if degree < 0 else high)))
        return tuple(parts)


def merged(swaps):
    if len(swaps) == 1:
        return swaps[0]
    known = {}
    for swap in swaps:
        for place in swap.own:
            known.setdefault(place, swap.rules[swap.places[place]])
    rules = set(known.values())
    if not known or len(rules) > 10:        # more rules than the text has digits for: the first palette's
        return swaps[0]
    return Swap.by_hue(known)
