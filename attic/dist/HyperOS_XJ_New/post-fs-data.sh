#!/system/bin/sh
MODDIR=${0%/*}
DATA_DIR=/data/adb/rezhale_toolbox
if [ -e "$MODDIR/disable" ] || [ -e "$MODDIR/remove" ] || [ -e "$DATA_DIR/state/uninstalling" ]; then
    exit 0
fi
mkdir -p "$DATA_DIR/config" "$DATA_DIR/cache" "$DATA_DIR/state" "$DATA_DIR/log" \
         "$DATA_DIR/battery/state" "$DATA_DIR/backup" 2>/dev/null
[ -s "$DATA_DIR/config/settings.json" ] || cp -f "$MODDIR/default_settings.json" "$DATA_DIR/config/settings.json" 2>/dev/null
exit 0
