"""Audit visible 16-pixel borders in the PR maps that use a terrain pack."""

from collections import Counter, defaultdict
from functools import lru_cache

import numpy as np


LAYER_ORDER = {name: order for order, name in enumerate((
    "BottomLayer", "BottomWater", "GroundLayer", "GroundWater",
    "UpperLayer", "UpperWater", "CeilLayer"))}
WATER_BACKING = {f"{layer}Water": f"{layer}Layer" for layer in ("Bottom", "Ground", "Upper")}


def water_renderer_slots(data, cells):
    """Keep the effects texture and the art it reflects or blends with."""
    water = set()
    backing = {}
    slots = set()
    for x, y, atlas, slot, _, layer in cells(data, with_layer=True):
        if layer in WATER_BACKING:
            slots.add((atlas, slot))
            water.add((x, y, WATER_BACKING[layer]))
        else:
            backing[x, y, layer] = atlas, slot
    slots.update(backing[cell] for cell in water if cell in backing)
    return slots


def displayed_tile(tile, flip):
    if flip & 0x20000000:
        tile = tile.transpose(1, 0, 2)
    if flip & 0x40000000:
        tile = tile[::-1]
    if flip & 0x80000000:
        tile = tile[:, ::-1]
    return tile


def visible_neighbors(maps, patches, bindings, atlases, tile_at, cells, redirects, reference):
    """Collect borders from the visible layer, including flips and field redirects."""
    @lru_cache(maxsize=32768)
    def stock_edge(atlas, slot, flip, axis, tail):
        tile = displayed_tile(tile_at(atlases[atlas], slot), flip)
        if tile.shape != (16, 16, 4):
            return np.zeros(16, dtype=np.uint8)
        return (tile if axis else tile.swapaxes(0, 1))[-1 if tail else 0, :, 3]

    @lru_cache(maxsize=65536)
    def visible_edge(items, axis, tail):
        covered = 0
        for atlas, slot, flip, patch, target in items:
            alpha = stock_edge(atlas, slot, flip, axis, tail)
            bits = int.from_bytes(np.packbits(alpha > 200, bitorder="little").tobytes(), "little")
            visible = bits & ~covered
            if visible.bit_count() >= 12:
                return (atlas, slot, flip, patch, target), visible
            covered |= int.from_bytes(np.packbits(alpha > 32, bitorder="little").tobytes(), "little")
            if covered.bit_count() > 4:
                break
        return None

    def reference_edge(tile, axis, tail):
        tile = tile if axis else tile.swapaxes(0, 1)
        return (tile[-3:][::-1] if tail else tile[:3]).tobytes()

    for mid, name, data in maps:
        layers = defaultdict(dict)
        used = Counter()
        edits = {key: tuple({(cell, old - 1): new - 1 for cell, old, new in channel}
                            for channel in redirects[key])
                 for tset in data["tilesets"]
                 if (key := f"{tset['name']}#{mid}") in redirects}
        for x, y, atlas_name, slot, flip, layer in cells(data, with_layer=True):
            atlas = bindings.get((mid, atlas_name))
            if layer not in LAYER_ORDER or atlas is None:
                continue
            local = f"{atlas_name}#{mid}"
            patch = local if local in patches else atlas_name
            target = slot
            if local in edits and layer in ("BottomLayer", "GroundLayer"):
                change = edits[local][layer == "GroundLayer"]
                target = change.get((y * data["width"] + x, slot), slot)
            layers[x, y][LAYER_ORDER[layer]] = (atlas, slot, flip, patch, target)
            used[patch, target] += 1
        stacks = {xy: tuple(v for _, v in sorted(stack.items(), reverse=True)) for xy, stack in layers.items()}
        neighbors = Counter()
        original = reference.get(mid)
        for (x, y), stack in stacks.items():
            for axis, (dx, dy) in enumerate(((1, 0), (0, 1))):
                other = stacks.get((x + dx, y + dy))
                if other is None:
                    continue
                left, right = visible_edge(stack, axis, True), visible_edge(other, axis, False)
                if left and right and (mask := left[1] & right[1]).bit_count() >= 12:
                    expected = (reference_edge(original(x, y), axis, True),
                                reference_edge(original(x + dx, y + dy), axis, False)) if original else ()
                    neighbors[left[0], right[0], axis, mask, expected] += 1
        yield mid, name, used, neighbors


