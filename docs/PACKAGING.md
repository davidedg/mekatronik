# Packages

One source, split by directory into the same packages everywhere; the package `mekatronik` installs
them all:

| Package | Contents |
|---|---|
| `mekatronik-hwdb` | the hwdb entry (useful alone: the keyboard's notification codes stop acting as keys) |
| `mekatronik-common` | the library, the service `mekatronikd` and its system files, the icons |
| `mekatronik-cli` | the command `mekatronik` |
| `mekatronik-gui` | the configuration program `mekatronik-gui`; recommends the agent (optional dependency on Arch), since software centres offer this package alone when the keyboard is plugged in |
| `mekatronik-agent` | Mekatronik Agent (`mekatronik-agent`), started with the desktop |

After an upgrade the service restarts by itself (a write running ends first); a keyboard already
plugged in gets the new rules at once.

## Test builds

Each script builds the packages of the last commit (uncommitted changes are left out) in a clean
container with podman, runs the tests, and names the version after the number of commits
(`0.1.0~dev75` for rpm and dpkg, `0.1.0dev75` for pacman: all older than `0.1.0` itself).
Ubuntu 24.04 has no PySide6 and a setuptools too old for `pyproject.toml`.

| Distribution | Command | Packages | Install |
|---|---|---|---|
| Fedora | `packaging/fedora/build.sh [44\|45\|rawhide]` | `packaging/fedora/out/fcN/` | `sudo dnf install ./mekatronik-*.noarch.rpm` |
| Arch Linux | `packaging/arch/build.sh` | `packaging/arch/out/` | `sudo pacman -U mekatronik-*.pkg.tar.zst` |
| Debian 13, Ubuntu 26.04 and later | `packaging/debian/build.sh [debian:13\|ubuntu:rolling]` | `packaging/debian/out/IMAGE/` | `sudo apt install ./mekatronik*.deb` |

On Fedora Atomic (Silverblue, Kinoite, Bazzite...): `rpm-ostree install ./mekatronik-*.noarch.rpm`,
then reboot; or over `bootc usr-overlay` (gone at the next boot): polkit, started before the
overlay, cannot see the new actions, so the package restarts it then.

The Fedora and Debian scripts also install the packages in a second clean container and run
`rpmlint` with `packaging/fedora/mekatronik.rpmlintrc`, or `lintian` with
`packaging/debian/*.lintian-overrides` (the warnings kept, and why).

## Windows

`packaging/windows/build.ps1`, on Windows, with Python 3.12 or later and
[Inno Setup](https://jrsoftware.org/isinfo.php) 7 installed:

```
powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1 [-Python <python.exe>] [-NoInstaller]
```

It builds the working tree as it is (no container, no tests: run `python -m pytest` first):

1. a virtual environment in `build\windows\venv` with the package, its `agent` and `gui` extras and
   PyInstaller;
2. `dist\windows\mekatronik\` with PyInstaller (`mekatronik.spec`): `mekatronik.exe` (console),
   `mekatronik-gui.exe` and `mekatronik-agent.exe`, sharing one `_internal` folder (Python, Qt, the
   libusb DLL, the icons). Qt parts a widgets program never loads are left out; so are OpenSSL
   (with Python's `ssl`) and the `libusb_package` module, both under Apache-2.0: the package takes
   the libusb DLL alone. The folder `licenses` gets the licences of all that is brought along
   and `THIRD-PARTY.txt`, the list of it, written from `packaging/windows/licenses/THIRD-PARTY.txt`
   with the versions of the build. The build stops if a licence text is not found, or if one of
   the parts left out is there: something new in the package needs its entry in that list.
   Only libraries of Python and of the build's environment are packaged: PyInstaller runs with
   Windows' folders alone on its PATH, and a library it still takes from another folder of the
   build machine is dropped, with a line `left out:` in the build's output.
   The list offers the sources of the Qt, Qt for Python and libusb files, at the tags of those
   versions in copies (forks) of their repositories under `github.com/davidedg`: `qtbase`,
   `qtsvg`, `qtimageformats`, `pyside-setup`, `libusb`, `libusb-package`;
3. `dist\windows\mekatronik-<version>-setup.exe` with Inno Setup (`mekatronik.iss`).

The version is the one of `pyproject.toml`. Nothing is signed.

The installer holds no driver logic: it runs the installed `mekatronik.exe driver --repair`, and
the uninstaller `--new-ports off` and `--restore`. The task of new USB ports is turned on in the
program's settings, never by the installer, and an update leaves it as it is. The folder is fixed
(`Program Files\Mekatronik`): the task of new USB ports runs `mekatronik.exe` as SYSTEM, which is
only safe where administrators alone can write.
The installer writes a log in `%TEMP%` (`Setup Log <date> #<n>.txt`: what each driver step
printed); the uninstaller does with `unins000.exe /LOG=<file>`. Both run unattended with
`/VERYSILENT /SUPPRESSMSGBOXES`.
`windows/Mekatronik.ico` is made by `tools/gen_icons.py` from the PNG icons.

## Release

1. On `dev`: `Version` and a `%changelog` entry in `packaging/fedora/mekatronik.spec`, `pkgver` (and
   `pkgrel=1`) in `packaging/arch/PKGBUILD`, the entry of `packaging/debian/changelog` (`unstable`
   instead of `UNRELEASED`, and the date), `version` in `pyproject.toml` (without `.dev0`), a `<release>` (version and date) in
   `linux/metainfo/io.github.davidedg.Mekatronik.metainfo.xml`. `packaging/release-check.sh` checks
   that they agree.
2. Release builds of that commit: each `build.sh` with `--release` (e.g.
   `packaging/fedora/build.sh --release 45`) builds the version itself, from a tarball named as
   GitHub's archive of the tag; it refuses uncommitted changes and versions that disagree. Build
   for every Fedora release Copr builds for.
3. `master` gets the result (then merged back into `dev`) and is pushed to GitHub.
4. Copr builds from the moving tag `copr-build`, on the `create` event of GitHub's webhook (any new
   tag or branch). Move the tag first (moving it fires nothing), then push the release tag, which
   fires the build:

   ```
   git tag -f copr-build master && git push github copr-build --force
   git tag -a vX.Y.Z -m X.Y.Z && git push github vX.Y.Z
   ```

5. Both recipes download `archive/vX.Y.Z.tar.gz`: set its `sha256sums` in the PKGBUILD.
6. The Windows installer: the release tag starts the workflow `Release` on GitHub
   (`.github/workflows/release.yml`; by hand for an existing tag: Actions > Release > Run workflow),
   which runs the tests on Windows, builds the installer with `packaging\windows\build.ps1` in the
   versions of `packaging/windows/constraints.txt`, installs and removes it once, and attaches it to
   a **draft** release with the notes of `packaging/release-notes/X.Y.Z.md` and its SHA-256. Try the
   installer of the draft with a keyboard, then publish the draft.
   To try an installer from a public address before the release (a package manager's manifest), tag
   a commit whose `pyproject.toml` says `X.Y.ZrcN` as `vX.Y.ZrcN`: the draft is then a pre-release.
7. On `dev`, the next version: `Version` in the spec, `pkgver` in the PKGBUILD (`sha256sums` back to
   `SKIP`), an `UNRELEASED` entry in `packaging/debian/changelog`, `X.Y.Z.dev0` in `pyproject.toml`.
   Test builds (`X.Y.Z~devN`) would otherwise be older than the release.
