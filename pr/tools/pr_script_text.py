"""PR scripts as text and back to the game's JSON: an event, monster AI or battle script to read, compare and edit by the line.

pr_script.py prints a script to read (dumps, scene) and changes one from Python. This prints one with nothing left out,
steady enough to compare two versions with a diff, and turns the text back into the script:

    # script sc_e_0001
    # SystemFlag: {"SkipInitialize":0,"KeepPlayerPuppet":1,"KeepBadStatusVisual":0,"RidingVehicle":0}
    == Main: 6 commands
    Main: Nop
        Msg  "MSG_KETTLE_01"  ;; "The kettle is on the stove."
        Branch 3 1 ->Done  "ScenarioFlag1" "＝" "imm"
        @Move 2 1  r:0.5  ; walks to the door
    Done: Nop
        Exit

  .venv/Scripts/python tools/pr_script_text.py show NAME|FILE|FOLDER... [-o OUT] [--numbers] [--text | --text-folder DIR]
  .venv/Scripts/python tools/pr_script_text.py compile TEXT [-o OUT.json]
  .venv/Scripts/python tools/pr_script_text.py check FOLDER...     every script under it, to text and back: all the same?

A line: the command's label and a colon (if it has one), "@" for a puppet's command (type 2), the command, its whole
numbers, "r:" and its decimal numbers, its texts in quotes, then ";" and the script's own comment. ";;" and what follows
is for the reader only (the line of text a key stands for) and is never read back. Zeros and empty texts at the END of
each list are left out. Where a command names another (pr_script.JUMP_OPERANDS), "->Label" stands for that command's
number ("->#12" when it has no label of its own), so no line changes when commands are added above it.

"==" lines mark where each routine of the Segments list starts. "#" lines at the top hold the rest of the script, each
as the game's own JSON: "# script" its Name, "# keys:" the order of its parts when that isn't the usual one, "# <part>:"
every part that isn't empty. "##" starts a remark of your own, anywhere. compile takes the text of one script: what show
writes for several at once is for reading and comparing.

Writing one yourself, you may leave out: the "#" lines (those parts are then empty, and the script takes its name from
the file), the count after "== Main" (the routine then runs to the next "==" line or the end), zeros and empty texts at
the end of a command's lists. The game goes on with the command AFTER the one a jump names, so name a labelled Nop.

Not every command is shaped like an event's: a monster's AI script has commands with a label and a mnemonic and nothing
else, or with two whole numbers only. A short code says which, so that nothing is guessed on the way back:

    lmotc/i8r8s8    the usual command (the code is left out for it)
    lmotc/i8R8s8    as pr_script.op() makes one: whole numbers among the decimal ones
    lmotc/i*r*s*    the lists are exactly as long as what is written (written "none")
    lmo/i*          label, mnemonic, operands with whole numbers only
    lm              label and mnemonic only

Before the "/" the fields in their order: l label, m mnemonic, o operands (O: there but null), t type, c comment (C:
there but null). After it the lists in their order: i whole numbers, r decimal numbers (R: each one whole or decimal
as it is written, 2 or 2.0), s texts; 8: eight entries, the empty ones at the end left out of the line; *: exactly the
entries written. "~code" after a command gives its shape, "# shape:" at the top gives it once for a whole script, and
a command that fits no line at all is written whole after "!".
"""
import argparse
import collections
import copy
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pr_script as S  # noqa: E402

MNEMONICS, SEGMENTS = "Mnemonics", "Segments"
MAIN_TYPE, PUPPET_TYPE = 1, 2
PUPPET_MARK, TYPE_MARK, SHAPE_MARK, RAW_MARK = "@", "type=", "~", "!"
TARGET_MARK, NUMBER_MARK, REALS_MARK = "->", "#", "r:"
COMMENT_MARK, SAID_MARK = ";", ";;"
SEGMENT_MARK, HEADER_MARK, REMARK_MARK = "==", "#", "##"
NAME_LINE, KEYS_LINE, SHAPE_LINE = "script", "keys", "shape"
INDENT = "    "
NUMBER_WIDTH = 5
SEGMENT_KEYS = ("Label", "EntryPoint", "Count")
# the parts of a script in the order most of the game's scripts have them, and what a part is when the text has none
STANDARD_KEYS = ("SystemFlag", SEGMENTS, "ScriptLocal", "ScriptLocalValue", MNEMONICS, "Animations", "Name", "Title")
DEFAULTS = {"SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": 0, "KeepBadStatusVisual": 0, "RidingVehicle": 0},
            "ScriptLocal": [], "ScriptLocalValue": [], "Animations": [], "Title": {"main": "", "sub": ""}}

