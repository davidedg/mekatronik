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

## Release

1. On `dev`: `Version` and a `%changelog` entry in `packaging/fedora/mekatronik.spec`, `pkgver` (and
   `pkgrel=1`) in `packaging/arch/PKGBUILD`, an entry in `packaging/debian/changelog`, `version` in
   `pyproject.toml`, a `<release>` (version and date) in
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
6. On `dev`, the next version in the recipes: test builds (`X.Y.Z~devN`) would otherwise be older than
   the release.
