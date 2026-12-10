"""Register remaster fields against the geometry and tile art in the original maps."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property, lru_cache

import numpy as np


def tile_signatures(tiles):
    rgba = tiles.astype(np.float32) / 255
    alpha = rgba[..., 3:4]
    color = rgba[..., :3] * alpha
    light = color.mean(axis=-1, keepdims=True)
    texture = (light - light.mean(axis=(1, 2), keepdims=True)) / (.12 + light.std(axis=(1, 2), keepdims=True))
    channels = np.concatenate((color * .65, alpha * .80, texture * .28), axis=-1)
    return channels.reshape(-1, 4, 4, 4, 4, 5).mean(axis=(2, 4)).reshape(len(tiles), -1)


def tile_distance(first, second):
    a, b = tile_signatures(np.stack((first, second)))
    return float(np.square(a - b).mean())


def material_color(tile, mask):
    rgb = tile[..., :3][mask].mean(axis=0)
    return rgb / (16 + rgb.sum())


def fft(data):
    return np.fft.rfft2(data, axes=(0, 1))


@dataclass(frozen=True, eq=False)
class OriginalField:
    map_id: int
    layout: np.ndarray
    art: np.ndarray
    tile_ids: np.ndarray

    @cached_property
    def features(self):
        return tile_signatures(self.art)

    @property
    @lru_cache(maxsize=32)
    def spectrum(self):
        grid = self.features[self.layout]
        return fft(grid), fft(grid * grid)


def register_field(samples, features, originals):
    """Find a distinct translation using varied tiles, with no vote from water effects."""
    if not originals or len(features) < 12:
        return None
    height, width = originals[0].layout.shape
    counts = Counter(key for _, _, key in samples)
    weights = np.zeros((height, width), np.float32)
    size = len(next(iter(features.values())))
    native = np.zeros((*weights.shape, size), np.float32)
    constant = 0
    for x, y, key in samples:
        sample = features[key]
        weight = counts[key] ** -.8
        weights[y % height, x % width] += weight
        native[y % height, x % width] += weight * sample
        constant += weight * np.dot(sample, sample)
    weight_frequency, native_frequency = fft(weights[..., None]).conj(), fft(native).conj()
    candidates = []
    for original in originals:
        direct, squared = original.spectrum
        errors = (np.fft.irfft2((squared * weight_frequency - 2 * direct * native_frequency).sum(axis=-1),
                                s=(height, width), axes=(0, 1)) + constant) / (weights.sum() * size)
        best, second = np.argpartition(errors.ravel(), 1)[:2]
        cost, other = errors.flat[best], errors.flat[second]
        # Reject flat and repeating maps as well as adjacent near-ties. A low
        # error on a uniform floor gives no evidence about its coordinates.
        if cost > .041 or other - cost < max(.0012, .085 * cost) or errors.mean() - cost < .006:
            continue
        y, x = divmod(int(best), width)
        dx, dy = (x + width // 2) % width - width // 2, (y + height // 2) % height - height // 2
        candidates.append((float(cost), original.map_id, dx, dy, original))
    candidates.sort(key=lambda row: row[:4])
    if not candidates:
        return None
    cost, _, dx, dy, original = candidates[0]
    for next_cost, _, next_dx, next_dy, other in candidates[1:]:
        if next_cost - cost >= .0015:
            break
        same_pixels = (np.array_equal(original.art, other.art) and np.array_equal(
            np.roll(original.layout, (-dy, -dx), axis=(0, 1)),
            np.roll(other.layout, (-next_dy, -next_dx), axis=(0, 1))))
        if not same_pixels:
            return None
    return original, dx, dy, cost


def registered_tiles(samples, features, original, dx, dy, native_tile, unflip):
    """Require local agreement and a consistent original piece across each remaster slot's uses."""
    height, width = original.layout.shape
    observations = {}
    for x, y, key in samples:
        index = int(original.layout[(y + dy) % height, (x + dx) % width])
        error = float(np.square(features[key] - original.features[index]).mean())
        observations[x, y] = key, index, error

    evidence = defaultdict(Counter)
    errors = defaultdict(Counter)
    used = Counter()
    art = {}
    for (x, y), ((slot, flip), index, error) in observations.items():
        neighbors = [observations[p][2] for p in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
                     if p in observations]
        if not neighbors or np.median(neighbors) > .035:
            continue
        used[slot] += 1
        if error > .038:
            continue
        tile = unflip(original.art[index], flip)
        stock = native_tile(slot)
        painted = stock[..., 3] > 32
        if np.any(painted & (tile[..., 3] <= 32)):
            continue
        # An added alcove or ledge can cross water in the registered original.
        # Layout alone is not sufficient to exchange strongly different materials.
        if np.abs(material_color(tile, painted) - material_color(stock, painted)).mean() > .075:
            continue
        key = tile.tobytes()
        art.setdefault(key, (tile, index, flip))
        evidence[slot][key] += 1
        errors[slot][key] += error

    for slot, votes in evidence.items():
        key = max(votes, key=lambda key: (votes[key] / (.018 + errors[slot][key] / votes[key]), key))
        count = votes[key]
        score = errors[slot][key] / count
        if count < .58 * used[slot] or (count == 1 and score > .017):
            continue
        tile, index, flip = art[key]
        yield slot, tile, original.tile_ids[index], flip, count, score