FIELDS = {"label": "l", "mnemonic": "m", "operands": "o", "type": "t", "comment": "c"}
LISTS = {"iValues": "i", "rValues": "r", "sValues": "s"}
NULL = {"operands": "O", "comment": "C"}
MIXED_REALS = "R"
PADDED, AS_WRITTEN, PAD_LENGTH = "8", "*", 8
STANDARD = "lmotc/i8r8s8"
ALIASES = {"none": "lmotc/i*r*s*"}
EMPTY = {"i": 0, "r": 0.0, "R": 0, "s": ""}
SHAPE = re.compile(r"[lmoOtcC]+(/([irRs][8*])*)?")
WORD = re.compile(r"\w+")
WHOLE = re.compile(r"-?\d+")
LABEL = re.compile(r"[^\s:!#=;@~\"][^\s:]*")   # in front of its command and after "->": it may not look like anything else
NUMBERED = re.compile(rf" {{0,{NUMBER_WIDTH - 1}}}\d+  ")
SEGMENT = re.compile(r"== (.*?)(?:: (\d+) commands?)?")
HEADER = re.compile(r"# (\S+):(?: (.*))?")
DECODER = json.JSONDecoder()


def same(a, b):
    """Equal as the game's JSON: 0 isn't 0.0, and the fields are in the same order."""
    return json.dumps(a) == json.dumps(b)


def as_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def is_script(data):
    return isinstance(data, dict) and isinstance(data.get(MNEMONICS), list)


def is_label(text):
    return isinstance(text, str) and LABEL.fullmatch(text) is not None


def one_line(text):
    return "\n" not in text and "\r" not in text


def targets(command):
    """{place among its whole numbers: command number} for each command this one names (pr_script.JUMP_OPERANDS)."""
    operands = command.get("operands") if isinstance(command, dict) else None
    ints = operands.get("iValues") if isinstance(operands, dict) else None
    if not isinstance(ints, list):
        return {}
    return {k: ints[k] for k in S.JUMP_OPERANDS.get(command.get("mnemonic"), ()) if k < len(ints) and type(ints[k]) is int}


# --- a command's shape ------------------------------------------------------------------------------------------------

def _list_code(key, items):
    if key not in LISTS or not isinstance(items, list):
        return None
    letter = LISTS[key]
    kinds = {type(i) for i in items}
    if letter == "r" and int in kinds and kinds <= {int, float}:
        letter = MIXED_REALS
    elif kinds - {{"i": int, "r": float, "s": str}[letter]}:
        return None
    if letter in ("r", MIXED_REALS) and not all(math.isfinite(i) for i in items):
        return None
    return letter + (PADDED if len(items) == PAD_LENGTH else AS_WRITTEN)


def shape_of(command):
    """The command's code, or None when it can't be written as a line (it is then written whole)."""
    if not isinstance(command, dict) or not {"label", "mnemonic"} <= set(command):
        return None
    label, name = command["label"], command["mnemonic"]
    if not (label == "" or is_label(label)) or not isinstance(name, str) or not WORD.fullmatch(name):
        return None
    code, lists = "", None
    for key, value in command.items():
        if key not in FIELDS:
            return None
        if key in NULL and value is None:
            code += NULL[key]
            continue
        code += FIELDS[key]
        if (key == "type" and type(value) is not int) or (key == "comment" and not isinstance(value, str)):
            return None
        if key == "operands":
            if not isinstance(value, dict):
                return None
            parts = [_list_code(k, v) for k, v in value.items()]
            if None in parts:
                return None
            lists = "".join(parts)
    return code if lists is None else f"{code}/{lists}"


