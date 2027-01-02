"""A duet's route: what the party does, once, for both games. One line a stop, in the SNES game's own rooms and cells:

    # a comment
    leg narshe The raid on Narshe           a leg: an id, a title. It ends with a save on both sides
    c38,38                                  step onto the cell (a door, a trigger, a stair)
    c14,12 side=below                       ... from that side
    e3 answer 1                             talk to person 3 of the room, answer the second choice
    p6                                      talk to a character of the story who stands there and isn't with the party (FF VI: 6 is Celes)
    a20,14                                  the action key at a cell (a chest, a sign)
    ride | fly90,60 | land                  the airship
    deck                                    ... from the air down to its deck
    switch                                  the next of the parties a scene split the characters into
    free                                    only wait until the party is the player's again
    veldt                                   fights on the Veldt until one brings Gau (FF VI), who gets dried meat
    hunt                                    fights where the party stands until one takes it somewhere else (FF VI's Zone Eater)
    wait                                    do nothing until something begins by itself (a scene on a clock), and watch it
    wait idle=110                           do nothing for so many seconds of the game's clock (somebody's health runs down)
    c13,13 tame                             ... with the room's people gone (a hack's own broken script stops the SNES game at a touch)
    c13,13 over                             ... over a floor whose tiles come and go
    e5 party=0,4,5,6                        the party a party menu is to make (groups divided by /)
    e2 loose                                enemies walk into the party on the way: the port fights the same ones
    e0 does=5                               the party does this in the stop's battles, no blows: a SNES command (5: Steal), or a
                                            command and its attack (2:16)
    roam404e0/e1 skip=port why              through rooms whose ways on are drawn by lot, until both people of room 404 are spoken to
                                            (until=7:22: or word 7 of the story is 22); roam405c23,19: until that cell is in reach
    e11 gain=96                             what it brings is drawn by lot: played over, a moment later each time, until it brings this
                                            (SNES) item. The port is told what to draw (`port do snesev play rolls N` before it)
    e0 buy=254x3,232                        a shop's keeper: this is bought (SNES items; every shop's goods and prices are compared)
    c5,6 port=c7,9                          where the port's cell isn't the one the room table gives
    c5,6 skip=port why the port has no such stop
    c5,8 lose                               the stop's first battle is one the story wants lost: nobody is kept from harm in it
    e3 with                                 the port played this with the stop before it, in one scene: both are compared there
    port do fights on                       a step of the port's batch language, there only

There is nothing to expect in it: what the SNES game does is what the port must do."""
import hashlib
import re

TARGET = re.compile(r"[ca]\d+,\d+$|[ep]\d+$|fly\d+,\d+$|ride$|deck$|land$|free$|wait$|veldt$|hunt$|switch$|roam\d+(c\d+,\d+|e\d+(/e\d+)*)$")
OPTION = re.compile(r"(side=(above|below|left|right)|secs=\d+|port=\S+|skip=(port|snes)|party=[\d,/]+|does=\d+(:\d+)?|buy=\d+(x\d+)?(,\d+(x\d+)?)*|bet=\d+(:\d)?|idle=\d+|gain=\d+|until=\d+:\d+|loose|lose|over|tame|with)$")


def gain(options):
    """The item a stop of chance has to bring, or None."""
    return next((int(o[5:]) for o in options if o.startswith("gain=")), None)


def does(options):
    words = next((o[5:] for o in options if o.startswith("does=")), "").split(":")
    return (int(words[0]), int(words[1]) if words[1:] else 0xFF) if words[0] else None


def buys(options):
    """[(item, how many)] a stop buys."""
    words = next((o[4:] for o in options if o.startswith("buy=")), "")
    return [(int(i), int(n or 1)) for i, _, n in (x.partition("x") for x in words.split(",") if x)]


def bets(options):
    """(item, which of the party fights: 0 the first) a stop bets at the Coliseum, or None."""
    words = next((o[4:] for o in options if o.startswith("bet=")), "").split(":")
    return (int(words[0]), int(words[1]) if words[1:] else 0) if words[0] else None


class Stop:
    def __init__(self, leg, n, line, number):
        self.leg, self.n, self.line, self.number = leg, n, line, number
        words = line.split()
        self.target, self.answers, self.why, self.options = words[0], [], "", []
        if not TARGET.match(self.target):
            raise ValueError(f"line {number}: {self.target}?")
        answering = False
        for k, w in enumerate(words[1:], 1):
            if w == "answer" or answering and w.isdigit():
                answering = True                                # (the numbers after it)
                self.answers += [int(w)] if w != "answer" else []
                continue
            answering = False
            if not OPTION.match(w):
                if self.skip:                               # (the rest is the reason)
                    self.why = " ".join(words[k:])
                    break
                raise ValueError(f"line {number}: {w}?")
            self.options.append(w)
        if self.skip and not self.why:
            raise ValueError(f"line {number}: skip= needs its reason")

    def option(self, name):
        return next((o.partition("=")[2] for o in self.options if o.startswith(name + "=")), None)

    @property
    def does(self):
        """(command, attack) the party is to use in the stop's battles, or None."""
        return does(self.options)

    @property
    def skip(self):
        return self.option("skip")

    @property
    def id(self):
        return f"{self.leg}.{self.n}"

    @property
    def parties(self):
        return [[int(x) for x in g.split(",")] for g in (self.option("party") or "").split("/") if g]


class Leg:
    def __init__(self, name, title):
        self.id, self.title, self.steps = name, title, []           # steps: Stop, or the text of a port's own step

    @property
    def stops(self):
        return [s for s in self.steps if isinstance(s, Stop)]

    @property
    def text(self):
        """What the SNES game plays of it: a change here makes its tape stale."""
        ports = lambda o: o in ("with", "skip=port") or o.startswith("port=")
        return "\n".join(" ".join([s.target, *(o for o in s.options if not ports(o)), *(["answer", *map(str, s.answers)] if s.answers else ())]) for s in self.stops)


class Route:
    def __init__(self, text):
        self.legs = []
        for k, raw in enumerate(text.splitlines(), 1):
            line = re.sub(r"(^|\s)#.*", "", raw).strip()
            if not line:
                continue
            word, _, rest = line.partition(" ")
            if word == "leg":
                name, _, title = rest.strip().partition(" ")
                if not re.fullmatch(r"[a-z0-9-]+", name) or any(x.id == name for x in self.legs):
                    raise ValueError(f"line {k}: a leg needs an id of its own")
                self.legs.append(Leg(name, title.strip()))
            elif not self.legs:
                raise ValueError(f"line {k}: a stop before the first leg")
            elif word == "port":
                self.legs[-1].steps.append(re.sub(r"^do ", "", rest.strip()))
            else:
                leg = self.legs[-1]
                leg.steps.append(Stop(leg.id, len(leg.stops) + 1, line, k))

    @classmethod
    def read(cls, path):
        with open(path, encoding="utf-8") as f:
            return cls(f.read())

    def leg(self, name):
        hit = next((x for x in self.legs if x.id == name), None)
        if hit is None:
            raise SystemExit(f"duet: no leg {name} (legs: {', '.join(x.id for x in self.legs)})")
        return hit

    def keys(self, rom, driver):
        """{leg: the tape's key}: the ROM, the driver's version and every leg up to this one."""
        out, h = {}, hashlib.sha1(hashlib.sha1(rom).digest() + driver.encode())
        for leg in self.legs:
            h.update(f"\nleg {leg.id}\n{leg.text}".encode())
            out[leg.id] = h.hexdigest()[:16]
        return out
