"""Read and write FF6 Pixel Remaster data extracted by tools/extract.py."""
import csv
import io
import os

def _root():
    """The project's pr/ folder: the one holding this tools/ folder, except when the modding kit is
    a mod repository's git submodule (<mod repo>/kit/pr/tools): then the mod repository's pr/, where
    its extracted data, builds and output live. FF6PR_ROOT overrides both."""
    if os.environ.get("FF6PR_ROOT"):
        return os.path.normpath(os.environ["FF6PR_ROOT"])
    pr = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    kit = os.path.dirname(pr)
    host = os.path.join(os.path.dirname(kit), "pr")
    if os.path.basename(kit) == "kit" and os.path.isdir(host):
        return host
    return pr


ROOT = _root()
VANILLA = os.path.join(ROOT, "vanilla")
MASTER = os.path.join(VANILLA, "master", "Assets", "GameAssets", "Serial", "Data", "Master")
MESSAGE = os.path.join(VANILLA, "message", "Assets", "GameAssets", "Serial", "Data", "Message")
# the US v1.0 ROM every mod is diffed against: FF6_VANILLA_ROM, else rom/ next to tools/ (the
# a seed mod's generator bundle), else the project's rom/vanilla/
ROM_NAME = "Final Fantasy III (USA).sfc"
VANILLA_ROM = os.environ.get("FF6_VANILLA_ROM") or next(
    (p for p in (os.path.join(ROOT, "rom", ROM_NAME), os.path.join(ROOT, "..", "rom", "vanilla", ROM_NAME))
     if os.path.exists(p)), os.path.join(ROOT, "..", "rom", "vanilla", ROM_NAME))


KIT_FIRST = False      # a tool that compares any mod with its ROM (duet_run.py) sets it: the tables beside the tools, not a host's older copies


def data_file(name):
    """A data table tools read from pr/data: the host's own copy where it keeps one, else the one the kit ships
    beside these tools (a mod repository that pins the kit as its submodule holds only its own data)."""
    own = os.path.join(ROOT, "data", name)
    kit = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", name))
    return kit if os.path.exists(kit) and (KIT_FIRST or not os.path.exists(own)) else own


_images = {}


def image_key(image):
    """A ROM image (its bytes, or a reader of them) as a cache's key. The image is kept: once it is freed Python may give
    its id() to the next one, which would then get the old one's answers."""
    _images[id(image)] = image
    return id(image)


FILE_TAG = None   # a port's profile.file_tag (tools/port.py sets it for the port it runs)


def file_tag():
    """The tag in the names of the files a port and a seed mod's baseline write for the mod's own slots and
    key lists: sc_ai_<tag>_NNN (the live AI slots), <tag>_ai.json, <tag>_chests.json, sc_<tag>_box_*,
    <tag>_npcs.json. A mod says it once: its profile's file_tag (profiles.Profile, FILE_TAG here while its port
    runs), or PRKIT_FILE_TAG in the module every one of its tools imports first (read on each use; a tool that
    writes those files outside a port has no profile). So a new kit keeps the file names the mod's released
    folders and its players' seeds already use. Before 2026-12-23 only the variable did: a release port run
    without it renamed ~330 of BNW's files, and an overwrite-only install left the old ones beside them."""
    return FILE_TAG or os.environ.get("PRKIT_FILE_TAG") or "bnw"


# Rows a port made for the game's tables this run ({table: {id: row}}; tools/item_identity.py's new
# weapon rows, copies of a template row): every table read from the game's data includes them, so a
# porter looking a row up in a fresh copy finds it as it was made. Empty unless a profile asks.
ADDED_ROWS = {}


class Table:
    """A PR master CSV: keeps column order and rows (as dicts of strings) keyed by id."""

    def __init__(self, name, text=None):
        self.name = name
        added = {}
        if text is None:
            with open(os.path.join(MASTER, name + ".csv"), encoding="utf-8", newline="") as f:
                text = f.read()
            added = ADDED_ROWS.get(name, {})
        reader = csv.reader(io.StringIO(text))
        self.columns = next(reader)
        self.rows = {}
        for r in reader:
            if r:
                self.rows[int(r[0])] = dict(zip(self.columns, r))
        for i, r in added.items():
            self.rows.setdefault(i, dict(r))

    def __getitem__(self, i):
        return self.rows[i]

    def __iter__(self):
        return iter(self.rows.values())

    def int(self, i, col):
        return int(self.rows[i][col])

    def to_csv(self, ids):
        """Header plus the given rows: Magicite's partial-CSV format."""
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(self.columns)
        for i in sorted(ids):
            w.writerow([self.rows[i][c] for c in self.columns])
        return out.getvalue()


def atlas_of(ts):
    """The atlas a tilemap's "tilesets" entry draws from: its image's name, which is the texture's. Its "name" is what
    the map's author called it: the same for different images ("tileset", "Map_40000"), or another map's ("map157" for
    map158.png), in 31 of the game's groups."""
    return os.path.splitext(os.path.basename(ts.get("image") or ts["name"]))[0]


def messages(name="system", lang="en"):
    out = {}
    with open(os.path.join(MESSAGE, f"{name}_{lang}.txt"), encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if "\t" in line:
                k, v = line.split("\t", 1)
                out[k] = v
    return out


def strip_tags(text):
    import re
    return re.sub(r"<[^>]*>", "", text or "").strip()


def gil_group(products, groups, amount):
    """(group, new product row's id or None): the product group that stands for an amount of gil (one row, content 0, its
    coefficient the gil), what SetGilTag and RemoveGil take; one is added to both tables' rows ({id: row}) when there
    is none, past every product and product_group id."""
    members = {}
    for r in products.values():
        members.setdefault(int(r["group_id"]), []).append(r)
    for g, rows in sorted(members.items()):
        if len(rows) == 1 and int(rows[0]["content_id"]) == 0 and int(rows[0]["coefficient"]) == amount:
            return g, None
    g, pid = 1 + max([*members, *groups]), 1 + max(products)
    products[pid] = dict(products[min(products)], id=str(pid), content_id="0", group_id=str(g), coefficient=str(amount),
                         purchase_limit="0")
    groups[g] = dict(groups[min(groups)], id=str(g))
    return g, pid