def shape_name(code):
    """The code as it is written on a line: its short name when it has one."""
    return next((name for name, long in ALIASES.items() if long == code), code)


def read_shape(written):
    """(the fields' letters in order, {list letter: "8" or "*"}) of a written code."""
    code = ALIASES.get(written, written)
    if not SHAPE.fullmatch(code):
        raise ValueError(f"{written} is not a command shape (they are listed at the top of pr_script_text.py)")
    fields, _, lists = code.partition("/")
    if len(set(fields.lower())) < len(fields) or len(set(lists[::2].lower())) < len(lists) // 2:
        raise ValueError(f"{written} names a field twice")
    return fields, {lists[i]: lists[i + 1] for i in range(0, len(lists), 2)}


def usual_shape(commands):
    """The shape most commands of the script have (the usual one when it is among the most common)."""
    counts = collections.Counter(filter(None, map(shape_of, commands)))
    best = max(counts.values(), default=0)
    if counts[STANDARD] == best:
        return STANDARD
    return next(code for code, count in counts.items() if count == best)


# --- script -> text ---------------------------------------------------------------------------------------------------

def _trimmed(items, empty, keep=0):
    """Without the run of `empty` at the end, but never shorter than `keep`."""
    end = len(items)
    while end > keep and same(items[end - 1], empty):
        end -= 1
    return items[:end]


def _real(value, mixed=False):
    """A decimal number as short as it reads back the same; among whole numbers (mixed) it keeps its point."""
    if mixed and type(value) is int:
        return str(value)
    short = format(value, "g")
    short = short if float(short) == value else repr(value)
    return short + ".0" if mixed and WHOLE.fullmatch(short) else short


def plain_key(key):
    """A part's name that can stand in front of its value on a "#" line."""
    return isinstance(key, str) and len(key.split()) == 1 and key not in (KEYS_LINE, SHAPE_LINE)


def plain_comment(text):
    """Can be written as it is after ";" (otherwise it is written in quotes)."""
    return bool(text) and text == text.strip() and not (text.startswith('"') or SAID_MARK in text or not one_line(text))


def plain_segments(found, count):
    """The Segments list can be written as "==" lines among `count` commands and read back."""
    if not isinstance(found, list):
        return False
    at = 0
    for segment in found:
        if not isinstance(segment, dict) or tuple(segment) != SEGMENT_KEYS:
            return False
        label, entry, length = segment.values()
        if not isinstance(label, str) or label != label.strip() or not one_line(label):
            return False
        if type(entry) is not int or type(length) is not int or length < 0 or not at <= entry <= count:
            return False
        at = entry
    return True


def names(commands, segments):
    """{command number: the name a jump to it is shown by}: its own label, or its routine's."""
    commands = [c if isinstance(c, dict) else {} for c in commands]
    labels = collections.Counter(str(c.get("label") or "") for c in commands)
    found = {s["EntryPoint"]: str(s.get("Label") or "") for s in segments
             if isinstance(s, dict) and isinstance(s.get("EntryPoint"), int)}
    seen = collections.Counter(found.values())
    found = {n: label for n, label in found.items() if is_label(label) and seen[label] == 1 and labels[label] == 0}
    for number, command in enumerate(commands):
        label = command.get("label")
        if is_label(label) and labels[label] == 1:
            found[number] = label
    return found


def _lists(command, code, known):
    """The operand lists of a command as the parts of its line: {"i": ..., "r": ..., "s": ...}."""
    to = targets(command)
    parts = {}
    for key, items in (command.get("operands") or {}).items():
        letter = LISTS[key]
        mixed = letter == "r" and MIXED_REALS in code
        if len(items) == PAD_LENGTH:
            keep = max(to) + 1 if letter == "i" and to else 0
            items = _trimmed(items, EMPTY[MIXED_REALS if mixed else letter], keep)
        if letter == "i":
            words = [TARGET_MARK + known.get(v, f"{NUMBER_MARK}{v}") if k in to else str(v) for k, v in enumerate(items)]
        elif letter == "s":
            words = [json.dumps(s, ensure_ascii=False) for s in items]
        else:
            words = [_real(r, mixed) for r in items]
        parts[letter] = " ".join(words)
    return parts


