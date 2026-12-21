#!/bin/sh
set -e
module=$(cd "$(dirname "$0")/../module" && pwd)
work=$(mktemp -d) || exit 1
trap 'rm -rf "$work"' EXIT
MODPATH="$work/module"
mkdir -p "$MODPATH/lib" "$MODPATH/assets/dtbo"
printf 'image' > "$MODPATH/assets/dtbo/haotian.img"
sed 's|/dev/block/by-name/|$MODPATH/mock/|g' "$module/lib/battery.sh" > "$MODPATH/lib/battery.sh"
sed -n '/^BT_INSTALL=/,/^fi$/p' "$module/customize.sh" > "$work/prompt.sh"

getprop() {
  case "$1" in
    ro.product.device) echo haotian ;;
    ro.mi.os.version.name) echo OS4 ;;
    ro.boot.slot_suffix)
      if [ "$value" = error ]; then echo _a; return 1; fi
      printf '%s' "$value" ;;
  esac
}
print() { echo "$*"; }
frame_mid() { :; }
getevent() { printf '%s\n' "$event"; }
timeout() { shift; "$@"; }
date() {
  n=$(cat "$work/time")
  echo $((n + 1)) > "$work/time"
  echo "$n"
}

check() (
  set +e
  value=$1 event=$3
  echo 0 > "$work/time"
  . "$work/prompt.sh" > "$work/output"
  grep -q '是否刷入.*DTBO' "$work/output" || exit 1
  [ "$BT_DTBO_CHOICE" = "$4" ] || exit 1
  value=$2
  bt_persistent_root() { return 0; }
  bt_flash_dtbo() { echo "$2" > "$work/called"; }
  echo none > "$work/called"
  echo none > "$MODPATH/state/dtbo_choice"
  bt_dtbo_flow >> "$work/output" || exit 1
  [ "$(cat "$MODPATH/state/dtbo_choice")" = "$5" ] || exit 1
  [ "$(cat "$work/called")" = "${6:-none}" ] || exit 1
  echo "通过：[$1] → [$2] $3 $5"
)

up='KEY_VOLUMEUP DOWN'
for bad in '' _c __b 'a b' error; do
  check "$bad" "$bad" "$up" flash unknown_slot
done
check _a _b "$up" flash unknown_slot
check '' _a "$up" flash unknown_slot
check _b '' "$up" flash unknown_slot
check _a a "$up" flash flashed a
check b _b "$up" flash flashed b
check _a _a 'KEY_VOLUMEDOWN DOWN' skip later
check _a _a 'KEY_VOLUMEUP UP' skip later
check _b _b '' skip later
