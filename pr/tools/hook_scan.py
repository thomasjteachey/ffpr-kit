"""Which game methods a plugin's C# patches, read from the source (hook_audit.py and ghidra/hook_sites.py).

It follows the ways the kit and the mods write a hook: Hooks.Patch with a type and a name or a method, a Harmony
instance's own Patch, HookGroup.Add, a variable holding the method, a helper that takes the type, the name or the
method (every call of it is followed, generic arguments too), and a loop over a list of names, of types or of a type's
methods picked by name. A patch whose target it can't work out is returned too ("unread"), never dropped: a comment
"hook-audit: <why>" on the call's line or the 3 lines above accepts one.

Not every patch in a compiled file is installed: one behind a method's "if (!Game.Is(PrGame.FF6)) return" is that
game's, and one in a method the plugin never gets to (from its own sources, by name) isn't put in by this plugin.

It also says which sources a plugin compiles: the plugin's folder and the kit's files PrKit.props includes for the
plugin's game, without the lines an #if for another game leaves out."""
import collections
import glob
import os
import re

MARK = "hook-audit:"
PLUMBING = ("Hooks.cs", "HookGroup.cs")   # the installer itself: its own Patch calls have no target of their own

Site = collections.namedtuple("Site", "path line how type method usings aliases accepted argc prefix every")
Unread = collections.namedtuple("Unread", "path line text accepted")

KEYWORDS = {"if", "for", "foreach", "while", "switch", "catch", "using", "lock", "return", "new", "typeof", "nameof",
            "default", "sizeof", "when", "fixed", "else", "do", "in", "is", "as", "await", "base", "this"}
ACCESSORS = {"PropertySetter": "set_", "DeclaredPropertySetter": "set_", "PropertyGetter": "get_",
             "DeclaredPropertyGetter": "get_"}


# --- the source text --------------------------------------------------------------------------------

def strip(text):
    """(code, strings): comments gone, every string literal replaced by "<index into strings>", newlines kept."""
    out, strings, i, n = [], [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * text.count("\n", i, j) or " ")
            i = j
        elif c == "'" and i + 2 < n:
            j = i + 1
            while j < n and text[j] != "'" and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            out.append("'_'")
            i = j + 1
        elif c == '"' or (c in "@$" and re.match(r'[@$]{1,2}"', text[i:i + 3])):
            j = text.index('"', i)
            verbatim = "@" in text[i:j]
            raw = re.match(r'"{3,}', text[j:])
            if raw:
                end = text.find(raw[0], j + len(raw[0]))
                end = n if end < 0 else end
                value, k = text[j + len(raw[0]):end], end + len(raw[0])
            else:
                k = j + 1
                while k < n:
                    if verbatim and text.startswith('""', k):
                        k += 2
                        continue
                    if not verbatim and text[k] == "\\":
                        k += 2
                        continue
                    if text[k] == '"':
                        break
                    k += 1
                value, k = text[j + 1:k], k + 1
            if "$" in text[i:j]:
                value = re.sub(r"(?<!\{)\{[^{}]*\}(?!\})", "*", value)
            strings.append(value)
            out.append(f'"{len(strings) - 1}"' + "\n" * value.count("\n"))
            i = k
        else:
            out.append(c)
            i += 1
    return "".join(out), strings


def _condition(expr, symbols):
    py = re.sub(r"\b(?!and\b|or\b|not\b)([A-Za-z_]\w*)\b", lambda m: str(m[1] in symbols or m[1] == "true"),
                expr.replace("&&", " and ").replace("||", " or ").replace("!=", " != ").replace("!", " not "))
    try:
        return bool(eval(py, {"__builtins__": {}}))   # noqa: S307 - only True/False/and/or/not after the substitution
    except SyntaxError:
        return True


def preprocess(code, symbols):
    """The code with the lines an #if leaves out blanked (symbols None: every branch is read)."""
    out, stack = [], []   # [active, some branch already taken]
    for line in code.split("\n"):
        m = re.match(r"\s*#\s*(if|elif|else|endif)\b(.*)", line)
        if m:
            word, expr = m[1], m[2].strip()
            if word == "if":
                on = symbols is None or _condition(expr, symbols)
                stack.append([on, on])
            elif word == "elif" and stack:
                on = symbols is None or (not stack[-1][1] and _condition(expr, symbols))
                stack[-1] = [on, stack[-1][1] or on]
            elif word == "else" and stack:
                stack[-1] = [symbols is None or not stack[-1][1], True]
            elif word == "endif" and stack:
                stack.pop()
            out.append("")
            continue
        out.append(line if all(a for a, _ in stack) else "")
    return "\n".join(out)