def line(command, known, said=None, usual=STANDARD):
    """One command as text (without its number). known: names(); said: a function, text key -> its line of text or "";
    usual: the shape that goes unsaid."""
    code = shape_of(command)
    if code is None:
        return RAW_MARK + as_json(command)
    kind = command.get("type", MAIN_TYPE)
    mark = PUPPET_MARK if kind == PUPPET_TYPE else "" if kind == MAIN_TYPE else f"{TYPE_MARK}{kind} "
    lists = _lists(command, code, known)
    whole, reals, strings = (lists.get(letter, "") for letter in "irs")
    parts = [mark + command["mnemonic"] + (f" {whole}" if whole else "")]
    parts += [REALS_MARK + reals] if reals else []
    parts += [strings] if strings else []
    if code != usual:
        parts.append(SHAPE_MARK + shape_name(code))
    comment = command.get("comment") or ""
    if comment:
        parts.append(f"{COMMENT_MARK} " + (comment if plain_comment(comment) else json.dumps(comment, ensure_ascii=False)))
    if said:
        keys = (command.get("operands") or {}).get("sValues") or []
        text = next((t for t in (said(k) for k in keys if k) if t), "")
        if text:
            parts.append(f"{SAID_MARK} " + json.dumps(text, ensure_ascii=False))
    label = command["label"]
    return (f"{label}: " if label else INDENT) + "  ".join(parts)


def _header(data, usual, segments_shown):
    lines = []
    name = data.get("Name")
    plain_name = isinstance(name, str) and name == name.strip() and one_line(name)
    if "Name" in data and plain_name:
        lines.append(f"{HEADER_MARK} {NAME_LINE} {name}".rstrip())
    if tuple(data) != STANDARD_KEYS:
        lines.append(f"{HEADER_MARK} {KEYS_LINE}: " + (" ".join(data) if all(map(plain_key, data)) else as_json(list(data))))
    if usual != STANDARD:
        lines.append(f"{HEADER_MARK} {SHAPE_LINE}: {shape_name(usual)}")
    for key, value in data.items():
        if key == MNEMONICS or (key == "Name" and plain_name) or (key == SEGMENTS and segments_shown):
            continue
        if key not in DEFAULTS or not same(value, DEFAULTS[key]):
            lines.append(f"{HEADER_MARK} " + (f"{key}: {as_json(value)}" if plain_key(key) else as_json({key: value})))
    return lines


def show(data, numbers=False, said=None):
    """The whole script as text. numbers: each command's number in front, as pr_script.dumps has them (they change when
    a command is added: leave them out to compare two versions). said: a function, text key -> its line of text."""
    commands = data[MNEMONICS]
    segments = data.get(SEGMENTS)
    segments_shown = plain_segments(segments, len(commands))
    known = names(commands, segments if isinstance(segments, list) else [])
    usual = usual_shape(commands)
    starts = collections.defaultdict(list)
    for segment in segments if segments_shown else []:
        starts[segment["EntryPoint"]].append(f"{SEGMENT_MARK} {segment['Label']}: {segment['Count']} commands")
    lines = _header(data, usual, segments_shown)
    for number, command in enumerate(commands):
        lines += starts.get(number, [])
        lines.append((f"{number:>{NUMBER_WIDTH}}  " if numbers else "") + line(command, known, said, usual))
    lines += starts.get(len(commands), [])
    return "\n".join(lines) + "\n"


# --- text -> script ---------------------------------------------------------------------------------------------------

class Unreadable(ValueError):
    """A line that isn't the text form: says which line (0: no one line) and why."""

    def __init__(self, why, line=0, row=""):
        front, end = (f"line {line}: ", f"\n    {row.strip()}") if line else ("", "")
        super().__init__(f"{front}{why}{end}")
        self.why, self.line = why, line


class _Line:
    """One command line taken apart, before its lists are filled out to its shape."""

    def __init__(self):
        self.label, self.kind, self.name, self.code, self.comment = "", None, "", None, None
        self.ints, self.reals, self.strings = [], None, []


