"""FF VI's opera scenes (kit tool): the sheets their timelines draw, with a mod's people and thrown thing on them.

The aria, the balcony and the dance are timelines with sheets of their own (the bundle ff6_opera_opera_event), not the
map objects' atlases, so another sprite on Maria's map object doesn't show there. sheet() draws a mod's frames over one
of these sheets and prop() its thing over the bouquet's pictures; pr_art's ArtWriter.sheet() writes them for the plugin
(SheetArt, OperaArt). Every picture comes from the player's own game (pr_art.GameArt).

    art = pr_art.GameArt()
    for texture in SHEETS["Maria"]:
        w, h, rgba = sheet(art, texture, draw)      # draw(act, mirrored) -> a 32x32 frame, or None: the game's stays
"""
import re

GROUP = "ff6_opera_opera_event"
FRAME = 32
SHEETS = {"Maria": ["chr_maria_opera01"], "Draco": ["chr_doraqu_opera01", "chr_doraqu_opera01_w"],
          "Impresario": ["chr_dancho_opera01"], "Ralse": ["MO_FF6_N048_C03", "MO_FF6_N048_C031"]}
# the bouquet: in the air, its flash, and the buttons' pictures (throw it: with an arrow; pick it up: a map object's frame)
BOUQUET, FLASH, THROW, PICK_UP = "Default_00", "Default_00_w", "icon_throw_bouquet", ("mo_ff6_b097_c00", "Default_00")
PICK_UP_ADDRESS = "Assets/GameAssets/Serial/Res/Chara/Map/MO_FF6_B097_C00/Default_00"
HOLDS = ("Bouquet_00", "BoequetR_00")               # Maria's frames with the bouquet in her hands (its name is misspelt)

# a frame's name (its animation's part) -> what it shows; "R" ones are drawn facing right. front, back and side walk in
# three steps, sing opens and closes the mouth.
ACTS = {"default": "front", "dwalk": "front", "dwalkr": "front", "talk": "front", "lookdowneyeclose": "front",
        "walkb": "back", "uwalk": "back", "walkl": "side", "lwalk": "side", "walkr": "side", "rwalk": "side",
        "lookdownl": "side", "looklefteyeclose": "side", "bouquet": "side", "boequetr": "side",
        "sing": "sing", "lsing": "sing", "rsing": "sing", "lsingeyeclose": "sing", "rsingeyeclose": "sing",
        "closeeyessing": "sing", "singwalkl": "sing", "singwalkr": "sing", "laugh": "sing",
        "hand": "gesture", "handup": "gesture", "throw": "gesture", "play": "gesture", "fall": "lying", "down": "lying"}
STANDS = {"talk", "lookdowneyeclose", "lookdownl", "looklefteyeclose", "bouquet", "boequetr"}      # one still picture
MIRRORED = {"walkr", "rwalk", "rsing", "rsingeyeclose", "singwalkr", "boequetr"}


def act(name):
    """A frame name -> (what it shows with its step: front0..2, back0..2, side0..2, sing0..1, gesture, lying; mirrored),
    or None for one that shows no person (a shadow)."""
    m = re.match(r"([A-Za-z]+)_(\d\d)(_w)?$", name)
    kind = ACTS.get(m.group(1).lower()) if m else None
    if not kind:
        return None
    what, step = m.group(1).lower(), int(m.group(2))
    if kind in ("front", "back", "side"):
        kind += "1" if what in STANDS or step > 2 else str(step)
    elif kind == "sing":
        kind += str(step % 2)
    return kind, what in MIRRORED


def _put(rgba, w, x0, y0, fw, fh, px, over=False):
    """A frame's pixels at (x0, y0) of a picture `w` wide; `over`: only where the frame has any."""
    for y in range(fh):
        for x in range(fw):
            i, o = (y * fw + x) * 4, ((y0 + y) * w + x0 + x) * 4
            if px[i + 3] or not over:
                rgba[o:o + 4] = px[i:i + 4]


def _white(px):
    return b"".join(b"\xff\xff\xff" + px[i + 3:i + 4] if px[i + 3] else b"\0\0\0\0" for i in range(0, len(px), 4))


def sheets(art, names):
    """These scene textures of the player's game: {name: (w, h, rgba, {frame: rect})}."""
    import pr_atlas
    path = art.bundle(GROUP)
    return pr_atlas.sheets(path, set(names)) if path else {}


