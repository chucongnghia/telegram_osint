"""Offline syntax and duplicate-definition checks, including without Ruff installed."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {".git", ".cache", ".venv", "__pycache__", "build", "dist", "node_modules",
            "data", "media", "json_folder", "sessions"}


def python_files():
    for directory, subdirs, filenames in os.walk(ROOT, followlinks=False):
        subdirs[:] = sorted(name for name in subdirs
                           if name not in EXCLUDED and not name.startswith((".venv-", ".taste", ".motion"))
                           and not (Path(directory) / name).is_symlink())
        for name in sorted(filenames):
            path = Path(directory) / name
            if path.suffix == ".py" and not path.is_symlink():
                yield path


class StaticTests(unittest.TestCase):
    def test_python_syntax_and_unique_top_level_definitions(self):
        for path in python_files():
            with self.subTest(path=str(path.relative_to(ROOT))):
                source = path.read_bytes()
                # compile() validates executable syntax without writing bytecode.
                compile(source, str(path), "exec")
                tree = ast.parse(source, filename=str(path), feature_version=(3, 11))
                definitions = {}
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        self.assertNotIn(
                            node.name, definitions,
                            f"duplicate top-level definition {node.name!r} at lines "
                            f"{definitions.get(node.name)} and {node.lineno}",
                        )
                        definitions[node.name] = node.lineno


if __name__ == "__main__":
    unittest.main()
