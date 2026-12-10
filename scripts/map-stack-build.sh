#!/bin/sh
# Rebuild in an isolated temporary directory; no repository node_modules/cache.
set -eu
project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
build_dir=$(mktemp -d /tmp/atlasiq-map-rebuild.XXXXXX)
trap 'rm -rf "$build_dir"' EXIT INT TERM
cp "$project_root/scripts/map-stack-package.json" "$build_dir/package.json"
cp "$project_root/scripts/map-stack-package-lock.json" "$build_dir/package-lock.json"
cp "$project_root/scripts/map-stack-entry.mjs" "$build_dir/entry.mjs"
npm ci --prefix "$build_dir" --cache "$build_dir/cache" --ignore-scripts --no-audit --no-fund --legacy-peer-deps
node "$build_dir/node_modules/esbuild/bin/esbuild" "$build_dir/entry.mjs" --bundle --format=esm --minify --target=es2022 --external:maplibre-gl --outfile="$build_dir/deck-gl9.4.2.mjs" --metafile="$build_dir/metafile.json"
# This adapter currently has no runtime MapLibre import. Fail if that changes:
# never emit a bare browser import or silently duplicate the renderer.
if rg 'from["\x27]maplibre-gl' "$build_dir/deck-gl9.4.2.mjs"; then
  echo 'Unexpected renderer runtime import; review adapter integration first.' >&2
  exit 1
fi
cp "$build_dir/deck-gl9.4.2.mjs" "$project_root/corridor_lifeline/dashboard_assets/vendor/deck-gl9.4.2.mjs"
printf 'Rebuilt deck.gl overlay. Regenerate dependency/license records when updating versions.\n'
