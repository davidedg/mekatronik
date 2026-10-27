#!/bin/bash
# Test build of the Debian packages from the HEAD of this repository (uncommitted changes are left out), in
# a clean container (podman), tests included; then installed in another clean container as a check.
# Version: the changelog's, followed by "~dev" and the number of commits (older than the release); with
# --release the changelog's alone, for the commit of the tag (packaging/release-check.sh).
#   packaging/debian/build.sh [--release] [IMAGE]     IMAGE: debian:13 (default), ubuntu:rolling...
#   ->  packaging/debian/out/IMAGE/*.deb
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
mode=dev
[ "${1:-}" != --release ] || { mode=release; shift; }
image=${1:-debian:13}
if [ $mode = release ]; then
  upstream=$("$repo/packaging/release-check.sh")
else
  [ -z "$(git -C "$repo" status --porcelain)" ] || echo "note: uncommitted changes are not in the build" >&2
  upstream="$(sed -n '1s/^mekatronik (\([^-]*\)-.*/\1/p' "$here/changelog")~dev$(git -C "$repo" rev-list --count HEAD)"
fi
work=$(mktemp -d)
chmod 755 "$work"   # read by the build user of the container
trap 'rm -rf "$work"' EXIT
git -C "$repo" archive --format=tar.gz --prefix="mekatronik-$upstream/" -o "$work/mekatronik_$upstream.orig.tar.gz" HEAD
tar -xzf "$work/mekatronik_$upstream.orig.tar.gz" -C "$work"
src="$work/mekatronik-$upstream"
mkdir "$src/debian"
cp -r "$here"/. "$src/debian/"
rm -rf "$src/debian"/{build.sh,out,.gitignore}
sed -i "1s/(.*)/($upstream-1)/" "$src/debian/changelog"
chmod -R a+rX "$work"
out="$here/out/${image//:/-}"
mkdir -p "$out"
podman run --rm -v "$work:/in:ro,Z" -v "$out:/out:Z" "docker.io/library/$image" bash -c '
  set -e
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq && apt-get install -y -qq build-essential >/dev/null
  useradd -m builder    # the tests of the authorisation need a user that is not root
  cp -r /in /home/builder/build && chown -R builder /home/builder/build
  cd /home/builder/build/mekatronik-*/
  apt-get build-dep -y -qq ./ >/dev/null
  su builder -c "dpkg-buildpackage -us -uc -b"
  rm -f /out/*.deb
  cp ../*.deb /out/'
podman run --rm -v "$out:/out:ro,Z" "docker.io/library/$image" bash -c '
  set -e
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq && apt-get install -y -qq /out/*.deb lintian >/dev/null
  echo "== installed: $(dpkg-query -W -f "\${Package} \${Version}\n" "mekatronik*" | tr "\n" " ")"
  echo "== user: $(getent passwd mekatronik)"
  mekatronik --help >/dev/null && echo "== mekatronik --help: ok"
  python3 -c "import mekatronik.gui.main, mekatronik.agent.main, mekatronik.service.main" && echo "== imports: ok"
  echo "== lintian"; lintian --no-tag-display-limit /out/*.deb || true'
ls -1 "$out"
