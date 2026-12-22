#!/system/bin/sh

SELF_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
case "$SELF_DIR" in */scripts/battery) MODDIR="${SELF_DIR%/scripts/battery}" ;; *) MODDIR="$SELF_DIR" ;; esac
. "$MODDIR/lib/battery.sh"

BAT=/sys/class/power_supply/battery
_nodes=$(direct_current_nodes)
_node=$(echo "$_nodes" | head -n 1)
_node_ok=0
for _candidate in $_nodes; do
  [ -e "$_candidate" ] || continue
  [ -w "$_candidate" ] && _node_ok=1
done
_v=$(read_voltage_uv)
_target=$(target_current_ma "$_v")
_ma_raw=$(cat "$BAT/current_now" 2>/dev/null)
_soc=$(cat "$BAT/capacity" 2>/dev/null)
_st=$(cat "$BAT/status" 2>/dev/null)
_tmp=$(cat "$BAT/temp" 2>/dev/null)
_cfull=$(cat "$BAT/charge_full" 2>/dev/null)
_cdes=$(cat "$BAT/charge_full_design" 2>/dev/null)
_health=$(cat "$BAT/health" 2>/dev/null)
_cycle=$(cat /sys/class/xm_power/fg_master/cyclecount 2>/dev/null)
[ -z "$_cycle" ] && _cycle=$(cat "$BAT/cycle_count" 2>/dev/null)

case "$_cfull" in ''|*[!0-9]*) _cfull_mah="" ;; *) _cfull_mah=$(awk -v x="$_cfull" 'BEGIN{printf "%d", x/1000}') ;; esac
case "$_cdes"  in ''|*[!0-9]*) _cdes_mah=""  ;; *) _cdes_mah=$(awk -v x="$_cdes" 'BEGIN{printf "%d", x/1000}') ;; esac
case "$_cycle" in ''|*[!0-9]*) _cycle="" ;; esac

case "$_ma_raw" in
  ''|*[!0-9-]*) _ma="" ;;
  *) _ma=$(awk -v r="$_ma_raw" 'BEGIN { printf "%d", r / 1000 }') ;;
esac
case "$_soc" in ''|*[!0-9]*) _soc="" ;; esac
if [ -n "$_ma" ] && [ -n "$_v" ]; then
  _ma_abs=${_ma#-}
  _battery_power_w=$(awk -v i="$_ma_abs" -v v="$_v" 'BEGIN { printf "%.1f", i * v / 1000000000 }')
else
  _ma_abs=""
  _battery_power_w=""
fi

echo "power_w=$(power_now)"
if [ -n "$_nodes" ]; then echo "direct_control=1"; else echo "direct_control=0"; fi
echo "direct_nodes=$(echo "$_nodes" | tr '\n' ',' | sed 's/,$//')"
echo "voltage_uv=${_v}"
echo "target_ma=${_target}"
echo "current_node=${_node}"
echo "node_ok=$_node_ok"
echo "battery_current_ma=${_ma}"
echo "battery_current_abs_ma=${_ma_abs}"
echo "battery_power_w=${_battery_power_w}"
echo "soc=${_soc}"
echo "status=${_st}"
echo "temp_c=${_tmp}"
echo "charge_full_mah=${_cfull_mah}"
echo "charge_design_mah=${_cdes_mah}"
echo "health=${_health}"
echo "cycle=${_cycle}"
echo "unlock=$(cfg_get unlock 1)"
echo "cloud_guard=$(cfg_get cloud_guard 1)"
echo "fv_guard=$(cfg_get fv_guard 1)"
echo "pss_disable=$(cfg_get pss_disable 1)"
_cgpid=$(cat "$MODDIR/state/cg.pid" 2>/dev/null)
case "$_cgpid" in ''|*[!0-9]*) _cgalive=0 ;; *)
  if kill -0 "$_cgpid" 2>/dev/null; then _cgalive=1; else _cgalive=0; fi ;;
esac
echo "charge_guard_alive=$_cgalive"
echo "watchdog_alive=$(timeout 5 pgrep -f "$MODDIR/scripts/battery/battery_watchdog\.sh" 2>/dev/null | head -n1)"
echo "baa_state=$(baa_state)"
echo "thermal_remove=$(cat /sys/class/xm_power/charger/charger_thermal/wired_thermal_remove 2>/dev/null)"
echo "ctrl_limit=$(cat /sys/class/xm_power/charger/charger_thermal/wired_ctrl_limit 2>/dev/null)"
_tgc=$(cat $BAT/temp 2>/dev/null); case "$_tgc" in ''|*[!0-9]*) _tgc=0 ;; esac
_tgb=$(cat /sys/class/xm_power/charger/smart_charge/board_temp 2>/dev/null); case "$_tgb" in ''|*[!0-9]*) _tgb=0 ;; esac
echo "thermal_temp=$_tgc"
echo "thermal_temp_board=$_tgb"
echo "freepps=$(cfg_get freepps 0)"
_freepps_runtime=unavailable
_freepps_value=
_freepps_extra=
if {
  IFS= read -r _freepps_value || [ -n "$_freepps_value" ]
  _freepps_read_status=$?
  IFS= read -r _freepps_extra
  _freepps_extra_status=$?
  [ "$_freepps_read_status" -eq 0 ] && [ "$_freepps_extra_status" -ne 0 ] && [ -z "$_freepps_extra" ]
} 2>/dev/null < /data/adb/modules/freepps/free; then
  case "$_freepps_value" in 0|1) _freepps_runtime=$_freepps_value ;; esac
fi
echo "freepps_runtime=$_freepps_runtime"
echo "fast_w=$FAST_W"
echo "mid_w=$MID_W"
echo "slow_w=$SLOW_W"
echo "dev_code=$DEV_CODE"
echo "dev_name=$DEV_NAME"
echo "cycle_fake=$(cfg_get cycle_fake '')"

echo "dev_maxw=$DEV_MAXW"
echo "version=$(grep '^version=' "$MODDIR/module.prop" 2>/dev/null | head -n1 | cut -d= -f2)"
