#!/bin/sh

set -eu

: "${ANDROID_NDK_HOME:?Set ANDROID_NDK_HOME to an installed Android NDK}"
case "$(uname -m)" in
  aarch64|arm64) _host=linux-arm64 ;;
  x86_64|amd64) _host=linux-x86_64 ;;
  *) printf 'Unsupported build host: %s\n' "$(uname -m)" >&2; exit 2 ;;
esac

_cargo_home=${CARGO_HOME:-"$HOME/.cargo"}
PATH="$_cargo_home/bin:$PATH"
export PATH
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/$_host/bin/aarch64-linux-android29-clang"

cd "$(dirname "$0")"
cargo fetch --locked
cargo build --locked --offline --release --target aarch64-linux-android
install -m 0755 "${CARGO_TARGET_DIR:-target}/aarch64-linux-android/release/FreePPS" ../../../bin/freepps
