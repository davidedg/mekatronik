#!/bin/bash
# Test build of the RPMs from the HEAD of this repository (uncommitted changes are left out), in a clean
# Fedora container (podman), tests included; then installed in another clean container as a check.
# Version: the spec's, followed by "~dev" and the number of commits (older than the release for rpm);
# with --release the spec's alone, for the commit of the tag (packaging/release-check.sh).
#   packaging/fedora/build.sh [--release] [RELEASE]     RELEASE: 44, 45, rawhide... (default: latest)
#   ->  packaging/fedora/out/fcRELEASE/*.rpm (and the source RPM)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
mode=dev
[ "${1:-}" != --release ] || { mode=release; shift; }
release=${1:-latest}
image=registry.fedoraproject.org/fedora:$release
if [ $mode = release ]; then
  version=$("$repo/packaging/release-check.sh")
else
  [ -z "$(git -C "$repo" status --porcelain)" ] || echo "note: uncommitted changes are not in the build" >&2
  version="$(sed -n 's/^Version: *//p' "$here/mekatronik.spec")~dev$(git -C "$repo" rev-list --count HEAD)"
fi
work=$(mktemp -d)
chmod 755 "$work"   # read by the build user of the container
trap 'rm -rf "$work"' EXIT
git -C "$repo" archive --format=tar.gz --prefix="mekatronik-$version/" -o "$work/mekatronik-$version.tar.gz" HEAD
sed "s/^Version: .*/Version:        $version/" "$here/mekatronik.spec" > "$work/mekatronik.spec"
cp "$here/mekatronik.rpmlintrc" "$work/rpmlintrc"
[ $mode = release ] || echo 'addFilter("incoherent-version-in-changelog")   # X~devN, changelog X' >> "$work/rpmlintrc"
out="$here/out/fc$release"
mkdir -p "$out"
podman run --rm -v "$work:/in:ro,Z" -v "$out:/out:Z" "$image" bash -c '
  set -e
  dnf -q -y install rpm-build dnf-plugins-core >/dev/null
  useradd -m builder    # as mock and Copr: the tests of the authorisation need a user that is not root
  b() { su builder -c "rpmbuild --define \"_topdir /home/builder/rpmbuild\" --define \"_sourcedir /in\" $*"; }
  srpms=/home/builder/rpmbuild/SRPMS
  b -bs /in/mekatronik.spec >/dev/null
  dnf -q -y builddep $srpms/*.src.rpm >/dev/null
  for i in 1 2 3 4 5; do    # the build requirements generated from pyproject.toml
    b -br /in/mekatronik.spec >/dev/null 2>&1 && break || [ $? -eq 11 ]
    dnf -q -y builddep $srpms/*.buildreqs.nosrc.rpm >/dev/null
    rm -f $srpms/*.buildreqs.nosrc.rpm
  done
  b -ba /in/mekatronik.spec
  rm -f /out/*.rpm
  cp /home/builder/rpmbuild/RPMS/noarch/*.rpm $srpms/mekatronik-*.src.rpm /out/'
podman run --rm -v "$out:/out:ro,Z" -v "$work/rpmlintrc:/rpmlintrc:ro,Z" "$image" bash -c '
  set -e
  dnf -q -y install /out/*.noarch.rpm rpmlint >/dev/null
  echo "== installed: $(rpm -qa "mekatronik*" | sort | tr "\n" " ")"
  echo "== user: $(getent passwd mekatronik)"
  mekatronik --help >/dev/null && echo "== mekatronik --help: ok"
  python3 -c "import mekatronik.gui.main, mekatronik.agent.main, mekatronik.service.main" && echo "== imports: ok"
  echo "== rpmlint"; rpmlint -r /rpmlintrc /out/*.rpm || true'
ls -1 "$out"