def review_surfaces(maps, patches, bindings, atlases, tile_at, cells, redirects=None, *, exact=(), reference=None,
                    fix=True):
    """Keep a continuous surface when a source patch and a PR fallback cannot meet cleanly."""
    redirects = redirects or {}

    @lru_cache(maxsize=32768)
    def border(ref, axis, tail, changed):
        atlas, slot, flip, patch, target = ref
        tile = patches[patch][target] if changed else tile_at(atlases[atlas], slot)
        tile = displayed_tile(tile, flip)
        tile = tile if axis else tile.swapaxes(0, 1)
        return (tile[-3:][::-1] if tail else tile[:3])[:, :, :3].astype(np.int16)

    @lru_cache(maxsize=131072)
    def bad_states(edge):
        a, b, axis, mask, expected = edge
        ar = a[-2:]
        br = b[-2:]
        states = [ref[1] in patches.get(ref[0], {}) for ref in (ar, br)]
        if not any(states):
            return 0
        pixels = [i for i in range(16) if mask & (1 << i)]
        left = border(a, axis, True, False)[:, pixels]
        right = border(b, axis, False, False)[:, pixels]
        old = np.abs(left[0] - right[0]).mean()
        if old > 55:
            return 0
        colors = np.stack((left.mean(axis=(0, 1)), right.mean(axis=(0, 1))))
        brightness = colors.sum(axis=1) + 1
        chroma = colors / brightness[:, None]
        # Adjacent shade or snow variants can already differ in brightness.
        # Compare the change across the border to discount texture detail.
        surface = np.abs(chroma[0] - chroma[1]).mean() <= .055 and max(brightness) <= 2.35 * min(brightness)
        replacement_a = border(a, axis, True, True)[:, pixels] if states[0] else left
        replacement_b = border(b, axis, False, True)[:, pixels] if states[1] else right
        limit = max(30, old + 15, old * 1.55)
        old_tone = np.abs(colors[0] - colors[1]).mean()

        def mixed_seam(first, second):
            edge_jump = np.abs(first[0] - second[0]).mean()
            tone_jump = np.abs(first.mean(axis=(0, 1)) - second.mean(axis=(0, 1))).mean()
            return edge_jump > limit or (surface and edge_jump > old + 7 and tone_jump > max(20, old_tone + 14))

        bad = 0
        if states[0] and ar not in exact and ar != br and mixed_seam(replacement_a, right):
            bad |= 1
        if states[1] and br not in exact and ar != br and mixed_seam(left, replacement_b):
            bad |= 2
        if (all(states) and old <= 29 and not (ar in exact and br in exact)
                and np.abs(replacement_a[0] - replacement_b[0]).mean() > limit):
            bad |= 4
        if bad and expected:
            def matches(band, raw):
                sample = np.frombuffer(raw, np.uint8).reshape(3, 16, 4)[:, pixels]
                opaque = sample[..., 3] > 200
                return opaque.sum() >= 30 and np.abs(band[opaque] - sample[..., :3][opaque]).mean() <= 14

            for flag, aa, bb in ((1, replacement_a, right), (2, left, replacement_b),
                                 (4, replacement_a, replacement_b)):
                if bad & flag and matches(aa, expected[0]) and matches(bb, expected[1]):
                    bad &= ~flag   # the discontinuity is already in the original map
        return bad

    use = Counter()
    required_by = defaultdict(set)
    conflicts = Counter()
    drop = set()
    inspected = []
    for mid, name, used, neighbors in visible_neighbors(maps, patches, bindings, atlases, tile_at, cells, redirects,
                                                        reference or {}):
        use.update(used)
        flagged = Counter()
        for edge, count in neighbors.items():
            if (bad := bad_states(edge)) == 0:
                continue
            a, b = edge[0][-2:], edge[1][-2:]
            has_a = a[1] in patches.get(a[0], {})
            has_b = b[1] in patches.get(b[0], {})
            flagged[a, b, bad] += count
            if bad & 1:
                if has_b:
                    required_by[b].add(a)
                else:
                    drop.add(a)
            if bad & 2:
                if has_a:
                    required_by[a].add(b)
                else:
                    drop.add(b)
            if bad & 4:
                conflicts[tuple(sorted((a, b)))] += count
        inspected.append((mid, name, sum(neighbors.values()), flagged))

    def component(start):
        pending, chain = [start], set()
        while pending:
            slot = pending.pop()
            if slot in chain or slot in drop:
                continue
            chain.add(slot)
            pending.extend(required_by[slot])
        return chain

    if fix:
        for slot in sorted(drop.copy()):
            # Initial rejections also have dependants that require their SNES pixels.
            drop.discard(slot)
            drop.update(component(slot))
        for (a, b), _ in sorted(conflicts.items(), key=lambda item: (-item[1], item[0])):
            if a in drop or b in drop:
                continue
            drop.update(min((component(a), component(b)), key=lambda chain: (
                sum(r in exact for r in chain), sum(use[r] for r in chain), len(chain))))
    else:
        drop.clear()

    report = []
    for mid, name, count, flagged in inspected:
        before = after = 0
        for (a, b, bad), times in flagged.items():
            first = a[1] in patches.get(a[0], {})
            second = b[1] in patches.get(b[0], {})
            state = lambda x, y: (4 if x and y else int(x) + 2 * int(y))
            before += times * bool(bad & state(first, second))
            after += times * bool(bad & state(first and a not in drop, second and b not in drop))
        report.append({"id": mid, "map": name, "visible_borders": count,
                       "introduced_before": before, "introduced_after": after})
    if fix and any(row["introduced_after"] for row in report):
        raise ValueError("terrain seam review left an incompatible visible border")
    for name, slot in drop:
        patches[name].pop(slot)
    return report, drop