def _tail(text, into):
    """Reads the texts and the comment into `into`; gives back the other words of the line."""
    words, at = [], 0
    while at < len(text):
        if text[at].isspace():
            at += 1
        elif text[at] == '"':
            value, at = DECODER.raw_decode(text, at)
            into.strings.append(value)
        elif text.startswith(SAID_MARK, at):
            break
        elif text[at] == COMMENT_MARK:
            rest = text[at + 1:].strip()
            if rest.startswith('"'):
                into.comment, end = DECODER.raw_decode(rest)
                if rest[end:].strip() and not rest[end:].strip().startswith(SAID_MARK):
                    raise ValueError("text after a comment in quotes (only ;; may follow)")
            else:
                into.comment = rest.split(SAID_MARK)[0].strip()
            break
        else:
            end = at
            while end < len(text) and not text[end].isspace():
                end += 1
            words.append(text[at:end])
            at = end
    return words


def _taken_apart(text):
    found = _Line()
    if not text[0].isspace():
        found.label, colon, text = text.partition(": ")
        if not colon or not is_label(found.label):
            raise ValueError("a command without a label starts with four spaces")
    words = _tail(text, found)
    if words and words[0].startswith(TYPE_MARK):
        found.kind = int(words.pop(0)[len(TYPE_MARK):])
    if not words:
        raise ValueError("no command")
    found.name = words.pop(0)
    if found.name.startswith(PUPPET_MARK):
        found.kind, found.name = PUPPET_TYPE, found.name[1:]
    if not WORD.fullmatch(found.name):
        raise ValueError(f"{found.name} is not a command's name")
    for word in words:
        if word.startswith(SHAPE_MARK):
            found.code = word[1:]
        elif word.startswith(REALS_MARK):
            found.reals = [word[len(REALS_MARK):]]
        elif found.reals is not None:
            found.reals.append(word)
        elif word.startswith(TARGET_MARK):
            found.ints.append(word)
        elif WHOLE.fullmatch(word):
            found.ints.append(int(word))
        else:
            raise ValueError(f"{word} is not a whole number (texts go in quotes, decimals after r:)")
    return found


def _filled(items, letter, length):
    if length == AS_WRITTEN:
        return items
    if len(items) > PAD_LENGTH:
        raise ValueError(f"more than {PAD_LENGTH} values in one list")
    return items + [EMPTY[letter]] * (PAD_LENGTH - len(items))


def _command(found, usual):
    """The command in the shape its line (or the script) names; jumps by name are still names."""
    code = ALIASES.get(found.code or usual, found.code or usual)
    fields, lengths = read_shape(code)
    reals = [r for r in found.reals or [] if r]
    written = {"i": found.ints, "s": found.strings,
               "r": [float(r) for r in reals] if "r" in lengths else [],
               "R": [int(r) if WHOLE.fullmatch(r) else float(r) for r in reals] if MIXED_REALS in lengths else []}
    spare = [items for letter, items in (("i", found.ints), ("s", found.strings)) if items and letter not in lengths]
    if reals and not {"r", MIXED_REALS} & set(lengths):
        spare.append(reals)
    if spare:
        raise ValueError(f"this command's shape ({found.code or usual}) has no place for {spare[0][0]!r}")
    if found.kind is not None and "t" not in fields:
        raise ValueError("this command's shape has no type: no @ or type= in front")
    if found.comment is not None and "c" not in fields:
        raise ValueError("this command's shape has no comment")
    lists = {key: _filled(written[letter], letter, lengths[letter])
             for letter in lengths for key in [k for k, v in LISTS.items() if v == letter.lower()]}
    kind = MAIN_TYPE if found.kind is None else found.kind
    if code == STANDARD:   # the usual command, as pr_script makes one
        return S.op(found.name, i=lists["iValues"], s=lists["sValues"], r=lists["rValues"], label=found.label, kind=kind,
                    comment=found.comment or "")
    values = {"l": found.label, "m": found.name, "o": lists, "O": None, "t": kind, "c": found.comment or "", "C": None}
    keys = {v: k for k, v in FIELDS.items()}
    return {keys[letter.lower()]: values[letter] for letter in fields}


