"""combat.json's "switch_rows" (PrKit/SwitchRows.cs): rows of the PR's tables and texts that differ by an event switch of the
SNES mod's story. entry() writes every side of one from the port's rows as they are, so each holds whole rows."""


def line(table, row):
    values = [str(row[c]) for c in table.columns]
    if any("," in v or '"' in v for v in values):
        raise ValueError(f"{table.name} {values[0]}: a value with a comma can't be written while the game runs")
    return ",".join(values)


def entry(mm, about, *choices, text_file="system_en"):
    """choices: (switch, {table: {row id: {column: value}}}[, {text key: text}]); the first whose switch is set counts, and
    a row or text one choice changes is written back by the others."""
    choices = [(*c, {})[:3] for c in choices]
    rows = {}
    for _, tables, _ in choices:
        for name, changes in tables.items():
            for i in changes:
                rows.setdefault(name, {}).setdefault(i, None)
    keys = [k for _, _, texts in choices for k in texts]
    texts_now, vanilla = mm.text(text_file), mm.data.messages("system")

    def side(tables, texts):
        out = {}
        for name, ids in rows.items():
            t = mm.table(name)
            out[name] = []
            for i in sorted(ids):
                changed = tables.get(name, {}).get(i, {})
                unknown = [c for c in changed if c not in t.columns]
                if unknown:
                    raise KeyError(f"{name} has no column {unknown[0]!r}")
                out[name].append(line(t, {**t.rows[i], **{c: str(v) for c, v in changed.items()}}))
        told = {k: texts.get(k, texts_now.get(k, vanilla.get(k, ""))) for k in keys}
        return {"rows": out, **({"texts": told} if told else {})}

    return {"about": about, "choices": [{"when": w, **side(tables, texts)} for w, tables, texts in choices], "else": side({}, {})}
