#!/bin/bash
# Builds client/ruffle/ : Ruffle 0.8.0 with fewer_objects.patch.
#
#     bash tools/ruffle/build.sh <an empty folder to work in>
#
# It needs git, Rust (rustup), Java, Node.js, wasm-bindgen 0.2.127 and wasm-opt, about 15 GB, and some 20 minutes.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=${1:?Where to work}

git clone --depth 1 --branch v0.8.0 https://github.com/ruffle-rs/ruffle "$work/ruffle"
cd "$work/ruffle"
git apply "$here/fewer_objects.patch"
rustup target add wasm32-unknown-unknown
rustup component add rust-src

cd web
npm ci --ignore-scripts
export CFG_RELEASE_CHANNEL=stable BUILD_WASM_MVP=true # the second one is for the browsers that are not recent
(cd packages/core && npm run build)
(cd packages/selfhosted && npm run build)

old="$here/../../client/ruffle"
rm -f "$old"/*.wasm
cp packages/selfhosted/dist/{ruffle.js,*.wasm,LICENSE_*} "$old/"