def _resolve(written, known):
    """Puts the number of the command each "->Name" stands for in its place. written: [(command, line number, its
    text)] of the commands read from lines; known: names()."""
    numbers = {name: number for number, name in known.items()}
    for command, number, row in written:
        ints = (command.get("operands") or {}).get("iValues") or []
        for slot, value in enumerate(ints):
            if not (isinstance(value, str) and value.startswith(TARGET_MARK)):
                continue
            name = value[len(TARGET_MARK):]
            if name.startswith(NUMBER_MARK) and WHOLE.fullmatch(name[1:]):
                ints[slot] = int(name[1:])
            elif name in numbers:
                ints[slot] = numbers[name]
            else:
                raise Unreadable(f"{value}: no command or routine has the label {name} (or more than one has)", number, row)


def _header_line(row, parts, meta):
    words = row.split(None, 2)
    if len(words) > 1 and words[1] == NAME_LINE:
        parts["Name"] = words[2] if len(words) > 2 else ""
        return
    if row.startswith("# {"):
        parts.update(json.loads(row[2:]))
        return
    found = HEADER.fullmatch(row)
    if not found:
        raise ValueError("a # line is '# part: value'; start a remark with ##")
    key, value = found[1], found[2] or ""
    if key == KEYS_LINE:
        meta[key] = json.loads(value) if value.startswith("[") else value.split()
    elif key == SHAPE_LINE:
        read_shape(value)
        meta[key] = value
    else:
        parts[key] = json.loads(value)


def compile_text(text, name=""):
    """The script the text stands for. name: its Name when the text gives none."""
    parts, meta = {}, {}
    commands, written, segments, open_ended = [], [], [], []
    for number, row in enumerate(text.split("\n"), 1):
        row = row.rstrip()
        if not row.strip() or row.startswith(REMARK_MARK):
            continue
        try:
            if row.startswith(HEADER_MARK):
                named = "Name" in parts
                _header_line(row, parts, meta)
                if commands or segments or (named and row.split()[1] == NAME_LINE):
                    raise ValueError("a second script starts here (the # lines go at the top): compile one script at a time")
            elif row.startswith(SEGMENT_MARK):
                label, count = SEGMENT.fullmatch(row).groups()
                for segment in open_ended:
                    segment["Count"] = len(commands) - segment["EntryPoint"]
                open_ended = []
                segments.append({"Label": label, "EntryPoint": len(commands), "Count": int(count or 0)})
                if count is None:
                    open_ended.append(segments[-1])
            else:
                row = row[NUMBERED.match(row).end():] if NUMBERED.match(row) else row
                if row.startswith(RAW_MARK):
                    commands.append(json.loads(row[1:]))
                else:
                    commands.append(_command(_taken_apart(row), meta.get(SHAPE_LINE, STANDARD)))
                    written.append((commands[-1], number, row))
        except (ValueError, AttributeError) as e:
            raise Unreadable(str(e), number, row) from e
    for segment in open_ended:
        segment["Count"] = len(commands) - segment["EntryPoint"]
    keys = meta.get(KEYS_LINE, list(STANDARD_KEYS))
    held = {**copy.deepcopy(DEFAULTS), "Name": name, SEGMENTS: segments, **parts, MNEMONICS: commands}
    missing = [k for k in keys if k not in held]
    if missing:
        raise Unreadable(f"'# keys:' names {missing[0]} and no '# {missing[0]}:' line gives it")
    data = {key: held[key] for key in keys}
    found = data.get(SEGMENTS, segments)
    _resolve(written, names(commands, found if isinstance(found, list) else []))
    return data


def comes_back(data):
    """Shown and compiled, the script is itself again (with and without numbers in front)."""
    return all(same(compile_text(show(data, numbers)), data) for numbers in (False, True))


def stale_counts(data):
    """The routines whose count isn't the distance to the next routine (or the end): a count left as it was written
    when commands were added."""
    segments = [s for s in data.get(SEGMENTS) or [] if isinstance(s, dict) and type(s.get("EntryPoint")) is int]
    ends = [s["EntryPoint"] for s in segments[1:]] + [len(data[MNEMONICS])]
    return [f"{s.get('Label')}: {s.get('Count')} commands written, {end - s['EntryPoint']} to the next routine"
            for s, end in zip(segments, ends) if s.get("Count") != end - s["EntryPoint"]]


