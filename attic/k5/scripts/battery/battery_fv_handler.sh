#!/system/bin/sh

MODDIR=${MODDIR:-/data/adb/modules/rezhale_toolbox/core}
BTLOG="$MODDIR/log/battery.log"
FV=/sys/class/xm_power/charger/smart_charge/smart_fv
v=$(cat "$FV" 2>/dev/null)
if [ -n "$v" ] && [ "$v" != "0" ]; then
  echo 0 > "$FV" 2>/dev/null
  echo "$(date '+%F %T') fv_guard: [inotify] $v -> 0" >> "$BTLOG"
fi
