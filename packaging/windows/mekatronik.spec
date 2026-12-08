# PyInstaller: one folder with the three programs (mekatronik.exe with a console, mekatronik-gui.exe and
# mekatronik-agent.exe without), sharing one _internal, and the folder licenses: the licences of the
# software the package brings along (licenses\THIRD-PARTY.txt lists it). Run by build.ps1 from an
# environment where mekatronik[agent,gui] is installed (its metadata gives the About page its version).
import importlib.metadata
import os
import pathlib
import re
import shutil
import sys

import libusb_package
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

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
    # the libusb DLL alone, next to Python's files (transport/direct.py looks there): the module that
    # brings it is under Apache-2.0, which does not go with GPL-2.0-only in one package
    binaries=[(str(libusb_package.get_library_path()), ".")],
    hiddenimports=collect_submodules("winrt"),
    # Linux only, or never used; and Python's ssl and hashlib-on-OpenSSL, which would bring OpenSSL
    # (Apache-2.0) along: nothing here uses the network, and hashlib has its own algorithms without it
    excludes=["gi", "dbus", "tkinter", "pytest", "setuptools", "libusb_package", "ssl", "_ssl", "_hashlib"],
    noarchive=False,
)
# Qt parts its plugins drag in and a widgets program never loads (about 40 MB): the software OpenGL
# renderer, Quick/QML, PDF, the on-screen keyboard, and the plugins that need them; Qt's TLS on OpenSSL
UNUSED = re.compile(r"(opengl32sw|Qt6Quick|Qt6Qml|Qt6Pdf|Qt6VirtualKeyboard|qpdf|qtvirtualkeyboardplugin|"
                    r"qopensslbackend)[^\\/]*$", re.I)
analysis.binaries = [entry for entry in analysis.binaries if not UNUSED.search(entry[0])]
# Only what Python and the build's environment hold goes into the package: PyInstaller also takes the
# libraries it finds in other folders of the build machine (an OpenSSL for Qt's TLS plugin, which is
# left out above; copies of Windows' C runtime), and those are nobody's choice
OWN = [os.path.normcase(os.path.realpath(folder)) + os.sep for folder in (sys.prefix, sys.base_prefix)]
foreign = [entry for entry in analysis.binaries
           if not os.path.normcase(os.path.realpath(entry[1])).startswith(tuple(OWN))]
for entry in foreign:
    print(f"left out: {entry[0]} (from {entry[1]})")
analysis.binaries = [entry for entry in analysis.binaries if entry not in foreign]
# what must not be in the package: it has no licence text in the folder licenses, by choice (see
# excludes)
for entry in analysis.binaries + analysis.datas:
    if re.search(r"(^|[\\/])(_ssl|_hashlib)\.[^\\/]*$|(^|[\\/])libusb_package[\\/]", entry[0], re.I):
        raise SystemExit(f"not to be packaged: {entry[0]} (from {entry[1]})")
pyz = PYZ(analysis.pure)
launchers = {pathlib.Path(launcher).stem for launcher, _, _ in PROGRAMS.values()}
exes = []
for name, (launcher, console, description) in PROGRAMS.items():
    own = pathlib.Path(launcher).stem
    scripts = [entry for entry in analysis.scripts if entry[0] == own or entry[0] not in launchers]
    exes.append(EXE(pyz, scripts, [], exclude_binaries=True, name=name, console=console, upx=False,
                    icon=str(ROOT / "windows" / "Mekatronik.ico"), version=version_file(name, description)))
COLLECT(*exes, analysis.binaries, analysis.datas, upx=False, name="mekatronik")


def licences(folder):
    """The folder licenses of the package: the list of what it brings along, with the versions of this
    build, and each licence text. A text that is not found stops the build."""
    names = ("mekatronik", "PySide6", "libusb-package", "pyusb", "tomlkit", "winrt-runtime", "pyinstaller")
    versions = {name.replace("-", "_").lower(): importlib.metadata.version(name) for name in names}
    versions["python"] = sys.version.split()[0]
    # the tags of the sources: Qt's as the first three numbers of PySide6's version, libusb's as those of
    # the module that brings its DLL
    versions["qt"] = ".".join(versions["pyside6"].split(".")[:3])
    versions["libusb"] = ".".join(versions["libusb_package"].split(".")[:3])
    here = HERE / "licenses"
    texts = {"GPL-2.0.txt": ROOT / "LICENSE",
             "Python-LICENSE.txt": pathlib.Path(sys.base_prefix) / "LICENSE.txt",       # of the Python that builds
             "libusb-LGPL-2.1.txt": here / "LGPL-2.1.txt"}
    for target, name in (("pyusb-LICENSE.txt", "pyusb"), ("tomlkit-LICENSE.txt", "tomlkit"),
                         ("winrt-LICENSE.txt", "winrt-runtime"), ("PyInstaller-COPYING.txt", "pyinstaller")):
        found = [file for file in importlib.metadata.files(name)
                 if ".dist-info" in file.parts[0] and re.match(r"(LICEN[CS]E|COPYING)", file.name)]
        if len(found) != 1:
            raise SystemExit(f"licence of {name}: {[str(file) for file in found] or 'not found'}")
        texts[target] = pathlib.Path(found[0].locate())
    folder.mkdir(parents=True, exist_ok=True)
    for target, source in texts.items():
        if not source.is_file():
            raise SystemExit(f"licence text not found: {source}")
        shutil.copyfile(source, folder / target)
    listed = (here / "THIRD-PARTY.txt").read_text(encoding="utf-8")
    missing = [target for target in texts if target not in listed]
    if missing:
        raise SystemExit(f"THIRD-PARTY.txt does not name {missing}")
    (folder / "THIRD-PARTY.txt").write_text(listed.format(**versions), encoding="utf-8", newline="\r\n")


licences(pathlib.Path(DISTPATH) / "mekatronik" / "licenses")