def review_field_maps(maps, patches, sources, bindings, atlases, tile_at, cells, redirects=None, *, exact=(),
                      reference=None):
    """Limit a shared atlas rejection to the maps that actually have that edge."""
    used_by = defaultdict(set)
    for mid, _, data in maps:
        for tileset in data["tilesets"]:
            base = tileset["name"]
            local = f"{base}#{mid}"
            if patches.get(base) and local not in patches and bindings.get((mid, base)) == base:
                used_by[base].add(local)
    scopes = {base: sorted(keys) for base, keys in used_by.items() if len(keys) > 1}
    local_exact = set(exact)
    for base, keys in scopes.items():
        anchored = patches[base].keys() & {slot for atlas, slot in exact if atlas == base}
        for key in keys:
            patches[key] = dict(patches[base])
            if sources is not None:
                sources[key] = dict(sources.get(base, {}))
            local_exact.update((key, slot) for slot in anchored)

    report, dropped = review_surfaces(maps, patches, bindings, atlases, tile_at, cells, redirects,
                                      exact=local_exact, reference=reference)
    for key, slot in dropped:
        if sources is not None and key in sources:
            sources[key].pop(slot, None)
            sources[key].pop(str(slot), None)

    for base, keys in scopes.items():
        # Only the subset of retained slots differs. Use the most common result as
        # the shared atlas, with explicit overrides where a map differs from it.
        states = {key: frozenset(patches[key]) for key in keys}
        frequency = Counter(states.values())
        default = max(keys, key=lambda key: (frequency[states[key]], len(states[key]), key))
        patches[base] = patches[default]
        if sources is not None:
            sources[base] = sources[default]
        for key in keys:
            if states[key] == states[default]:
                del patches[key]
                if sources is not None:
                    del sources[key]
    return report, dropped
