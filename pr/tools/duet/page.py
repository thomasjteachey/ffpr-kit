"""The comparison as a page to look at: a stop a row, the SNES game's screen beside the port's, what differs under them."""
import html
import os

HEAD = """<!doctype html><meta charset="utf-8"><title>{title}</title><style>
body{{font:15px/1.45 system-ui,sans-serif;margin:24px auto;max-width:1240px;padding:0 16px;background:#16181d;color:#e6e6e6}}
h2{{margin:36px 0 8px;font-size:18px}} section{{border-top:1px solid #333;padding:12px 0}}
.two{{display:flex;gap:12px;align-items:flex-start}} .two img{{height:336px;max-width:60%;image-rendering:pixelated;background:#000}}
.bad{{color:#ff9d8a}} .fine{{color:#9aa}} .same{{color:#8fd19e}} code{{color:#bcd}} label{{cursor:pointer}}
#only:checked~section.ok{{display:none}}</style>
<h1>{title}</h1><p>{summary}</p><input type="checkbox" id="only"> <label for="only">only the stops that differ</label>
"""


def write(path, title, summary, rows, snes_shot, port_shot):
    """rows: compare.run's. snes_shot, port_shot: stop -> a file (or None), linked relative to the page."""
    here = os.path.dirname(os.path.abspath(path))

    def picture(file, what):
        if not file or not os.path.exists(file):
            return f"<span class=fine>no {what} picture</span>"
        return f'<img loading="lazy" alt="{what}" src="{html.escape(os.path.relpath(file, here).replace(os.sep, "/"))}">'

    out, leg = [HEAD.format(title=html.escape(title), summary=html.escape(summary))], None
    for stop, _, _, found in rows:
        count = sum(d.grave and not d.why for d in found)
        if stop.leg != leg:
            leg = stop.leg
            out.append(f"<h2>{html.escape(leg)}</h2>")
        out.append(f'<section class="{"" if count else "ok"}" id="{stop.id}"><b>{stop.id}</b> <code>{html.escape(stop.line)}</code> '
                   + (f"<b class=bad>{count} difference{'s' * (count != 1)}</b>" if count else "<b class=same>same</b>")
                   + f'<div class="two">{picture(snes_shot(stop), "SNES")}{picture(port_shot(stop), "port")}</div>'
                   + "".join(f'<div class="{"bad" if d.grave and not d.why else "fine"}">{html.escape(str(d))}</div>' for d in found) + "</section>")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
