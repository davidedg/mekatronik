#!/bin/bash
# For the release builds (build.sh --release): the working copy is clean and every place that names the
# version agrees; prints the version.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
p="$repo/packaging"
declare -A found=(
  [pyproject.toml]=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$repo/pyproject.toml" | head -1)
  [fedora/mekatronik.spec Version]=$(sed -n 's/^Version: *//p' "$p/fedora/mekatronik.spec")
  [fedora/mekatronik.spec %changelog]=$(sed -n '/^%changelog/{n;s/.* - \(.*\)-[^-]*$/\1/p}' "$p/fedora/mekatronik.spec")
  [arch/PKGBUILD]=$(sed -n 's/^pkgver=//p' "$p/arch/PKGBUILD")
  [debian/changelog]=$(sed -n '1s/^mekatronik (\([^-]*\)-.*/\1/p' "$p/debian/changelog")
  [metainfo <release>]=$(sed -n 's/.*<release version="\([^"]*\)".*/\1/p' "$repo"/linux/metainfo/*.metainfo.xml | head -1)
)
version=${found[fedora/mekatronik.spec Version]}
bad=
for k in "${!found[@]}"; do
  [ "${found[$k]}" = "$version" ] || { echo "version: $k says '${found[$k]}', the spec '$version'" >&2; bad=1; }
done
[ -z "$(git -C "$repo" status --porcelain)" ] || { echo "release build: commit the changes first" >&2; bad=1; }
[ -z "$bad" ] || exit 1
echo "$version"
