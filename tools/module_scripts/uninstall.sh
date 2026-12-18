#!/system/bin/sh
# uninstall.sh — 卸载前先让 K5 恢复原状，再移除 App。
MODDIR=${0%/*}
[ -f "$MODDIR/core/stop.sh" ] && sh "$MODDIR/core/stop.sh" restore >>"$MODDIR/core/log/uninstall.log" 2>&1
pm uninstall com.hyperos.xj >/dev/null 2>&1
exit 0
