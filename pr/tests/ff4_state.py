"""What a test module that builds FF IV's rooms imports: `from ff4_state import setUpModule  # noqa: F401`."""
import unittest


def setUpModule():
    """FF IV's rooms point the PR-side helpers at FF IV (ff4_maps.use_ff4): put back afterwards for the other games' tests."""
    import prdata as P
    import snes_maps as SM
    import snes_rooms as R
    kept = [(m, n, getattr(m, n)) for m, n in ((P, "VANILLA"), (R, "LAYERS"), (R, "WATER"), (R, "GAME"), (SM, "_tilemaps"))
            if hasattr(m, n)]

    def put_back():
        for m, n, v in kept:
            setattr(m, n, v)
        for cache in (R._cells_cache, R._samples, R._textures, getattr(SM, "_walkable", {})):
            cache.clear()
    unittest.addModuleCleanup(put_back)