def matching(code, i):
    """The index of the bracket closing code[i], or the end."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    close, depth = pairs[code[i]], 0
    for j in range(i, len(code)):
        if code[j] == code[i]:
            depth += 1
        elif code[j] == close:
            depth -= 1
            if not depth:
                return j
    return len(code) - 1


def split(text, sep=","):
    """text's top-level parts (brackets and generic angles kept together)."""
    parts, depth, last = [], 0, 0
    for i, c in enumerate(text):
        if c in "([{" or (c == "<" and re.match(r"<[\w.\s,<>\[\]?]*>", text[i:])):
            depth += 1
        elif c in ")]}" or (c == ">" and depth and text[i - 1] != "="):
            depth -= 1
        elif c == sep and depth == 0:
            parts.append(text[last:i])
            last = i + 1
    parts.append(text[last:])
    return [p.strip() for p in parts if p.strip()]


def expression_end(code, i):
    """Where the expression starting at i ends: the first top-level ; or , or a closing bracket (braces are one
    expression: an array's initializer)."""
    depth = 0
    for j in range(i, len(code)):
        c = code[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if not depth:
                return j
            depth -= 1
        elif c in ";," and not depth:
            return j
    return len(code)


Method = collections.namedtuple("Method", "name tparams params start body end cls")


class Source:
    def __init__(self, path, symbols=None):
        self.path = path
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            raw = f.read()
        self.lines = raw.splitlines()
        code, self.strings = strip(raw)
        self.code = preprocess(code, symbols)
        self.usings = set(re.findall(r"^\s*using\s+([\w.]+)\s*;", self.code, re.M))
        self.aliases = dict(re.findall(r"^\s*using\s+(\w+)\s*=\s*(?:global::)?([\w.]+)\s*;", self.code, re.M))
        self.classes = [(m[1], m.start(), matching(self.code, self.code.index("{", m.end())))
                        for m in re.finditer(r"\b(?:class|struct)\s+(\w+)[^{;]*(?=\{)", self.code)]
        self.methods = list(self._methods())

    def _methods(self):
        code = self.code
        for m in re.finditer(r"(?<![\w.])([A-Za-z_]\w*)\s*(<[\w\s,]*>)?\s*\(", code):
            name = m[1]
            before = code[:m.start()].rstrip()
            word = re.search(r"([\w>\]?]+)$", before)
            tuple_type = before.endswith(")")            # static (int A, bool B) Apply(...)
            if name in KEYWORDS or not (word or tuple_type) or (word and word[1] in KEYWORDS - {"base", "this"}):
                continue
            open_ = m.end() - 1
            close = matching(code, open_)
            tail = re.compile(r"\s*(?:where\s[^{=;]+)?(\{|=>)").match(code, close + 1)
            if not tail:
                continue
            body = tail.start(1)
            end = matching(code, body) if tail[1] == "{" else expression_end(code, body + 2)
            params = []
            for p in split(code[open_ + 1:close]):
                p, _, default = p.partition("=")
                words = re.sub(r"^\s*(?:\[[^\]]*\]\s*)?(?:(?:ref|out|in|this|params)\s+)*", "", p).rsplit(None, 1)
                if len(words) == 2:
                    params.append((words[0], words[1].strip(), default.strip() or None))
            tparams = [t.strip() for t in m[2][1:-1].split(",")] if m[2] else []
            yield Method(name, tparams, params, m.start(), body, end, self.class_at(m.start()))

    def class_at(self, pos):
        inside = [c for c in self.classes if c[1] <= pos <= c[2]]
        return max(inside, key=lambda c: c[1])[0] if inside else None

    def method_at(self, pos):
        inside = [m for m in self.methods if m.body <= pos <= m.end]
        return max(inside, key=lambda m: m.body) if inside else None

    def line(self, pos):
        return self.code.count("\n", 0, pos) + 1

    def accepted(self, line):
        for k in range(max(0, line - 4), min(line, len(self.lines))):
            if MARK in self.lines[k]:
                return self.lines[k].split(MARK, 1)[1].strip()
        return None

    def literal(self, expr):
        m = re.fullmatch(r'"(\d+)"', expr.strip())
        return self.strings[int(m[1])] if m else None

    def foreaches(self, pos):
        """[(variables, collection, position of the collection, body start, body end)] of the loops around pos."""
        out = []
        for m in re.finditer(r"\bforeach\s*\(", self.code[:pos]):
            close = matching(self.code, m.end() - 1)
            head = re.match(r"\s*(?:var|[\w.<>\[\]]+)?\s*(\([^)]*\)|\w+)\s+in\s+(.*)$", self.code[m.end():close], re.S)
            if not head:
                continue
            body = close + 1 + len(self.code[close + 1:]) - len(self.code[close + 1:].lstrip())
            if self.code[body:body + 1] == "{":
                end = matching(self.code, body)
            else:                                        # one statement, which may itself be a block or a loop
                end, j = body, body
                while j < len(self.code):
                    if self.code[j] in "([":
                        j = matching(self.code, j)
                    elif self.code[j] == "{":
                        end = matching(self.code, j)
                        break
                    elif self.code[j] == ";":
                        end = j
                        break
                    j += 1
            if body <= pos <= end:
                names = [v.split()[-1] for v in head[1].strip("()").split(",") if v.strip()]
                out.append((names, head[2].strip(), m.end(), body, end))
        return out


# --- what an expression can be --------------------------------------------------------------------------

class Methods:
    """A set of methods: types x names, a name possibly a prefix, argc the parameter count if the code picks one,
    every: a loop takes every overload of the name (a single lookup takes one, or none if it can't choose)."""

    def __init__(self, types, names, argc=None, prefix=False, every=False):
        self.rows = [(t, n, argc, prefix, every) for t in types for n in names]


class Scan:
    def __init__(self, files, symbols=None):
        self.sources = [Source(f, symbols) for f in files]
        self.number = next((int(s[2]) for s in symbols or () if re.fullmatch(r"FF\d_BUILD", s)), None)

    # -- the contexts a patch site runs in: every call of its method, every element of a literal loop around it
    def contexts(self, src, pos, needed, depth=0):
        """[env] where env binds names to ("expr", src, pos, env, text). needed: the names the target mentions.
        None: the target comes from a helper's parameters and nothing here calls the helper."""
        method = src.method_at(pos)
        low = method.body if method else 0
        while True:                              # the names those names are built from: variables and loops
            more = set()
            for name in needed:
                for m in re.finditer(r"(?<![\w.])" + re.escape(name) + r"\s*=(?![=>])\s*", src.code[low:pos]):
                    start = low + m.end()
                    more |= set(re.findall(r"[A-Za-z_]\w*", src.code[start:expression_end(src.code, start)]))
            for names, coll, *_ in src.foreaches(pos):
                if set(names) & needed:
                    more |= set(re.findall(r"[A-Za-z_]\w*", coll))
            if more <= needed:
                break
            needed = needed | more
        envs = [{}]
        for names, coll, at, _body, _end in src.foreaches(pos):
            items = self.literal_list(coll)
            if items is None or not (set(names) & needed):
                continue
            bound = []
            for item in items:
                parts = split(item[1:-1]) if len(names) > 1 and item.startswith("(") else [item]
                if len(parts) == len(names):
                    bound.append({n: ("expr", src, at, p) for n, p in zip(names, parts)})
                    needed = needed | set(re.findall(r"[A-Za-z_]\w*", item))
            envs = [dict(e, **b) for e in envs for b in bound] or envs
        if not method or depth > 5:
            return [(e, {}) for e in envs]
        params = {p[1] for p in method.params} | set(method.tparams)
        if not params & needed:
            return [(e, {}) for e in envs]
        out, callers = [], 0
        for caller, at, targs, args in self.calls(method):
            callers += 1
            binding, types = {}, {}
            positional = [a for a in args if not re.match(r"\w+\s*:(?!:)", a)]
            named = dict(re.split(r"\s*:(?!:)\s*", a, 1) for a in args if re.match(r"\w+\s*:(?!:)", a))
            for i, (_type, name, default) in enumerate(method.params):
                text = named.get(name) or (positional[i] if i < len(positional) else default)
                if text is not None:
                    binding[name] = ("expr", caller, at, text)
            for name, text in zip(method.tparams, targs):
                types[name] = ("expr", caller, at, f"typeof({text})")
            used = set()
            for bound in list(binding.items()) + list(types.items()):
                if bound[0] in needed:
                    used |= set(re.findall(r"[A-Za-z_]\w*", bound[1][3]))
            for env, outer in self.contexts(caller, at, used, depth + 1) or []:
                for e in envs:
                    merged = dict(e)
                    merged.update({k: v + (env, outer) for k, v in binding.items()})
                    out.append((merged, {k: v + (env, outer) for k, v in types.items()}))
        if not callers:
            return None                                    # nothing in these sources calls the helper
        return out

    def calls(self, method):
        """(source, position, generic arguments, arguments) of every call of a method (by its class's name outside it)."""
        for src in self.sources:
            for m in re.finditer(r"(?<![\w])((?:\w+\s*\.\s*)*)" + re.escape(method.name) + r"\s*(<[\w\s,.]*>)?\s*\(", src.code):
                before = src.code[:m.start()].rstrip()
                if any(x.start == m.end(1) for x in src.methods if x.name == method.name):
                    continue                                                 # the declaration itself
                qualifier = [q for q in re.split(r"\s*\.\s*", m[1]) if q]
                if qualifier:
                    if qualifier[-1] != method.cls:
                        continue
                elif src.class_at(m.start()) != method.cls or before.endswith("."):
                    continue
                close = matching(src.code, m.end() - 1)
                targs = [t.strip() for t in m[2][1:-1].split(",")] if m[2] else []
                yield src, m.start(), targs, split(src.code[m.end():close])

    @staticmethod
    def literal_list(expr):
        """A literal array's elements, or None."""
        m = re.match(r"new\s*(?:[\w.<>?]+|\([^)]*\))?\s*\[\s*\]\s*\{(.*)\}$", expr.strip(), re.S)
        return split(m[1]) if m else None

    # -- evaluation ----------------------------------------------------------------------------------------
    def values(self, expr, src, pos, ctx, depth=0):
        """The expressions an identifier can stand for: [(src, pos, ctx, text)]; None if it isn't one."""
        env, tenv = ctx
        if expr in env:
            bound = env[expr]
            return [(bound[1], bound[2], (bound[4], bound[5]) if len(bound) > 4 else ctx, bound[3])]
        method = src.method_at(pos)
        low = method.start if method else 0
        found = []
        for names, coll, at, body, _end in src.foreaches(pos):
            if expr in names:
                items = self.literal_list(coll)
                if items is None:
                    return [(src, at, ctx, f"<each {body}> {coll}")]
                i = names.index(expr)
                return [(src, at, ctx, split(x[1:-1])[i] if len(names) > 1 else x) for x in items]
        pattern = r"(?<![\w.])" + re.escape(expr) + r"\s*(?:\?\?)?=(?![=>])\s*"
        for m in re.finditer(pattern, src.code[low:pos]):
            start = low + m.end()
            found.append((src, start, ctx, src.code[start:expression_end(src.code, start)]))
        if found:
            return found
        if method and any(p[1] == expr for p in method.params):
            return None                                        # a parameter with no call to read
        for m in re.finditer(pattern, src.code):               # a field, set in this method or another
            if not (method and method.body <= m.start() <= method.end):
                found.append((src, m.end(), ({}, {}), src.code[m.end():expression_end(src.code, m.end())]))
        return found or None

    def types(self, expr, src, pos, ctx, depth=0):
        """The type names an expression can be; empty set: unknown."""
        expr = re.sub(r"^\((?:Type)\)\s*", "", expr.strip()).rstrip("!")
        if depth > 8 or expr in ("null", ""):
            return set()
        parts = self.alternatives(expr)
        if parts:
            return set().union(*(self.types(p, src, pos, ctx, depth + 1) for p in parts))
        m = re.fullmatch(r"typeof\(\s*(?:global::)?([\w.]+)(?:<[^()]*>)?\s*\)", expr)
        if m:
            name, method = m[1], src.method_at(pos)
            if name in ctx[1]:
                bound = ctx[1][name]
                return self.types(bound[3], bound[1], bound[2], (bound[4], bound[5]) if len(bound) > 4 else ctx, depth + 1)
            if method and name in method.tparams:
                return set()
            return {name}
        literal = src.literal(expr)
        if literal is not None:
            return {literal}
        m = re.fullmatch(r"(?:\w+\.)*TypeByName\(\s*(.*?)\s*\)", expr)
        if m:
            return self.names(m[1], src, pos, ctx, depth + 1)
        if re.fullmatch(r"[A-Za-z_]\w*", expr):
            out = set()
            for s, p, c, text in self.values(expr, src, pos, ctx) or []:
                out |= self.types(text, s, p, c, depth + 1)
            return out
        return set()

    def names(self, expr, src, pos, ctx, depth=0):
        expr = expr.strip().rstrip("!")
        if depth > 8 or expr in ("null", ""):
            return set()
        literal = src.literal(expr)
        if literal is not None:
            return {literal}
        m = re.fullmatch(r"nameof\(\s*(?:global::)?[\w.<>]*?(\w+)\s*\)", expr)
        if m:
            return {m[1]}
        parts = self.alternatives(expr)
        if parts:
            return set().union(*(self.names(p, src, pos, ctx, depth + 1) for p in parts))
        if re.fullmatch(r"[A-Za-z_]\w*", expr):
            out = set()
            for s, p, c, text in self.values(expr, src, pos, ctx) or []:
                out |= self.names(text, s, p, c, depth + 1)
            return out
        return set()

    @staticmethod
    def alternatives(expr):
        """a ?? b / c ? a : b -> the parts that can be the value."""
        coalesce = re.split(r"\?\?(?!=)", expr)
        if len(coalesce) > 1 and all(c.count("(") == c.count(")") for c in coalesce):
            return [c for c in coalesce if not c.strip().startswith("throw")]
        depth, question = 0, None
        for i, c in enumerate(expr):
            if c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif c == "?" and not depth and expr[i + 1:i + 2] not in ("?", ".") and expr[i - 1:i] != "?" and question is None:
                question = i
            elif c == ":" and not depth and question is not None and expr[i + 1:i + 2] != ":" and expr[i - 1:i] != ":":
                return [expr[question + 1:i], expr[i + 1:]]
        return []

    def methods(self, expr, src, pos, ctx, depth=0):
        """[(type, name, argc, prefix)] a MethodInfo expression can be; [] : unknown."""
        expr = re.sub(r"^\((?:MethodBase|MethodInfo)\)\s*", "", expr.strip()).rstrip("!")
        if depth > 8 or expr in ("null", ""):
            return []
        parts = self.alternatives(expr)
        if parts:
            return [r for p in parts for r in self.methods(p, src, pos, ctx, depth + 1)]
        each = re.match(r"<each (\d+)> (.*)$", expr, re.S)
        if each:
            return self.collection(each[2], src, pos, ctx, int(each[1]), depth)
        m = re.fullmatch(r"(?:\w+\.)?AccessTools\.(\w+)\((.*)\)(?:\s*\??\.\s*(GetGetMethod|GetSetMethod)\(.*\))?", expr, re.S)
        if m:
            kind, args = m[1], split(m[2])
            if kind in ("Method", "DeclaredMethod") or kind in ACCESSORS or kind in ("Property", "DeclaredProperty"):
                if len(args) < 2:
                    return []
                types, names = self.types(args[0], src, pos, ctx), self.names(args[1], src, pos, ctx)
                prefix = ACCESSORS.get(kind, "")
                if kind.endswith("Property"):
                    prefix = "set_" if m[3] == "GetSetMethod" else "get_"
                argc = self.count(args[2], src, pos, ctx) if len(args) > 2 and kind.endswith("Method") else None
                return Methods(types, [prefix + n for n in names], argc).rows
            return []
        if expr.startswith("typeof(") or re.match(r"[A-Za-z_]\w*\s*\??\.\s*GetMethod\(", expr):
            m = re.fullmatch(r"(typeof\([^()]*\)|[A-Za-z_]\w*)\s*\??\.\s*GetMethod\((.*)\)", expr, re.S)
            if m:
                args = split(m[2])
                return Methods(self.types(m[1], src, pos, ctx), self.names(args[0], src, pos, ctx)).rows if args else []
        if re.search(r"GetMethods\(|GetDeclaredMethods\(", expr):
            return self.collection(expr, src, pos, ctx, None, depth)
        m = re.fullmatch(r"([A-Za-z_]\w*)\((.*)\)", expr, re.S)
        if m and m[1] not in KEYWORDS:
            return self.returned(m[1], split(m[2]), src, pos, ctx, depth)
        if re.fullmatch(r"[A-Za-z_]\w*", expr):
            out = []
            for s, p, c, text in self.values(expr, src, pos, ctx) or []:
                out += self.methods(text, s, p, c, depth + 1)
            return out
        return []

    def count(self, expr, src, pos, ctx, depth=0):
        """The parameter count an args: expression picks, or None."""
        expr = expr.strip()
        if re.fullmatch(r"(?:System\.)?Type\.EmptyTypes", expr):
            return 0
        items = split(expr[1:-1]) if expr.startswith("{") else self.literal_list(expr)
        if items is not None:
            return len(items)
        if depth < 4 and re.fullmatch(r"[A-Za-z_]\w*", expr):
            counts = {self.count(t, s, p, c, depth + 1) for s, p, c, t in self.values(expr, src, pos, ctx) or []}
            return counts.pop() if len(counts) == 1 else None
        return None

    def collection(self, expr, src, pos, ctx, body, depth):
        """A loop over (or a pick from) T.GetMethods(): the names the filters and the loop's own tests pick."""
        m = re.search(r"(?:(typeof\([^()]*\)|[\w.]+)\s*\??\.\s*GetMethods\(|(?:\w+\.)?AccessTools\.GetDeclaredMethods\(\s*([^()]*(?:\([^()]*\))?)\s*\))",
                      expr)
        if not m:
            return []
        types = self.types(m[1] or m[2], src, pos, ctx)
        text = expr
        if body is not None:
            end = matching(src.code, body) if src.code[body:body + 1] == "{" else expression_end(src.code, body)
            text += "\n" + src.code[body:end]
        for f in list(re.finditer(r"GetParameters\(\)\s*\??\.\s*(?:Any|All|Where|FirstOrDefault|Last)\s*\(", text))[::-1]:
            text = text[:f.start()] + text[matching(text, f.end() - 1) + 1:]
        exact, prefixes, argc = set(), set(), None
        for f in re.finditer(r"\.Name\s*(?:==|!=)\s*(nameof\([^()]*\)|\"\d+\"|\w+)", text):
            exact |= self.names(f[1], src, pos if body is None else body, ctx)
        for f in re.finditer(r"\.Name\s+is\s+((?:(?:nameof\([^()]*\)|\"\d+\")(?:\s+or\s+)?)+)", text):
            for part in re.split(r"\s+or\s+", f[1].strip()):
                exact |= self.names(part, src, pos, ctx)
        for f in re.finditer(r"\.Name\s+switch\s*\{(.*?)\}", text, re.S):
            for arm in re.findall(r'("\d+"|nameof\([^()]*\))\s*=>', f[1]):
                exact |= self.names(arm, src, pos, ctx)
        for f in re.finditer(r"\.Name\.StartsWith\(\s*(\"\d+\"|nameof\([^()]*\)|\w+)", text):
            prefixes |= self.names(f[1], src, pos, ctx)
        for f in re.finditer(r"GetParameters\(\)\.Length\s*==\s*(\d+)", text):
            argc = int(f[1])
        return Methods(types, sorted(exact), argc, every=True).rows + \
            Methods(types, sorted(prefixes), argc, prefix=True, every=True).rows

    def returned(self, name, args, src, pos, ctx, depth):
        """What a method of this class returns, with the call's arguments for its parameters."""
        cls, out = src.class_at(pos), []
        for method in [x for x in src.methods if x.name == name and x.cls == cls]:
            env = {p[1]: ("expr", src, pos, a, ctx[0], ctx[1]) for p, a in zip(method.params, args)}
            found = [(r.start(1), r[1]) for r in re.finditer(r"\breturn\s+([^;]+);", src.code[method.body:method.end + 1])]
            if not found:
                out += self.methods(src.code[method.body + 2:method.end].strip(), src, method.body + 2, (env, {}), depth + 1)
            for at, text in found:
                out += self.methods(text, src, method.body + at, (env, {}), depth + 1)
        return out

    # -- the patch calls ------------------------------------------------------------------------------------
    def calls_of_patch(self, src):
        """(position, how, [type expr, name expr] or None, method expr or None, named arguments, the positional args:
        argument) of every patch call in a source."""
        code = src.code
        for m in re.finditer(r"((?:\b[A-Za-z_]\w*\s*\??\.\s*)|(?:(?<=\))\s*\.\s*))(Patch|Add|ReplaceVirtual)\s*\(", code):
            receiver, what = m[1].strip(" .?"), m[2]
            if any(x.start <= m.start() and x.body > m.end() for x in src.methods):
                continue
            close = matching(code, m.end() - 1)
            args = split(code[m.end():close])
            named = {a.split(":", 1)[0].strip(): a.split(":", 1)[1].strip() for a in args
                     if re.match(r"\w+\s*:(?!:)", a)}
            plain = [a for a in args if not re.match(r"\w+\s*:(?!:)", a)]
            if what == "Add":
                if not set(named) & {"prefix", "postfix", "finalizer", "transpiler"}:
                    continue
                how = "guarded"
                if len(plain) >= 2 and self.looks_like_type(plain[0], src, m.start(), or_name=True):
                    yield m.start(), how, plain[:2], None, named, plain[4] if len(plain) > 4 else None
                elif plain:
                    yield m.start(), how, None, plain[0], named, None
            elif what == "ReplaceVirtual":
                yield m.start(), "vtable", plain[1:3] if len(plain) >= 3 else None, None, named, None
            elif receiver == "Hooks":
                if len(plain) < 2:
                    continue
                if len(plain) >= 4 and self.looks_like_type(plain[1], src, m.start()):
                    yield m.start(), "guarded", plain[1:3], None, named, plain[6] if len(plain) > 6 else None
                else:
                    yield m.start(), "guarded", None, plain[1], named, None
            else:
                # a class's own Patch(harmony) is a call, not a patch: a patch names what it runs
                if len(args) < 2 or not re.search(r"\b(prefix|postfix|finalizer|transpiler)\s*:|HarmonyMethod\b", " ".join(args[1:])):
                    continue
                yield m.start(), "raw", None, plain[0], named, None

    def looks_like_type(self, expr, src, pos, or_name=False):
        if or_name and src.literal(expr) is not None:
            return True                                   # HookGroup.Add("Full.Type.Name", ...)
        if expr.startswith("typeof("):
            return True
        if re.fullmatch(r"[A-Za-z_]\w*", expr):
            method = src.method_at(pos)
            if method and any(p[1] == expr and re.search(r"\bType\b", p[0]) for p in method.params):
                return True
            found = self.values(expr, src, pos, ({}, {})) or []
            return any(re.match(r"typeof\(|(?:\w+\.)*TypeByName\(", t.strip()) for _, _, _, t in found) or \
                bool(re.search(r"\bType\s+" + re.escape(expr) + r"\b", src.code[:pos]))
        return False

    def other_game(self, src, pos):
        """Whether the method left before pos for another game than this build's."""
        method = src.method_at(pos)
        if not self.number or not method:
            return False
        guards = re.finditer(r"if\s*\([^;{}]*?(?:!\s*Game\.(?:Is|Require)\(\s*PrGame\.FF(\d)\s*\)|"
                             r"Game\.Current\s*!=\s*PrGame\.FF(\d))[^;{}]*?\)\s*return\b", src.code[method.body:pos])
        return any(int(g[1] or g[2]) != self.number for g in guards)

    def reached(self, roots):
        """{(path, start) of every method the sources under roots get to, by name: the one that named it first}. A
        class that is made (new X, AddComponent<X>) has all its methods, naming a method counts as calling it, and a
        call on a variable follows the type the file declares it with."""
        classes, methods = collections.defaultdict(list), collections.defaultdict(list)
        for src in self.sources:
            for name, start, end in src.classes:
                classes[name].append((src, start, end))
            for m in src.methods:
                methods[(m.cls, m.name)].append((src, m))
        roots = {os.path.normcase(os.path.abspath(r)) for r in roots}
        todo = [(src, m.cls, m.body, m.end, (src.path, m.start)) for src in self.sources
                if os.path.normcase(os.path.abspath(src.path)) in roots for m in src.methods]
        todo += [(src, name, start, end, None) for src in self.sources
                 if os.path.normcase(os.path.abspath(src.path)) in roots for name, start, end in src.classes]
        out, opened, made = {t[4]: None for t in todo if t[4]}, set(), set()
        by = None                                       # the method being read

        def take(src, m):
            if (src.path, m.start) not in out:
                out[(src.path, m.start)] = by
                todo.append((src, m.cls, m.body, m.end, (src.path, m.start)))

        def open_class(name):
            """A class's own lines outside its methods: field initializers, the static constructor."""
            if name in classes and name not in opened:
                opened.add(name)
                for src, start, end in classes[name]:
                    text = list(src.code[start:end])
                    for m in src.methods:
                        if start < m.start < end and m.name != name:
                            text[m.start - start:m.end + 1 - start] = " " * (m.end + 1 - m.start)
                    todo.append((src, name, ("".join(text), 0), None, None))
                    for m in src.methods:
                        if m.cls == name and m.name == name:
                            take(src, m)

        while todo:
            src, cls, start, end, by = todo.pop()
            body = start[0] if end is None else src.code[start:end + 1]
            for m in re.finditer(r"(?<![\w.])(?:new\s+((?:\w+\.)*\w+)\s*[({]|\w+\s*<\s*((?:\w+\.)*\w+)\s*>\s*\()", body):
                name = (m[1] or m[2]).split(".")[-1]
                if name in classes and name not in made:
                    made.add(name)
                    open_class(name)
                    for key, rows in methods.items():
                        if key[0] == name:
                            for s2, m2 in rows:
                                take(s2, m2)
            for m in re.finditer(r"(?<![\w])((?:[A-Za-z_]\w*\s*\??\.\s*)*)([A-Za-z_]\w*)", body):
                chain = [c for c in re.split(r"\s*\??\.\s*", m[1]) if c]
                for part in chain + [m[2]]:
                    open_class(part)
                qualifier = chain[-1] if chain else cls
                if qualifier == "this":
                    qualifier = cls
                elif qualifier not in classes:            # a variable: the type the file gives it
                    declared = re.search(r"\b([A-Z]\w*)(?:<[^<>;(){}]*>)?\??\s+" + re.escape(qualifier) + r"\s*[=;,)]", src.code)
                    qualifier = declared[1] if declared else qualifier
                for s2, m2 in methods.get((qualifier, m[2]), []):
                    take(s2, m2)
        return out

    def sites(self, roots=None):
        """(sites, unread, uncalled): every method patched; the patch calls whose target couldn't be worked out; and
        those this build doesn't install (another game's, in a helper nothing calls, or, with roots, in a method the
        sources under them never get to)."""
        reached = self.reached(roots) if roots else None
        sites, unread, uncalled = [], [], []
        for src in self.sources:
            if os.path.basename(src.path) in PLUMBING:
                continue
            if "Patch" not in src.code and "HookGroup" not in src.code:
                continue
            for m in re.finditer(r"\[\s*HarmonyPatch\b", src.code):
                line = src.line(m.start())
                unread.append(Unread(src.path, line, "[HarmonyPatch] attribute", src.accepted(line)))
            for pos, how, pair, method_expr, named, positional in self.calls_of_patch(src):
                line = src.line(pos)
                needed = set(re.findall(r"[A-Za-z_]\w*", " ".join(pair or [method_expr or ""])))
                method = src.method_at(pos)
                if self.other_game(src, pos) or (reached is not None and method and (src.path, method.start) not in reached):
                    uncalled.append(Unread(src.path, line, method.name, src.accepted(line)))
                    continue
                rows, contexts = [], self.contexts(src, pos, needed)
                if contexts is None:
                    uncalled.append(Unread(src.path, line, method.name, src.accepted(line)))
                    continue
                for ctx in contexts:
                    if pair:
                        given = named.get("args") or positional
                        argc = self.count(given, src, pos, ctx) if given and given != "null" else None
                        rows += Methods(self.types(pair[0], src, pos, ctx), self.names(pair[1], src, pos, ctx), argc).rows
                    elif method_expr:
                        rows += self.methods(method_expr, src, pos, ctx)
                if not rows:
                    end = expression_end(src.code, pos)
                    text = re.sub(r'"(\d+)"', lambda s: f'"{src.strings[int(s[1])]}"', src.code[pos:min(end, pos + 120)])
                    unread.append(Unread(src.path, line, " ".join(text.split()), src.accepted(line)))
                for t, n, argc, prefix, every in dict.fromkeys(rows):
                    sites.append(Site(src.path, line, how, t.replace("+", "."), n, src.usings, src.aliases,
                                      src.accepted(line), argc, prefix, every))
        return sites, unread, uncalled


def scan(files, symbols=None, roots=None):
    return Scan(files, symbols).sites(roots)


# --- which files a plugin compiles ------------------------------------------------------------------------

def cs_files(folder):
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in ("bin", "obj")]
        out += [os.path.join(root, f) for f in files if f.endswith(".cs")]
    return sorted(out)