def redrawn(sheet, draw, white=False):
    """A sheet (sheets()) with every person's frame drawn anew -> (w, h, rgba). white: as the flash's silhouettes."""
    w, h, rgba, frames = sheet
    out = bytearray(rgba)
    for name, (x, y, fw, fh) in frames.items():
        a = act(name)
        px = draw(*a) if a and (fw, fh) == (FRAME, FRAME) else None
        if px:
            _put(out, w, x, y, fw, fh, _white(px) if white else px)
    return w, h, bytes(out)


def fitted(thing, w, h):
    """A picture (w, h, rgba) in w x h: centred, or shrunk to fit when it is larger."""
    tw, th, px = thing
    k = max(1.0, tw / w, th / h)
    nw, nh = max(1, round(tw / k)), max(1, round(th / k))
    small = b"".join(px[(int((y + .5) * th / nh) * tw + int((x + .5) * tw / nw)) * 4:][:4] for y in range(nh) for x in range(nw))
    out = bytearray(w * h * 4)
    _put(out, w, (w - nw) // 2, (h - nh) // 2, nw, nh, small)
    return w, h, bytes(out)


def _flowers(rgba, w, rect):
    """The middle of the bouquet's pink petals in a frame, from the frame's corner."""
    x0, y0, fw, fh = rect
    at = [(x, y) for y in range(fh) for x in range(fw)
          for r, g, b, a in [rgba[((y0 + y) * w + x0 + x) * 4:][:4]] if a and r > 160 and g < 130 and 70 < b < 210 and r > b]
    if not at:
        return None
    xs, ys = [p[0] for p in at], [p[1] for p in at]
    return (min(xs) + max(xs) + 1) // 2, (min(ys) + max(ys) + 1) // 2


def held(maria, drawn, thing):
    """Maria's sheet as `drawn` ((w, h, rgba), or the game's own) with the thing in her hands where the game's sheet
    (`maria`, sheets()) has the bouquet."""
    w, h, rgba, frames = maria
    out = bytearray(drawn[2] if drawn else rgba)
    tw, th, px = thing
    for name in HOLDS:
        at = _flowers(rgba, w, frames[name]) if name in frames else None
        if at:
            x, y, fw, fh = frames[name]
            left = min(max(at[0] - tw // 2, 0), fw - tw)
            top = min(max(at[1] - th // 2, 0), fh - th)
            _put(out, w, x + left, y + top, tw, th, px, over=True)
    return w, h, bytes(out)


def prop(pictures, thing):
    """The bouquet's textures (sheets() of BOUQUET, FLASH, THROW) with another thing (w, h, rgba) in its place:
    {name: (w, h, rgba)}. The throw button keeps its arrow."""
    out = {}
    w, h, flowers = pictures[BOUQUET][:3]
    small = fitted(thing, w, h)
    out[BOUQUET] = small
    if FLASH in pictures:
        out[FLASH] = (w, h, _white(small[2]))
    if THROW in pictures:
        iw, ih, icon = pictures[THROW][:3]
        # where the bouquet lies in the button's picture: the offset most of its pixels agree at
        same = lambda dx, dy: [((y + dy) * iw + x + dx) * 4 for y in range(h) for x in range(w)
                               if 0 <= x + dx < iw and 0 <= y + dy < ih and flowers[(y * w + x) * 4 + 3]
                               and icon[((y + dy) * iw + x + dx) * 4:][:4] == flowers[(y * w + x) * 4:][:4]]
        dx, dy = max(((dx, dy) for dx in range(-3, 4) for dy in range(-3, 4)), key=lambda o: len(same(*o)))
        arrow = bytearray(icon)
        for o in same(dx, dy):
            arrow[o:o + 4] = b"\0\0\0\0"
        button = bytearray(iw * ih * 4)
        for y in range(h):
            for x in range(w):
                if 0 <= x + dx < iw and 0 <= y + dy < ih:
                    i = ((y + dy) * iw + x + dx) * 4
                    button[i:i + 4] = small[2][(y * w + x) * 4:][:4]
        _put(button, iw, 0, 0, iw, ih, bytes(arrow), over=True)
        out[THROW] = (iw, ih, bytes(button))
    return out
