#!/bin/bash
# Test build of the Arch packages from the HEAD of this repository (uncommitted changes are left out), in a
# clean archlinux:base-devel container (podman), tests included. Version: the PKGBUILD's, followed by
# "dev" and the number of commits (older than the release itself for pacman); with --release the
# PKGBUILD's alone, for the commit of the tag (packaging/release-check.sh).
#   packaging/arch/build.sh [--release]        ->  packaging/arch/out/*.pkg.tar.zst
#   sudo pacman -U packaging/arch/out/mekatronik-*.pkg.tar.zst
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
if [ "${1:-}" = --release ]; then
  version=$("$repo/packaging/release-check.sh")
else
  [ -z "$(git -C "$repo" status --porcelain)" ] || echo "note: uncommitted changes are not in the build" >&2
  version="$(sed -n 's/^pkgver=//p' "$here/PKGBUILD")dev$(git -C "$repo" rev-list --count HEAD)"
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git -C "$repo" archive --format=tar.gz --prefix="mekatronik-$version/" -o "$work/mekatronik-$version.tar.gz" HEAD
sed "s/^pkgver=.*/pkgver=$version/" "$here/PKGBUILD" > "$work/PKGBUILD"
cp "$here"/*.install "$work/"
mkdir -p "$here/out"
podman run --rm -v "$work:/in:ro,Z" -v "$here/out:/out:Z" docker.io/library/archlinux:base-devel bash -c '
  set -e
  pacman -Syu --noconfirm >/dev/null
  useradd -m builder
  echo "builder ALL=(ALL) NOPASSWD: /usr/bin/pacman" > /etc/sudoers.d/builder
  cp -r /in /home/builder/build && chown -R builder /home/builder/build
  cd /home/builder/build
  su builder -c "makepkg --syncdeps --noconfirm --skipchecksums"
  cp *.pkg.tar.zst /out/'
ls -1 "$here/out"/*"$version"*
