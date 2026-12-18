#!/system/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
MODDIR=${MODDIR:-$(cd "$DIR/.." && pwd)}
STATE=/data/adb/rezhale_toolbox/state
UNINSTALLING="$STATE/uninstalling"

[ ! -e "$UNINSTALLING" ] || exit 0
_i=0
while [ "$(getprop sys.boot_completed 2>/dev/null)" != 1 ] && [ "$_i" -lt 180 ]; do
  [ ! -e "$UNINSTALLING" ] || exit 0
  [ -f "$MODDIR/disable" ] && exit 0
  sleep 1
  _i=$((_i + 1))
done
[ ! -e "$UNINSTALLING" ] || exit 0
[ -f "$MODDIR/disable" ] && exit 0
exec sh "$DIR/xjdaemon.sh"
