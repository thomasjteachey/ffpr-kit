"""The kit's tools run with no mod repository around them. kitpath.py is a mod repository's file (it puts the kit on its
tools' path), so a tool of the kit may only try to import it: snes_mod_art.py did without the try, and every one-button
FF VI port (port.py --rom) stopped there when the kit was alone."""
import ast
import glob
import os
import unittest

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")


def bare(source):
    """the lines that import kitpath outside a try that catches ImportError"""
    out = []

    def walk(node, tried):
        if isinstance(node, ast.Import) and any(a.name == "kitpath" for a in node.names) and not tried:
            out.append(node.lineno)
        if isinstance(node, ast.Try):
            caught = {n.id for h in node.handlers for n in ast.walk(h.type or ast.Name("ImportError")) if isinstance(n, ast.Name)}
            for n in node.body:
                walk(n, tried or bool(caught & {"ImportError", "ModuleNotFoundError", "Exception"}))
            for n in node.handlers + node.orelse + node.finalbody:
                walk(n, tried)
            return
        for n in ast.iter_child_nodes(node):
            walk(n, tried)
    walk(ast.parse(source), False)
    return out


class KitAlone(unittest.TestCase):
    def test_what_it_finds(self):
        self.assertEqual(bare("import os\nimport kitpath\n"), [2])
        self.assertEqual(bare("try:\n    import kitpath\nexcept ImportError:\n    pass\n"), [])

    def test_no_tool_needs_a_mod_repository(self):
        found = {}
        for path in glob.glob(os.path.join(TOOLS, "**", "*.py"), recursive=True):
            with open(path, encoding="utf-8-sig") as f:
                lines = bare(f.read())
            if lines:
                found[os.path.relpath(path, TOOLS)] = lines
        self.assertEqual(found, {})


if __name__ == "__main__":
    unittest.main()
