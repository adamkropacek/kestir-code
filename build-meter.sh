#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ -z "${DEVELOPER_DIR:-}" && -x /Library/Developer/CommandLineTools/usr/bin/swiftc ]]; then
    export DEVELOPER_DIR=/Library/Developer/CommandLineTools
fi
export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
command -v cargo >/dev/null || { echo 'Install Rust and Cargo to build the usage meter.' >&2; exit 1; }
export CARGO_TARGET_DIR="$PWD/.build/meter-build"
# Remove local source and Cargo registry paths from Rust panic messages.
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$HOME=/home/builder"$'\x1f'"--remap-path-prefix=$PWD=/src"
nice -n 15 cargo build --release --locked --manifest-path meter/Cargo.toml -j 1
install -m 700 "$CARGO_TARGET_DIR/release/usage-meter" .build/usage-meter
codesign --force -s - .build/usage-meter
