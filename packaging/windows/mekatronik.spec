# PyInstaller: one folder with the three programs (mekatronik.exe with a console, mekatronik-gui.exe and
# mekatronik-agent.exe without), sharing one _internal. Run by build.ps1 from an environment where
# mekatronik[agent,gui] is installed (its metadata gives the About page its version).
import pathlib
import re

from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules, copy_metadata

ROOT = pathlib.Path(SPECPATH).resolve().parents[1]
HERE = pathlib.Path(SPECPATH)
VERSION = re.search(r'^version = "(.+?)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
NUMBERS = tuple(([int(n) for n in re.findall(r"\d+", VERSION.split(".dev")[0])] + [0, 0, 0, 0])[:4])
PROGRAMS = {   # exe name -> (launcher, console, description: the name Windows shows for the running program)
    "mekatronik": ("run_cli.py", True, "Mekatronik command line tool"),
    "mekatronik-gui": ("run_gui.py", False, "Mekatronik"),
    "mekatronik-agent": ("run_agent.py", False, "Mekatronik Agent"),
}


def version_file(name, description):
    """The version resource of an exe, as the file PyInstaller reads."""
    strings = {"CompanyName": "Davide Del Grande", "FileDescription": description, "FileVersion": VERSION,
               "InternalName": name, "LegalCopyright": "GPL-2.0-only", "OriginalFilename": f"{name}.exe",
               "ProductName": "Mekatronik", "ProductVersion": VERSION}
    table = ", ".join(f"StringStruct({key!r}, {value!r})" for key, value in strings.items())
    path = pathlib.Path(workpath) / f"{name}.version"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={NUMBERS}, prodvers={NUMBERS}, mask=0x3f, flags=0x0, "
        f"OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)), kids=[StringFileInfo([StringTable('040904B0', "
        f"[{table}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n", encoding="utf-8")
    return str(path)


icons = [(str(png), str(pathlib.Path("icons", "hicolor", png.parent.parent.name, "apps")))
         for png in sorted((ROOT / "linux" / "icons" / "hicolor").glob("*/apps/*.png"))]

analysis = Analysis(
    [str(HERE / launcher) for launcher, _, _ in PROGRAMS.values()],
    pathex=[],
    datas=icons + copy_metadata("mekatronik"),
    binaries=collect_dynamic_libs("libusb_package"),
    hiddenimports=collect_submodules("winrt"),
    excludes=["gi", "dbus", "tkinter", "pytest", "setuptools"],      # Linux only, or never used
    noarchive=False,
)
# Qt parts its plugins drag in and a widgets program never loads (about 40 MB): the software OpenGL
# renderer, Quick/QML, PDF, the on-screen keyboard, and the plugins that need them
UNUSED = re.compile(r"(opengl32sw|Qt6Quick|Qt6Qml|Qt6Pdf|Qt6VirtualKeyboard|qpdf|qtvirtualkeyboardplugin)[^\\/]*$",
                    re.I)
analysis.binaries = [entry for entry in analysis.binaries if not UNUSED.search(entry[0])]
pyz = PYZ(analysis.pure)
launchers = {pathlib.Path(launcher).stem for launcher, _, _ in PROGRAMS.values()}
exes = []
for name, (launcher, console, description) in PROGRAMS.items():
    own = pathlib.Path(launcher).stem
    scripts = [entry for entry in analysis.scripts if entry[0] == own or entry[0] not in launchers]
    exes.append(EXE(pyz, scripts, [], exclude_binaries=True, name=name, console=console, upx=False,
                    icon=str(ROOT / "windows" / "Mekatronik.ico"), version=version_file(name, description)))
COLLECT(*exes, analysis.binaries, analysis.datas, upx=False, name="mekatronik")
