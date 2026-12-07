"""Import rules between the parts of the package:

- protocol imports nothing else of the package; model imports only protocol; layouts nothing;
- the common parts never import cli, gui or agent; those three never import each other;
- control (operations shared by the frontends) uses the state file; the service never does;
- third-party modules only where listed (PySide6 only in gui and in the Windows agent, agent/win: its tray
  is Qt's; the Linux agent uses GLib alone);
- what Windows runs never imports GLib (gi) or the Linux-only transports when it is loaded.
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
    "transport": {"usb", "gi", "libusb_package"},
    "service": {"usb", "gi"},
    "gui": {"PySide6", "tomlkit", "gi"},
    "agent": {"gi"},
}
AGENT_WINDOWS = ("agent", "win")             # the Windows agent: Qt, never GLib
AGENT_WINDOWS_THIRD_PARTY = {"PySide6", "winrt"}


def imports_of(path):
    """Top-level names imported by a module: ('mekatronik', part) or ('ext', module)."""
    package = ["mekatronik", *path.relative_to(SRC).parts[:-1]]
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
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


def third_party_allowed(path):
    part = part_of(path)
    if path.relative_to(SRC).parts[:2] == AGENT_WINDOWS:
        return AGENT_WINDOWS_THIRD_PARTY
    return ALLOWED_THIRD_PARTY.get(part, set())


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
            elif name not in sys.stdlib_module_names and name not in third_party_allowed(path):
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


# what Windows loads: these import neither gi nor a Linux-only transport at module level (a function may,
# behind a check: the CLI asks for the service that way)
PORTABLE = ["protocol", "model", "layouts", "storage", "importers", "control", "cli",
            "transport/__init__.py", "transport/common.py", "transport/direct.py", "transport/wire.py",
            "transport/windriver.py", "transport/consumer.py", "transport/poller.py", "transport/winsources.py",
            "transport/winpipe.py", "transport/pipeclient.py",
            "agent/__init__.py", "agent/__main__.py", "agent/core.py", "agent/win", "gui"]
LINUX_GUI = {"gui/main.py", "gui/session.py"}     # the GUI's Linux side (gui/native.py chooses)
LINUX_ONLY = {"gi", "mekatronik.transport.dbus", "mekatronik.transport.dbusapi", "mekatronik.transport.sources",
              "mekatronik.transport.hidraw", "mekatronik.transport.udev", "mekatronik.layouts.xkb"}


def top_level_imports(path):
    names = []
    for node in ast.parse(path.read_text(encoding="utf-8"), str(path)).body:
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names += [node.module] + [f"{node.module}.{a.name}" for a in node.names]
    return names


def test_windows_modules_free_of_linux():
    problems = []
    for entry in PORTABLE:
        paths = [SRC / entry] if entry.endswith(".py") else sorted((SRC / entry).rglob("*.py"))
        for path in paths:
            if path.relative_to(SRC).as_posix() in LINUX_GUI:
                continue
            for name in top_level_imports(path):
                if name.split(".")[0] in LINUX_ONLY or name in LINUX_ONLY:
                    problems.append(f"{path.relative_to(SRC)} imports {name}")
    assert not problems, "\n".join(problems)