def find_project(path):
    """The plugin project a path means: a .csproj, its folder, or a mod repository with one plugin."""
    if path.endswith(".csproj"):
        return os.path.abspath(path)
    for pattern in ("*.csproj", "pr/plugin/*/*.csproj", "plugin/*/*.csproj", "*/*.csproj"):
        found = [p for p in glob.glob(os.path.join(path, pattern))
                 if "PrKit.props" in _text(p) and ".Tests" not in p
                 and os.sep + "kit" + os.sep not in os.path.abspath(p)]
        if len(found) == 1:
            return os.path.abspath(found[0])
        if found:
            raise ValueError(f"{path} has several plugins; name one: " + ", ".join(found))
    raise ValueError(f"no plugin project (a .csproj importing PrKit.props) at {path}")


def _text(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def _holds(condition, values):
    """PrKit.props' conditions: '$(X)' == 'v' [or '$(Y)' == 'w' ...]."""
    if not condition:
        return True
    return any(values.get(k, "") == v for k, v in re.findall(r"'\$\((\w+)\)'\s*==\s*'([^']*)'", condition))


def project(path, kit_plugin=None):
    """(game, files, symbols) of a plugin: its own sources and the kit's that PrKit.props includes for it.

    kit_plugin: the folder holding PrKit/, as the .csproj finds it (beside the plugin, else the mod's kit/
    submodule), else the kit this tool is in."""
    csproj = find_project(path)
    folder = os.path.dirname(csproj)
    text = _text(csproj)
    values = dict(re.findall(r"<(PrGame|PrKit\w+)>\s*([^<]*?)\s*</\1>", text))
    game = values.setdefault("PrGame", "ff6")
    beside = os.path.dirname(folder)
    candidates = [kit_plugin] if kit_plugin else [beside, os.path.join(beside, "..", "..", "kit", "pr", "plugin"),
                                                  os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugin")]
    kit = next((os.path.normpath(os.path.join(c, "PrKit")) for c in candidates
                if os.path.exists(os.path.join(c, "PrKit", "PrKit.props"))), None)
    if not kit:
        raise ValueError(f"no PrKit/PrKit.props for {csproj} (--kit <folder holding PrKit>)")
    props = _text(os.path.join(kit, "PrKit.props"))
    symbols = set()
    for condition, defined in re.findall(r"<DefineConstants(?:\s+Condition=\"([^\"]*)\")?>([^<]*)</DefineConstants>", props + text):
        if _holds(condition, values):
            symbols |= {s for s in defined.split(";") if s and not s.startswith("$")}
    files = cs_files(folder)
    for include, condition in re.findall(r"<Compile Include=\"\$\(PrKitDir\)([^\"]+)\"(?:\s+Condition=\"([^\"]*)\")?", props):
        if _holds(condition, values):
            files += sorted(glob.glob(os.path.join(kit, include.replace("\\", os.sep))))
    return game, files, symbols