# --- files and the command line ---------------------------------------------------------------------------------------

def read_script(path):
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    if not is_script(data):
        raise ValueError(f"{path} is not a script (it has no {MNEMONICS} list)")
    return data


def script_files(path):
    """`path` itself, every script (a .json with a Mnemonics list) under the folder `path`, or the game's files of the
    script named `path` (pr_script.all_paths)."""
    if os.path.isfile(path):
        return [path]
    if not os.path.isdir(path):
        try:
            return S.all_paths(os.path.splitext(os.path.basename(path))[0]) if os.path.basename(path) == path else []
        except OSError:   # (the game's data isn't extracted)
            return []
    out = []
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for n in sorted(files):
            if n.lower().endswith(".json"):
                with open(os.path.join(root, n), encoding="utf-8-sig", errors="replace") as f:
                    if f'"{MNEMONICS}"' in f.read():
                        out.append(os.path.join(root, n))
    return out


def read_texts(folder, language="en"):
    """{key: text} of every "key<TAB>text" line of the *_<language>.txt files under `folder`."""
    texts = {}
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for n in sorted(files):
            if n.endswith(f"_{language}.txt"):
                with open(os.path.join(root, n), encoding="utf-8-sig") as f:
                    for row in f.read().splitlines():
                        key, tab, text = row.partition("\t")
                        if tab:
                            texts[key] = text
    return texts


def _write(out, text):
    if out is None:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(text)
    else:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(f"wrote {out}")


def cmd_show(a):
    said = S.text if a.text else None
    if a.text_folder:
        said = lambda key, texts=read_texts(a.text_folder, a.lang): texts.get(key, "")  # noqa: E731
    files = [f for path in a.path for f in script_files(path)]
    if not files:
        raise SystemExit("no script found: " + ", ".join(a.path))
    if a.out and os.path.abspath(a.out) in {os.path.abspath(f) for f in files}:
        raise SystemExit(f"{a.out} is the script itself: give -o another name")
    parts = [(f"### {f.replace(os.sep, '/')}\n" if len(files) > 1 else "") + show(read_script(f), a.numbers, said)
             for f in files]
    _write(a.out, "\n".join(parts))
    return 0


def cmd_compile(a):
    with open(a.path, encoding="utf-8-sig") as f:
        data = compile_text(f.read(), os.path.splitext(os.path.basename(a.out or a.path))[0])
    for stale in stale_counts(data):
        print(f"warning: {stale}", file=sys.stderr)
    _write(a.out, json.dumps(data, ensure_ascii=False, indent=4) + "\n")
    return 0


def cmd_check(a):
    files = [f for path in a.path for f in script_files(path)]
    changed = [f for f in files if not comes_back(read_script(f))]
    for f in changed:
        print(f"doesn't come back the same: {f.replace(os.sep, '/')}")
    print(f"{len(files)} scripts, {len(files) - len(changed)} come back the same")
    return 1 if changed or not files else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show", help="print scripts as text")
    p.add_argument("path", nargs="+", help="a script .json, a folder (every script under it), or a game script's name")
    p.add_argument("-o", "--out")
    p.add_argument("--numbers", action="store_true", help="each command's number in front")
    p.add_argument("--text", action="store_true", help="each line of dialogue beside its key (pr_script.text)")
    p.add_argument("--text-folder", metavar="DIR", help="the same, from the message .txt files under DIR")
    p.add_argument("--lang", default="en", help="with --text-folder: which language's files (default en)")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("compile", help="turn the text back into the game's JSON")
    p.add_argument("path")
    p.add_argument("-o", "--out")
    p.set_defaults(fn=cmd_compile)
    p = sub.add_parser("check", help="every script to text and back: is each one the same again?")
    p.add_argument("path", nargs="+")
    p.set_defaults(fn=cmd_check)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (OSError, ValueError) as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    sys.exit(main())
