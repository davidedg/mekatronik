"""Import rules between the parts of the package:

- protocol imports nothing else of the package; model imports only protocol; layouts nothing;
- the common parts never import cli, gui or agent; those three never import each other;
- control (operations shared by the frontends) uses the state file; the service never does;
- third-party modules only where listed (PySide6 only in gui; the agent uses GLib alone).
"""
import ast
import pathlib
import sys

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "mekatronik"
FRONTENDS = {"cli", "gui", "agent"}

# part -> parts of the package it may import (itself always allowed)
ALLOWED_PARTS = {
    "protocol": set(),
    "model": {"protocol"},
    "layouts": set(),
    "storage": {"protocol", "model", "layouts"},
    "importers": {"protocol", "model", "layouts", "storage"},
    "transport": {"protocol", "model"},
    "control": {"protocol", "model", "storage", "transport"},
    "service": {"protocol", "model", "transport"},   # never the user's files
    "cli": {"protocol", "model", "layouts", "storage", "importers", "transport", "control"},
    "gui": {"protocol", "model", "layouts", "storage", "importers", "transport", "control"},
    "agent": {"protocol", "model", "storage", "transport", "control"},
}
ALLOWED_THIRD_PARTY = {
    "storage": {"tomlkit"},
    "importers": {"tomlkit"},
    "transport": {"usb", "gi"},
    "service": {"usb", "gi"},
    "gui": {"PySide6", "tomlkit", "gi"},
    "agent": {"gi"},
}


def imports_of(path):
    """Top-level names imported by a module: ('mekatronik', part) or ('ext', module)."""
    package = ["mekatronik", *path.relative_to(SRC).parts[:-1]]
    found = []
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[:len(package) - node.level + 1]
                names = [".".join(base + ([node.module] if node.module else []))]
            else:
                names = [node.module]
        else:
            continue
        for name in names:
            parts = name.split(".")
            if parts[0] == "mekatronik":
                if len(parts) > 1:
                    found.append(("mekatronik", parts[1]))
            else:
                found.append(("ext", parts[0]))
    return found


def part_of(path):
    rel = path.relative_to(SRC)
    return rel.parts[0] if len(rel.parts) > 1 else None


def test_import_rules():
    problems = []
    for path in sorted(SRC.rglob("*.py")):
        part = part_of(path)
        if part is None:
            continue
        assert part in ALLOWED_PARTS, f"{path}: part {part!r} not in the layer rules"
        for kind, name in imports_of(path):
            if kind == "mekatronik":
                if name != part and name not in ALLOWED_PARTS[part]:
                    problems.append(f"{path.relative_to(SRC)} imports mekatronik.{name}")
            elif name not in sys.stdlib_module_names and name not in ALLOWED_THIRD_PARTY.get(part, set()):
                problems.append(f"{path.relative_to(SRC)} imports third-party {name}")
    assert not problems, "\n".join(problems)


def test_frontends_independent():
    for part, allowed in ALLOWED_PARTS.items():
        if part in FRONTENDS:
            assert not allowed & FRONTENDS, part
        else:
            assert not allowed & FRONTENDS, f"common part {part} may not import a frontend"


def test_pyside_only_in_gui():
    for part, mods in ALLOWED_THIRD_PARTY.items():
        if "PySide6" in mods:
            assert part == "gui", part
