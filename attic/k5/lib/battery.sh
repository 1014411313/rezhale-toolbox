MODDIR="${MODPATH:-${MODDIR:-/data/adb/modules/rezhale_toolbox/core}}"
BTCONF="$MODDIR/config/battery.conf"
BTLOG="$MODDIR/log/battery.log"
BTSTATE="$MODDIR/state"
mkdir -p "$MODDIR/config" "$MODDIR/log" "$MODDIR/state" 2>/dev/null
[ -f "$MODDIR/lib/common.sh" ] && . "$MODDIR/lib/common.sh"

DEV_CODE=$(grep -E '^dev_code=' "$BTCONF" 2>/dev/null | tail -n 1 | cut -d= -f2-)
case "$DEV_CODE" in
  xuanyuan) DEV_NAME="小米15 Ultra" ;;
  dada)     DEV_NAME="小米15" ;;
  haotian)  DEV_NAME="小米15 Pro" ;;
  nezha)    DEV_NAME="小米17 Ultra" ;;
  myron)    DEV_NAME="Redmi K90 Pro Max" ;;
  annibale) DEV_NAME="Redmi K90" ;;
  bixi) DEV_NAME="小米 MIX Flip2" ;;
  onyx) DEV_NAME="Redmi Turbo 4 Pro" ;;
  popsicle) DEV_NAME="小米17 Pro Max" ;;
  miro)     DEV_NAME="Redmi K80 Pro" ;;
  songyuan) DEV_NAME="Redmi K100 Pro Max" ;;
  warsaw)   DEV_NAME="Redmi K90 Ultra" ;;
  pudding) DEV_NAME="小米17" ;;
  pandora) DEV_NAME="小米17 Pro" ;;
  byron)    DEV_NAME="小米17 Max" ;;
  *)

    DEV_CODE=unsupported
    DEV_NAME="未知机型（未支持）"
    ;;
esac

if [ "$DEV_CODE" = "unsupported" ]; then
  IS_UNSUPPORTED=1
else
  IS_UNSUPPORTED=0
fi

case "$DEV_CODE" in
  myron|annibale|popsicle|songyuan|warsaw|pudding|pandora|byron) DEV_MAXW=100 ;;
  miro) DEV_MAXW=120 ;;
  bixi) DEV_MAXW=67 ;;
  unsupported) DEV_MAXW=0 ;;
  *) DEV_MAXW=90 ;;
esac

xbt_clean_stuck_tr() {
  _killed=0
  for _tp in $(pgrep -x tr 2>/dev/null); do
    [ -r "/proc/$_tp/stat" ] || continue
    _ppid=$(awk '{print $4}' "/proc/$_tp/stat" 2>/dev/null)
    _cpu=$(awk '{print $14+$15}' "/proc/$_tp/stat" 2>/dev/null)
    case "$_ppid$_cpu" in ''|*[!0-9]*) continue ;; esac
    if [ "$_ppid" = "1" ] && [ "$_cpu" -ge 600 ]; then
      kill -9 "$_tp" 2>/dev/null && _killed=$((_killed + 1))
    fi
  done
  [ "$_killed" -gt 0 ] && log "xbt: 清理卡死 tr $_killed 个（孤儿+CPU>=600s）"
  return 0
}

case "$DEV_CODE" in
  xuanyuan) DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=8000  ; DEF_THERMAL_CEIL=580 ;;
  haotian)  DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=8000  ; DEF_THERMAL_CEIL=580 ;;
  dada)     DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=12000 ; DEF_THERMAL_CEIL=580 ;;
  nezha)    DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=8000  ; DEF_THERMAL_CEIL=580 ;;
  myron)    DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9000  ; DEF_THERMAL_CEIL=580 ;;
  annibale) DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9000  ; DEF_THERMAL_CEIL=580 ;;
  bixi)     DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=6500  ; DEF_THERMAL_CEIL=580 ;;
  onyx)     DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=8000  ; DEF_THERMAL_CEIL=580 ;;
  popsicle) DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9000  ; DEF_THERMAL_CEIL=580 ;;
  miro)     DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=10250 ; DEF_THERMAL_CEIL=580 ;;
  songyuan) DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9200  ; DEF_THERMAL_CEIL=580 ;;
  warsaw)   DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9000  ; DEF_THERMAL_CEIL=580 ;;
  pudding)  DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9200  ; DEF_THERMAL_CEIL=580 ;;
  pandora)  DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9000  ; DEF_THERMAL_CEIL=580 ;;
  byron)    DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=9200  ; DEF_THERMAL_CEIL=580 ;;
  unsupported) DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=6800 ; DEF_THERMAL_CEIL=580 ;;
  *)        DEF_MID_CTRL=4; DEF_SLOW_CTRL=14; DEF_MID_W=25; DEF_SLOW_W=10; DEF_MAX_MA=6800  ; DEF_THERMAL_CEIL=580 ;;
esac

DEF_FAST_W=40
BAA_SRC=$MODDIR/state/baa/payload_BAA_config_$DEV_CODE.json
BAA_STOCK=$MODDIR/state/baa/stock_BAA_config_$DEV_CODE.json
BAA_TGT=/odm/etc/charger/BAA_config_$DEV_CODE.json
BAA_LABEL=u:object_r:batteryantiaging_cfg_file:s0
FV_NODE=/sys/class/xm_power/charger/smart_charge/smart_fv
PSS=com.miui.securitycenter/com.miui.powercenter.provider.PowerSaveService

log() { echo "$(date '+%F %T') $*" >> "$BTLOG"; }
hash_of() { sha256sum "$1" 2>/dev/null | awk '{print $1}'; }

XBT_TIMEOUT=""
if command -v timeout >/dev/null 2>&1; then
  XBT_TIMEOUT="timeout"
elif [ -x /data/adb/ksu/bin/busybox ]; then
  XBT_TIMEOUT="/data/adb/ksu/bin/busybox timeout"
elif [ -x /data/adb/magisk/busybox ]; then
  XBT_TIMEOUT="/data/adb/magisk/busybox timeout"
elif command -v busybox >/dev/null 2>&1; then
  XBT_TIMEOUT="busybox timeout"
fi

_xbt_run() {

  _secs="$1"; shift
  if [ -n "$XBT_TIMEOUT" ]; then
    $XBT_TIMEOUT "$_secs" "$@"
  else
    "$@"
  fi
}

if [ -z "$XBT_TIMEOUT" ]; then
  timeout() { shift; "$@"; }
fi

xbt_pids() {
  _pat="$1"
  for _p in /proc/[0-9]*; do
    _pid=${_p#/proc/}
    [ "$_pid" = "$$" ] && continue
    _cmd=$(_xbt_run 1 cat "$_p/cmdline" 2>/dev/null | tr '\0' ' ')
    case "$_cmd" in *"$MODDIR/"*) ;; *) continue ;; esac
    printf '%s' "$_cmd" | grep -Eq "$_pat" && printf '%s\n' "$_pid"
  done
}
xbt_kill() {

  for _k in $(xbt_pids "$1" "$2"); do kill -9 "$_k" 2>/dev/null; done
}

CYCLE_NODE=/sys/class/xm_power/fg_master/cyclecount
CYCLE_NODE2=/sys/class/power_supply/battery/cycle_count
CYCLE_REAL_NODE=/sys/class/xm_power/fg_master/qmax_cyclecount
CYCLE_REAL_FILE=$MODDIR/state/last_real_cycle.txt

cycle_real_read() {
  _r=$(cat "$CYCLE_REAL_NODE" 2>/dev/null)
  case "$_r" in ''|*[!0-9]*) _r="" ;; esac
  if [ -z "$_r" ]; then
    _r=$(cat "$CYCLE_NODE" 2>/dev/null)
    case "$_r" in ''|*[!0-9]*) _r="" ;; esac
  fi
  echo "$_r"
}

cycle_real_capture() {
  _cur=$(cycle_real_read)
  [ -n "$_cur" ] || return 1
  _cf=$(cfg_get cycle_fake "")
  _old=$(cat "$CYCLE_REAL_FILE" 2>/dev/null)
  case "$_old" in ''|*[!0-9]*) _old="" ;; esac
  if [ -z "$_old" ]; then
    mkdir -p $MODDIR/state 2>/dev/null
    echo "$_cur" > "$CYCLE_REAL_FILE" 2>/dev/null
    log "cycle: real value captured $_cur (was empty)"
    return 0
  fi
  if [ -z "$_cf" ]; then

    if [ "$_cur" -gt "$_old" ]; then
      echo "$_cur" > "$CYCLE_REAL_FILE" 2>/dev/null
      log "cycle: real value updated $_old -> $_cur (no disguise)"
    fi
  else

    if [ "$_old" = "$_cf" ] && [ "$_cur" != "$_cf" ]; then
      echo "$_cur" > "$CYCLE_REAL_FILE" 2>/dev/null
      log "cycle: last_real was polluted by fake ($_cf) -> corrected to $_cur"
    fi
  fi
  return 0
}

cfg_get() {
  _k="$1"; _d="$2"
  [ -f "$BTCONF" ] || { echo "$_d"; return; }
  _v=$(grep -E "^${_k}=" "$BTCONF" 2>/dev/null | tail -n 1 | cut -d= -f2-)
  if [ -n "$_v" ]; then echo "$_v"; else echo "$_d"; fi
}

bt_conf_starttime() {
  _stat=$(cat "/proc/$1/stat" 2>/dev/null) || { [ -d "/proc/$1" ] && return 2; return 1; }
  _stat=${_stat##*) }
  printf '%s\n' "$_stat" | awk '{ if (NF>=20 && $20 ~ /^[0-9]+$/) print $20; else exit 1 }'
}

bt_conf_owner_dead() (
  _owner="$1"
  _current_boot="$2"
  IFS='|' read -r _owner_boot _owner_pid _owner_start <<EOF
$_owner
EOF
  [ -n "$_owner_boot" ] || return 1
  case "$_owner_pid:$_owner_start" in *[!0-9:]*|:|:*|*:) return 1 ;; esac
  [ "$_owner_boot" = "$_current_boot" ] || return 0
  _actual=$(bt_conf_starttime "$_owner_pid")
  _rc=$?
  [ "$_rc" = "1" ] && return 0
  [ "$_rc" = "0" ] || return 1
  [ "$_actual" != "$_owner_start" ]
)

bt_conf_lock_release() {
  [ "$(cat "$1/owner" 2>/dev/null)" = "$2" ] || return 1
  rm -f "$1/owner" || return 1
  rmdir "$1" 2>/dev/null
}

cfg_set() {
  [ "$#" -eq 2 ] || return 1
  cfg_set_many "$1" "$2"
}

cfg_set_many() (
  [ "$#" -gt 0 ] && [ $(( $# % 2 )) -eq 0 ] || return 1
  _keys=""
  _expect_key=1
  for _arg do
    if [ "$_expect_key" = "1" ]; then
      case "$_arg" in ''|*[!A-Za-z0-9_]*) return 1 ;; esac
      case " $_keys " in *" $_arg "*) return 1 ;; esac
      _keys="$_keys $_arg"
      _expect_key=0
    else
      case "$_arg" in *'
'*) return 1 ;; esac
      _expect_key=1
    fi
  done
  mkdir -p "$(dirname "$BTCONF")" "$MODDIR/state" 2>/dev/null || return 1
  _lock="$BTCONF.lock"
  _boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null) || return 1
  case "$_boot" in ''|*[!A-Za-z0-9-]*) return 1 ;; esac
  _start=$(bt_conf_starttime "$$") || return 1
  _owner="$_boot|$$|$_start"
  _i=0
  while ! mkdir "$_lock" 2>/dev/null; do
    _previous=$(cat "$_lock/owner" 2>/dev/null)
    if bt_conf_owner_dead "$_previous" "$_boot" && mkdir "$_lock.recovery" 2>/dev/null; then
      _latest=$(cat "$_lock/owner" 2>/dev/null)
      if [ "$_previous" = "$_latest" ] && bt_conf_owner_dead "$_latest" "$_boot"; then
        _stale="$_lock.stale.$$"
        if mv "$_lock" "$_stale" 2>/dev/null; then
          rm -f "$_stale/owner"
          rmdir "$_stale" 2>/dev/null
        fi
      fi
      rmdir "$_lock.recovery" 2>/dev/null || return 1
    fi
    _i=$((_i + 1))
    [ "$_i" -lt 10 ] || { log "cfg_set: 配置锁等待超时"; return 1; }
    sleep 1
  done
  printf '%s\n' "$_owner" > "$_lock/owner" || { rmdir "$_lock" 2>/dev/null; return 1; }
  _tmp="$BTCONF.tmp.$$"
  trap 'rm -f "$_tmp"; bt_conf_lock_release "$_lock" "$_owner"' EXIT
  trap 'exit 1' HUP INT TERM
  if [ -e "$BTCONF" ]; then
    [ -f "$BTCONF" ] && [ -r "$BTCONF" ] || return 1
    awk -v keys="$_keys" 'BEGIN { n=split(keys,a," "); for(i=1;i<=n;i++) drop[a[i]]=1 }
      { key=$0; sub(/=.*/, "", key); if (!(key in drop)) print }' "$BTCONF" > "$_tmp" 2>/dev/null || return 1
  else
    : > "$_tmp" || return 1
  fi
  while [ "$#" -gt 0 ]; do
    printf '%s=%s\n' "$1" "$2" >> "$_tmp" 2>/dev/null || return 1
    shift 2
  done
  mv -f "$_tmp" "$BTCONF" 2>/dev/null || return 1
  bt_conf_lock_release "$_lock" "$_owner" || { log "cfg_set: 配置已写入但释放锁失败"; return 1; }
  trap - EXIT HUP INT TERM
  return 0
)

MID_CTRL=$(cfg_get mid_ctrl "$DEF_MID_CTRL")
SLOW_CTRL=$(cfg_get slow_ctrl "$DEF_SLOW_CTRL")
FAST_W=$(cfg_get fast_w "$DEF_FAST_W")
MID_W=$(cfg_get mid_w "$DEF_MID_W")
SLOW_W=$(cfg_get slow_w "$DEF_SLOW_W")

MAX_MA=$(cfg_get max_ma "$DEF_MAX_MA")

case "$MAX_MA" in
  ''|*[!0-9]*) MAX_MA="$DEF_MAX_MA" ;;
esac
[ "$MAX_MA" -gt 0 ] 2>/dev/null || MAX_MA="$DEF_MAX_MA"

DEF_THERMAL_CEIL=${DEF_THERMAL_CEIL:-580}

DT_CEIL_PATHS="/proc/device-tree/soc/mca_strategy_quick_charge/temp_para1
/proc/device-tree/soc/mca_quick_charge_batt_para_gbl/temp_para1
/proc/device-tree/soc/mca_strategy_quick_wireless_class/temp_para1
/proc/device-tree/soc/mca_quick_wireless_batt_para_gbl/temp_para1"
detect_dt_thermal_ceil() {
  _f=""
  for _c in $DT_CEIL_PATHS; do
    [ -r "$_c" ] && { _f="$_c"; break; }
  done
  [ -n "$_f" ] || return 1
  _up=$(tr '\0' '\n' < "$_f" 2>/dev/null | awk '
    NF { a[++n]=$0 }
    END {
      cut=""
      for (i=2; i<=n-1; i++) {
        if (a[i]=="65535" && a[i+1]=="0") {
          if (a[i-1] ~ /^[0-9]+$/ && a[i-1]+0 > 0 && a[i-1]+0 < 200) cut=a[i-1]
        }
      }
      if (cut != "") printf "%d", (cut-1)*10
    }' 2>/dev/null)
  case "$_up" in ''|*[!0-9]*) return 1 ;; esac

  [ "$_up" -ge 400 ] 2>/dev/null && [ "$_up" -le 750 ] 2>/dev/null || return 1
  echo "$_up"
  return 0
}

THERMAL_CEIL=$(cfg_get thermal_ceil "$DEF_THERMAL_CEIL")
case "$THERMAL_CEIL" in
  ''|*[!0-9]*) THERMAL_CEIL="$DEF_THERMAL_CEIL" ;;
esac
[ "$THERMAL_CEIL" -gt 0 ] 2>/dev/null || THERMAL_CEIL="$DEF_THERMAL_CEIL"

if [ -z "$(grep -E '^thermal_ceil=' "$BTCONF" 2>/dev/null | tail -n 1 | cut -d= -f2-)" ]; then
  _dtc=$(detect_dt_thermal_ceil 2>/dev/null)
  case "$_dtc" in
    ''|*[!0-9]*) : ;;
    *)
      if [ "$_dtc" -ge 400 ] 2>/dev/null && [ "$_dtc" -le 750 ] 2>/dev/null; then
        THERMAL_CEIL="$_dtc"
      fi
      ;;
  esac
  unset _dtc
fi

THERMAL_HYST=${THERMAL_HYST:-30}
case "$THERMAL_HYST" in ''|*[!0-9]*) THERMAL_HYST=30 ;; esac
[ "$THERMAL_HYST" -ge 0 ] 2>/dev/null || THERMAL_HYST=30
[ "$THERMAL_HYST" -gt 200 ] 2>/dev/null && THERMAL_HYST=200
THERMAL_GATE_FILE=$MODDIR/state/thermal_gate

POWER_MECH=$(cfg_get power_mech curr)

slot_letter() {
  _s=$(getprop ro.boot.slot_suffix)
  echo "${_s#_}"
}

baa_state() {

  _s=$(hash_of "$BAA_SRC"); _t=$(hash_of "$BAA_TGT")
  _l=$(stat -c '%C' "$BAA_TGT" 2>/dev/null)
  _sl=$(stat -c '%C' "$BAA_SRC" 2>/dev/null)

  if [ -n "$_s" ] && [ "$_s" = "$_t" ] && [ -n "$_l" ] &&
     { [ "$_l" = "$_sl" ] || [ "$_l" = "$BAA_LABEL" ]; }; then
    echo "active"
  else
    echo "inactive"
  fi
}

baa_state_cn() {
  _bs=$(baa_state)
  case "$_bs" in skipped) echo "跳过(系统BAA为空)" ;; *) echo "$_bs" ;; esac
}

pss_state() {
  _d=$(dumpsys package com.miui.securitycenter 2>/dev/null) || { echo unknown; return 1; }
  [ -n "$_d" ] || { echo unknown; return 1; }
  _seg=$(echo "$_d" | sed -n '/disabledComponents:/,/enabledComponents:/p')
  case "$_seg" in
    *PowerSaveService*) echo "disabled" ;;
    *) echo "enabled" ;;
  esac
}

pss_guard_tick() {
  [ "$(cfg_get pss_disable 1)" = "1" ] || return 0
  _low=$(cfg_get pss_low_soc 0)
  case "$_low" in ''|*[!0-9]*) return 0 ;; esac
  [ "$_low" -gt 0 ] 2>/dev/null || return 0
  _hys=$(cfg_get pss_low_hyst 5)
  case "$_hys" in ''|*[!0-9]*) _hys=5 ;; esac
  _soc=$(cat /sys/class/power_supply/battery/capacity 2>/dev/null)
  case "$_soc" in ''|*[!0-9]*) return 0 ;; esac
  _pd=$(cat "$MODDIR/state/pss_dynamic" 2>/dev/null)
  if [ "$_soc" -le "$_low" ]; then

    [ "$_pd" = "disabled" ] && return 0
    pm disable "$PSS" >/dev/null 2>&1
    echo 1 > "$MODDIR/state/pss_disabled_by_module" 2>/dev/null
    echo disabled > "$MODDIR/state/pss_dynamic" 2>/dev/null
    log "pss_dynamic: SOC=${_soc}% <= ${_low}% → PSS 禁用（防低电量锁容）"
  elif [ "$_soc" -ge "$((_low + _hys))" ]; then

    [ "$_pd" = "enabled" ] && return 0
    pm enable "$PSS" >/dev/null 2>&1
    rm -f "$MODDIR/state/pss_disabled_by_module" 2>/dev/null
    echo enabled > "$MODDIR/state/pss_dynamic" 2>/dev/null
    log "pss_dynamic: SOC=${_soc}% >= $((_low + _hys))% → PSS 启用（恢复电池健康度显示）"
  fi
  return 0
}

PW_TABLE="inf fast mid slow"

normalize_power() {
  case "$1" in
    inf|∞|unlimited|0) echo inf; return ;;
    fast|boost|40) echo fast; return ;;
    mid|std|limit|medium) echo mid; return ;;
    slow|eco) echo slow; return ;;
  esac
  case "$1" in
    ''|*[!0-9]*) echo inf; return ;;
  esac
  if [ "$1" -ge 30 ] 2>/dev/null; then echo fast
  elif [ "$1" -ge 20 ] 2>/dev/null; then echo mid
  else echo slow; fi
}

power_now() { normalize_power "$(cfg_get power_limit inf)"; }

power_label() {
  case "$(power_now)" in
    inf) echo "${DEV_MAXW}W MAX" ;;
    fast) echo "${FAST_W:-40}W MAX" ;;
    mid) echo "${MID_W:-25}W MAX" ;;
    slow) echo "${SLOW_W:-10}W MAX" ;;
    *) echo "$(power_now)" ;;
  esac
}

power_hint() {
  case "$(power_now)" in
    inf) echo "全速，随电量约 20~48W" ;;
    fast) echo "单电流模式，约 ${FAST_W:-40}W" ;;
    mid) echo "单电流模式，约 ${MID_W:-25}W" ;;
    slow) echo "单电流模式，约 ${SLOW_W:-10}W" ;;
    *) echo "" ;;
  esac
}

DIRECT_WIRED=/sys/class/xm_power/charger/charger_thermal/wired_chg_curr
DIRECT_WIRED2=/sys/class/xm_power/charger/charger_thermal/wired_chg_curr2
DIRECT_WIRELESS=/sys/class/xm_power/charger/charger_thermal/wireless_chg_curr
DIRECT_WIRED_CTRL=/sys/class/xm_power/charger/charger_thermal/wired_ctrl_limit
DIRECT_WIRELESS_CTRL=/sys/class/xm_power/charger/charger_thermal/wireless_ctrl_limit
DIRECT_WIRELESS_MAG_CTRL=/sys/class/xm_power/charger/charger_thermal/wireless_mag_ctrl_limit
DIRECT_WIRED_THERMAL_REMOVE=/sys/class/xm_power/charger/charger_thermal/wired_thermal_remove
DIRECT_WIRELESS_THERMAL_REMOVE=/sys/class/xm_power/charger/charger_thermal/wireless_thermal_remove

direct_current_nodes() {
  _out=0
  for _p in "$DIRECT_WIRED" "$DIRECT_WIRED2" "$DIRECT_WIRELESS"; do
    [ -e "$_p" ] || continue
    if [ -w "$_p" ]; then echo "$_p"; _out=1; fi
  done

  [ "$_out" = "1" ] && return 0

  for _p in \
    /sys/class/power_supply/main/constant_charge_current_max \
    /sys/class/power_supply/battery/constant_charge_current_max \
    /sys/class/power_supply/battery/constant_charge_current
  do
    [ -e "$_p" ] && echo "$_p"
  done
}

current_node() {
  direct_current_nodes | head -n 1
}

direct_set_current_ma() {
  _value="$1"
  _th="${2:-}"
  _lv="${3:-}"
  case "$_value" in ''|*[!0-9]*) return 1 ;; esac
  case "$_th" in 0|1) ;; *) _th=$(thermal_target) ;; esac

  if [ -z "$_lv" ]; then
    if [ "$_th" = "0" ]; then
      _lv=$(power_ctrl_level "$(power_now)")
    else
      _lv=0
    fi
  fi
  case "$_lv" in ''|*[!0-9]*) _lv=0 ;; esac

  _ok=0
  for _p in $(direct_current_nodes); do
    [ -n "$_p" ] || continue
    case "$_p" in
      *wireless*) _raw=$_value ;;
      *)          _raw=$((_value * 1000)) ;;
    esac
    chmod 664 "$_p" 2>/dev/null
    if echo "$_raw" > "$_p" 2>>"$BTLOG"; then
      _ok=1
    else
      log "direct: write failed node=$_p value=${_raw}"
    fi
  done
  [ "$_ok" = "1" ] || return 1

  _ctrl_ok=0
  for _p in $(direct_limit_nodes); do
    [ -e "$_p" ] || continue
    chmod 664 "$_p" 2>/dev/null
    if echo "$_lv" > "$_p" 2>>"$BTLOG"; then
      _ctrl_ok=1
    else
      log "direct: ctrl write failed node=$_p value=$_lv"
    fi
  done

  for _p in $(direct_thermal_remove_nodes); do
    [ -e "$_p" ] || continue
    chmod 664 "$_p" 2>/dev/null
    echo "$_th" > "$_p" 2>>"$BTLOG" || _ctrl_ok=0
  done

  direct_record_applied "$_value"

  if [ -n "$(direct_control_nodes)" ]; then
    [ "$_ctrl_ok" = "1" ]
  else
    true
  fi
}

direct_control_nodes() {
  direct_limit_nodes
  direct_thermal_remove_nodes
}

direct_limit_nodes() {
  for _p in \
    "$DIRECT_WIRED_CTRL" \
    "$DIRECT_WIRELESS_CTRL" \
    "$DIRECT_WIRELESS_MAG_CTRL"
  do
    [ -e "$_p" ] && echo "$_p"
  done
}

direct_thermal_remove_nodes() {
  for _p in "$DIRECT_WIRED_THERMAL_REMOVE" "$DIRECT_WIRELESS_THERMAL_REMOVE"; do
    [ -e "$_p" ] && echo "$_p"
  done
}

thermal_target() {
  _t=$(cat /sys/class/power_supply/battery/temp 2>/dev/null)
  case "$_t" in
    ''|*[!0-9-]*) echo 1; return ;;
  esac
  _on=${THERMAL_CEIL:-560}
  _off=$((_on - ${THERMAL_HYST:-30}))

  _st=$(cat "$THERMAL_GATE_FILE" 2>/dev/null)
  if [ "$_t" -ge "$_on" ] 2>/dev/null; then
    [ "$_st" = "0" ] || echo 0 > "$THERMAL_GATE_FILE" 2>/dev/null
    echo 0
    return
  fi
  if [ "$_st" = "0" ] && [ "$_t" -gt "$_off" ] 2>/dev/null; then
    echo 0
    return
  fi
  [ "$_st" = "0" ] && echo 1 > "$THERMAL_GATE_FILE" 2>/dev/null
  echo 1
}

direct_set_thermal() {
  _v="${1:-$(thermal_target)}"
  case "$_v" in 0|1) ;; *) _v=1 ;; esac
  for _p in $(direct_thermal_remove_nodes); do
    chmod 664 "$_p" 2>/dev/null
    echo "$_v" > "$_p" 2>/dev/null
  done
}

power_ctrl_level() {
  case "$1" in
    fast|mid) echo "${MID_CTRL:-4}" ;;
    slow) echo "${SLOW_CTRL:-14}" ;;
    *) echo 0 ;;
  esac
}

watt_to_current_ma() {
  _w="$1"
  case "$_w" in ''|*[!0-9]*) echo ""; return ;; esac
  _uv=$(read_voltage_uv)
  case "$_uv" in ''|*[!0-9]*|0) echo ""; return ;; esac

  _ma=$(awk -v w="$_w" -v v="$_uv" 'BEGIN { printf "%d", w*1e9/v }')
  quantize_current_ma "$_ma"
}

dt_curr_cap_ma() {
  _f=/proc/device-tree/soc/mca_strategy_quick_charge/div_max_curr
  [ -e "$_f" ] || { echo ""; return; }
  od -An -tu1 -v "$_f" 2>/dev/null | awk '
    { for(i=1;i<=NF;i++) a[++n]=$i }
    END{
      if(n<4){print ""; exit}
      max=0
      for(i=1;i+3<=n;i+=4){
        v=a[i]*16777216+a[i+1]*65536+a[i+2]*256+a[i+3]
        if(v>max) max=v
      }
      print max
    }'
}

tier_target_ma() {
  _w=""
  case "$1" in
    inf)

      _cap=20000
      _dc=$(dt_curr_cap_ma 2>/dev/null)
      case "$_dc" in ''|*[!0-9]*) _dc="" ;; esac
      [ -n "$_dc" ] && [ "$_dc" -gt 0 ] && [ "$_dc" -lt "$_cap" ] && _cap="$_dc"
      _om=$(cfg_get apl_max_ma "")
      case "$_om" in ''|*[!0-9]*) ;; *)
        [ "$_om" -gt 0 ] && [ "$_om" -lt "$_cap" ] && _cap="$_om" ;; esac
      _at=$(cat "$MODDIR/state/apl_target_ma" 2>/dev/null)
      case "$_at" in ''|*[!0-9]*) _at="" ;; esac
      if [ -n "$_at" ] && [ "$_at" -ge 2000 ]; then
        [ "$_at" -gt "$_cap" ] && _at="$_cap"
        echo "$_at"
      else
        echo "$_cap"
      fi
      return ;;

    fast) _w=$(cfg_get fast_w "${DEF_FAST_W:-40}") ;;
    mid)  _w=$(cfg_get mid_w "${DEF_MID_W:-25}") ;;
    slow) _w=$(cfg_get slow_w "${DEF_SLOW_W:-10}") ;;
    *)    echo ""; return ;;
  esac
  _ma=$(watt_to_current_ma "$_w")
  [ -n "$_ma" ] || { echo ""; return; }

  [ "$_ma" -gt "$MAX_MA" ] 2>/dev/null && _ma="$MAX_MA"
  echo "$_ma"
}

direct_tier_th() {
  if [ "$1" = "inf" ]; then
    thermal_target
  else
    echo 0
  fi
}

direct_record_tier() {
  _tier="$1"
  mkdir -p "$MODDIR/state" 2>/dev/null
  {
    echo "TIER|${_tier}"
    for _p in $(direct_limit_nodes); do
      echo "CTRL|${_p}|$(cat "$_p" 2>/dev/null)"
    done
    for _p in $(direct_thermal_remove_nodes); do
      echo "THERM|${_p}|$(cat "$_p" 2>/dev/null)"
    done
  } > "$MODDIR/state/direct_applied" 2>/dev/null
}

direct_tier_is_applied() {
  _tier="$1"
  _snap="$MODDIR/state/direct_applied"

  if [ "$POWER_MECH" = "curr" ]; then

    _ma=$(tier_target_ma "$_tier")
    [ -n "$_ma" ] || return 1
    [ -s "$_snap" ] || return 1
    _rec=$(grep -F 'TARGET|' "$_snap" 2>/dev/null | head -n 1 | cut -d'|' -f2)
    case "$_rec$_ma" in *[!0-9]*) return 1 ;; esac

    _dtol=$((_ma / 25)); [ "$_dtol" -lt 120 ] && _dtol=120
    _dd=$((_rec - _ma)); [ "$_dd" -lt 0 ] && _dd=$((0 - _dd))
    [ "$_dd" -le "$_dtol" ] || return 1

    if [ "$_tier" = "inf" ]; then _want_th=$(thermal_target); else _want_th=0; fi
    for _p in $(direct_thermal_remove_nodes); do
      [ "$(cat "$_p" 2>/dev/null)" = "$_want_th" ] || return 1
    done

    _want_lv=$(power_ctrl_level "$_tier")
    for _p in $(direct_limit_nodes); do
      [ -e "$_p" ] || continue
      [ "$(cat "$_p" 2>/dev/null)" = "$_want_lv" ] || return 1
    done

    if [ "$_tier" != "inf" ]; then
      _tol=$((_ma * 1000 / 50))
      [ "$_tol" -lt 100 ] && _tol=100
      while IFS='|' read -r _kind _node _want; do
        [ "$_kind" = "NODE" ] || continue
        [ -n "$_node" ] || continue
        _now=$(direct_node_default_raw "$_node" 2>/dev/null)
        case "$_now" in ''|*[!0-9]*) return 1 ;; esac
        _d=$((_now - _want)); [ "$_d" -lt 0 ] && _d=$((0 - _d))
        [ "$_d" -le "$_tol" ] || return 1
      done < "$_snap"
    fi
    return 0
  fi
  [ -s "$_snap" ] || return 1
  _rec=$(grep -F 'TIER|' "$_snap" 2>/dev/null | head -n 1 | cut -d'|' -f2)
  [ "$_rec" = "$_tier" ] || return 1

  _want_th=$(direct_tier_th "$_tier")
  for _p in $(direct_thermal_remove_nodes); do
    [ "$(cat "$_p" 2>/dev/null)" = "$_want_th" ] || return 1
  done
  if [ "$_tier" != "inf" ]; then
    _want_lv=$(power_ctrl_level "$_tier")
    for _p in $(direct_limit_nodes); do
      [ "$(cat "$_p" 2>/dev/null)" = "$_want_lv" ] || return 1
    done
  fi
  return 0
}

direct_set_tier() {
  _tier="$1"
  case "$_tier" in
    inf|fast|mid|slow) ;;
    *) _tier=inf ;;
  esac

  if [ "$POWER_MECH" = "curr" ]; then
    _ma=$(tier_target_ma "$_tier")
    if [ -z "$_ma" ]; then
      log "direct: curr no target ma tier=$_tier"
      return 1
    fi
    if [ "$_tier" = "inf" ]; then _thc=$(thermal_target); else _thc=0; fi

    if [ "$_tier" = "inf" ]; then
      for _p in $(direct_thermal_remove_nodes); do
        [ -e "$_p" ] || continue
        chmod 664 "$_p" 2>/dev/null
        echo "$_thc" > "$_p" 2>/dev/null
      done
      for _p in $(direct_limit_nodes); do
        [ -e "$_p" ] || continue
        chmod 664 "$_p" 2>/dev/null
        echo 0 > "$_p" 2>/dev/null
      done

      if [ "$_thc" = "1" ]; then
        _cur_ma=$(direct_node_read_ma "$DIRECT_WIRED" 2>/dev/null)
        case "$_cur_ma" in ''|*[!0-9]*) _cur_ma=0 ;; esac
        if [ "$_cur_ma" -lt 10000 ]; then
          direct_set_current_ma "$_ma" "$_thc" >/dev/null 2>&1
          log "charge_guard: inf 恢复满速 (节点 $_cur_ma -> $_ma mA)"
        fi
      fi
      mkdir -p "$MODDIR/state" 2>/dev/null
      echo "inf" > "$MODDIR/state/power_mech_tier" 2>/dev/null
      return 0
    fi
    direct_set_current_ma "$_ma" "$_thc" || return 1
    mkdir -p "$MODDIR/state" 2>/dev/null
    echo "$_tier" > "$MODDIR/state/power_mech_tier" 2>/dev/null
    return 0
  fi
  _th=$(direct_tier_th "$_tier")
  _lv=$(power_ctrl_level "$_tier")

  for _p in $(direct_thermal_remove_nodes); do
    chmod 664 "$_p" 2>/dev/null
    echo 1 > "$_p" 2>/dev/null
  done
  for _p in $(direct_limit_nodes); do
    [ -e "$_p" ] || continue
    chmod 664 "$_p" 2>/dev/null
    echo "$_lv" > "$_p" 2>>"$BTLOG" || log "direct: ctrl write failed node=$_p lv=$_lv"
  done
  for _p in $(direct_thermal_remove_nodes); do
    [ -e "$_p" ] || continue
    chmod 664 "$_p" 2>/dev/null
    echo "$_th" > "$_p" 2>>"$BTLOG" || return 1
  done

  direct_record_tier "$_tier"
  return 0
}

direct_node_read_ma() {
  _node="$1"
  [ -n "$_node" ] || { echo ""; return; }
  _raw=$(cat "$_node" 2>/dev/null)
  case "$_raw" in ''|*[!0-9]*) echo ""; return ;; esac
  case "$_node" in
    "$DIRECT_WIRELESS") echo "$_raw" ;;
    *) echo $((_raw / 1000)) ;;
  esac
}

direct_node_read_ma_all() {

  _min=""
  _min_all=""
  for _p in $(direct_current_nodes); do
    [ -n "$_p" ] || continue
    _v=$(direct_node_read_ma "$_p" 2>/dev/null)
    case "$_v" in ''|*[!0-9]*) continue ;; esac
    if [ -z "$_min_all" ] || [ "$_v" -lt "$_min_all" ]; then _min_all="$_v"; fi
    case "$_p" in
      *wireless*) continue ;;
    esac
    if [ -z "$_min" ] || [ "$_v" -lt "$_min" ]; then _min="$_v"; fi
  done
  if [ -n "$_min" ]; then echo "$_min"
  elif [ -n "$_min_all" ]; then echo "$_min_all"
  else echo ""
  fi
}

direct_node_default_raw() {
  _node="$1"
  _raw=$(cat "$_node" 2>/dev/null)
  case "$_raw" in ''|*[!0-9]*) return 1 ;; esac
  case "$_node" in
    "$DIRECT_WIRELESS") echo $((_raw * 1000)) ;;
    *) echo "$_raw" ;;
  esac
}

direct_record_applied() {
  _t="${1:-}"
  mkdir -p "$MODDIR/state" 2>/dev/null
  _snap="$MODDIR/state/direct_applied"
  {
    echo "TARGET|${_t}"
    for _p in $(direct_current_nodes); do
      [ -n "$_p" ] || continue
      _raw=$(direct_node_default_raw "$_p" 2>/dev/null)
      [ -n "$_raw" ] && echo "NODE|${_p}|${_raw}"
    done
    for _p in $(direct_thermal_remove_nodes); do
      echo "THERM|${_p}|$(cat "$_p" 2>/dev/null)"
    done
    for _p in $(direct_limit_nodes); do
      echo "CTRL|${_p}|$(cat "$_p" 2>/dev/null)"
    done
  } > "$_snap" 2>/dev/null
}

read_voltage_uv() {
  for _p in \
    /sys/class/power_supply/battery/voltage_now \
    /sys/class/power_supply/main/voltage_now \
    /sys/class/power_supply/usb/voltage_now
  do
    _v=$(cat "$_p" 2>/dev/null)
    case "$_v" in ''|*[!0-9]*) continue ;; esac
    [ "$_v" -gt 1000 ] 2>/dev/null || continue
    if [ "$_v" -lt 100000 ] 2>/dev/null; then _v=$((_v * 1000)); fi
    echo "$_v"
    return 0
  done
  echo ""
}

target_current_ma() {
  if [ "$POWER_MECH" = "curr" ]; then
    tier_target_ma "$(power_now)"
    return
  fi
  [ "$(power_now)" = "inf" ] && { echo 20000; return; }

  echo ""
}

quantize_current_ma() {
  case "$1" in
    ''|*[!0-9]*) echo ""; return ;;
  esac
  _cap="$MAX_MA"
  case "$_cap" in
    ''|*[!0-9]*) _cap=12000 ;;
  esac
  [ "$_cap" -lt 500 ] 2>/dev/null && _cap=500
  awk -v r="$1" -v cap="$_cap" 'BEGIN {
    q = int((r + 50) / 100) * 100;
    if (q < 500) q = 500;
    if (q > cap) q = cap;
    printf "%d", q;
  }'
}

snapshot_current_limit() {
  mkdir -p "$MODDIR/state" 2>/dev/null
  _snap="$MODDIR/state/direct_current_defaults"

  _old_node=$(cat "$MODDIR/state/current_limit_node" 2>/dev/null)
  _old_raw=$(cat "$MODDIR/state/current_limit_default" 2>/dev/null)
  case "$_old_raw" in
    ''|*[!0-9]*) ;;
    *)
      [ -n "$_old_node" ] && ! grep -qF "${_old_node}|" "$_snap" 2>/dev/null &&
        echo "${_old_node}|${_old_raw}" >> "$_snap"
      ;;
  esac

  for _p in $(direct_current_nodes); do
    [ -n "$_p" ] || continue
    grep -qF "${_p}|" "$_snap" 2>/dev/null && continue
    _raw=$(direct_node_default_raw "$_p") || continue
    case "$_raw" in ''|*[!0-9]*|0) continue ;; esac
    [ "$_raw" -gt 0 ] 2>/dev/null || continue
    echo "${_p}|${_raw}" >> "$_snap"
  done
  return 0
}

snapshot_control_limit() {
  mkdir -p "$MODDIR/state" 2>/dev/null
  _snap="$MODDIR/state/direct_control_defaults"

  if [ -s "$_snap" ] && grep -qE 'thermal_remove\|1$' "$_snap" 2>/dev/null; then
    [ -f "$_snap.polluted" ] || cp -f "$_snap" "$_snap.polluted" 2>/dev/null
    _fix="$_snap.fix.$$"
    : > "$_fix" 2>/dev/null
    while IFS= read -r _ln; do
      case "$_ln" in
        *'|thermal_remove|1') printf '%s\n' "${_ln%1}0" >> "$_fix" ;;
        *)                    printf '%s\n' "$_ln"      >> "$_fix" ;;
      esac
    done < "$_snap"
    if [ -s "$_fix" ] && ! grep -qE 'thermal_remove\|1$' "$_fix" 2>/dev/null; then
      mv -f "$_fix" "$_snap" 2>/dev/null
      log "snapshot: repaired polluted thermal_remove|1 -> 0 (evidence kept as .polluted)"
    else
      rm -f "$_fix" 2>/dev/null
      log "snapshot: ⚠ polluted snapshot repair FAILED（保留原文件，卸载时请人工核对 thermal_remove）"
    fi
  fi

  for _p in $(direct_control_nodes); do
    [ -n "$_p" ] || continue
    grep -qF "${_p}|" "$_snap" 2>/dev/null && continue
    _raw=$(cat "$_p" 2>/dev/null)
    case "$_raw" in ''|*[!0-9]*) continue ;; esac
    echo "${_p}|${_raw}" >> "$_snap"
  done
  return 0
}

restore_current_limit() {
  _snap="$MODDIR/state/direct_current_defaults"
  [ -s "$_snap" ] || return 1
  _failed=0
  _restored=0
  while IFS='|' read -r _p _raw || [ -n "$_p$_raw" ]; do
    [ -n "$_p" ] || { _failed=1; continue; }
    case "$_raw" in ''|*[!0-9]*) _failed=1; continue ;; esac
    if [ ! -e "$_p" ]; then _failed=1; continue; fi
    chmod 664 "$_p" 2>/dev/null
    if [ ! -w "$_p" ] || ! printf '%s' "$_raw" > "$_p" 2>>"$BTLOG"; then
      _failed=1
      continue
    fi
    _check=$(cat "$_p" 2>/dev/null)
    if [ "$_check" = "$_raw" ]; then _restored=$((_restored + 1)); else _failed=1; fi
  done < "$_snap"
  [ "$_failed" = "0" ] && [ "$_restored" -gt 0 ]
}

restore_control_limit() {
  _snap="$MODDIR/state/direct_control_defaults"
  [ -s "$_snap" ] || return 1
  _failed=0
  _restored=0
  while IFS='|' read -r _p _raw || [ -n "$_p$_raw" ]; do
    [ -n "$_p" ] || { _failed=1; continue; }
    case "$_raw" in ''|*[!0-9]*) _failed=1; continue ;; esac
    if [ ! -e "$_p" ]; then _failed=1; continue; fi
    chmod 664 "$_p" 2>/dev/null
    if [ ! -w "$_p" ] || ! printf '%s' "$_raw" > "$_p" 2>>"$BTLOG"; then
      _failed=1
      continue
    fi
    _check=$(cat "$_p" 2>/dev/null)
    if [ "$_check" = "$_raw" ]; then _restored=$((_restored + 1)); else _failed=1; fi
  done < "$_snap"
  [ "$_failed" = "0" ] && [ "$_restored" -gt 0 ]
}

bt_restore_fv() {
  [ -e "$BTSTATE/fv_default" ] || return 0
  _fv=$(cat "$BTSTATE/fv_default" 2>/dev/null) || return 1
  _fvsrc=$(cat "$BTSTATE/fv_default_src" 2>/dev/null) || return 1
  case "$_fv" in ''|*[!0-9]*) return 1 ;; esac
  case "$_fvsrc" in stock|table|node) ;; *) return 1 ;; esac
  [ "$_fv" = "0" ] && [ "$_fvsrc" != "stock" ] && _fv=40
  [ -e "$FV_NODE" ] && [ -w "$FV_NODE" ] || return 1
  printf '%s' "$_fv" > "$FV_NODE" 2>>"$BTLOG" || return 1
  [ "$(cat "$FV_NODE" 2>/dev/null)" = "$_fv" ]
}

bt_restore_cycle() {
  if [ ! -e "$CYCLE_REAL_FILE" ]; then
    [ -z "$(cfg_get cycle_fake '')" ] && return 0
    return 1
  fi
  _recorded=$(cat "$CYCLE_REAL_FILE" 2>/dev/null)
  case "$_recorded" in ''|*[!0-9]*) _recorded="" ;; esac
  _hardware=$(cat "$CYCLE_REAL_NODE" 2>/dev/null)
  case "$_hardware" in ''|*[!0-9]*) _hardware="" ;; esac
  _source_max="${_hardware:-$_recorded}"
  [ -n "$_source_max" ] || { log "cycle: 无有效原值来源，保留资料并拒绝报告恢复成功"; return 1; }
  if [ -z "$_hardware" ]; then
    if [ -n "$(cfg_get cycle_fake '')" ]; then
      log "cycle: 伪装仍有启用记录且硬件原值不可读，无法确认真实计数恢复"
      return 1
    fi
    for _node in "$CYCLE_NODE" "$CYCLE_NODE2"; do
      [ -e "$_node" ] || continue
      [ "$(cat "$_node" 2>/dev/null)" = "$_recorded" ] || { log "cycle: 显示与历史记录冲突且无硬件原值，保留资料"; return 1; }
    done
  fi
  _target=""
  for _value in "$_hardware" "$_recorded" "$(cat "$CYCLE_NODE" 2>/dev/null)" "$(cat "$CYCLE_NODE2" 2>/dev/null)"; do
    case "$_value" in ''|*[!0-9]*) continue ;; esac
    if [ -z "$_target" ] || [ "$_value" -gt "$_target" ]; then _target="$_value"; fi
  done
  [ -n "$_target" ] || return 1
  if [ "$_target" -gt "$_source_max" ]; then
    log "cycle: 显示计数 $_target 高于原值来源 $_source_max，保留最大值保护，无法确认已还原真实计数"
    return 1
  fi
  _cycle_failed=0
  _cycle_count=0
  for _node in "$CYCLE_NODE" "$CYCLE_NODE2"; do
    [ -e "$_node" ] || continue
    _cycle_count=$((_cycle_count + 1))
    _value=$(cat "$_node" 2>/dev/null)
    if [ "$_value" != "$_target" ]; then
      chmod 666 "$_node" 2>/dev/null
      if [ ! -w "$_node" ] || ! printf '%s' "$_target" > "$_node" 2>>"$BTLOG"; then
        _cycle_failed=1
        continue
      fi
    fi
    [ "$(cat "$_node" 2>/dev/null)" = "$_target" ] || _cycle_failed=1
  done
  [ "$_cycle_failed" = "0" ] && [ "$_cycle_count" -gt 0 ]
}

bt_restore_cloud() {
  _qdir="$BTSTATE/cloud_quarantine"
  [ -d "$_qdir" ] || return 0
  _cloud_failed=0
  for _file in "$_qdir"/*; do
    [ -e "$_file" ] || continue
    [ "${_file##*/}" = "_sources.log" ] && continue
    [ -f "$_file" ] || { _cloud_failed=1; continue; }
    _dest=$(awk -F '|' -v name="${_file##*/}" '$1==name { path=substr($0,length($1)+2) } END { print path }' "$_qdir/_sources.log" 2>/dev/null)
    case "$_dest" in
      /data/vendor/batteryantiaging/cloud_config/*|/mnt/vendor/persist/charger/batteryantiaging/cloud_config/*) ;;
      *) _cloud_failed=1; continue ;;
    esac
    case "$_dest" in */../*|*/./*) _cloud_failed=1; continue ;; esac
    [ -d "${_dest%/*}" ] && [ ! -L "$_dest" ] || { _cloud_failed=1; continue; }
    if [ ! -e "$_dest" ]; then
      cp -pn "$_file" "$_dest" 2>>"$BTLOG" || { _cloud_failed=1; continue; }
    fi
    cmp -s "$_file" "$_dest" || _cloud_failed=1
  done
  [ "$_cloud_failed" = "0" ]
}

bt_restore_freepps() {
  _snapshot="$BTSTATE/freepps_defaults"
  [ -e "$_snapshot" ] || return 0
  [ -s "$_snapshot" ] || return 1
  _pd_failed=0
  _pd_count=0
  while IFS='|' read -r _node _raw || [ -n "$_node$_raw" ]; do
    case "$_node" in /sys/class/qcom-battery/pd_verifed|/sys/class/Charging_Adapter/pd_adapter/usbpd_verifed) ;; *) _pd_failed=1; continue ;; esac
    case "$_raw" in 0|1) ;; *) _pd_failed=1; continue ;; esac
    _pd_count=$((_pd_count + 1))
    if [ ! -e "$_node" ] || [ ! -w "$_node" ] || ! printf '%s' "$_raw" > "$_node" 2>>"$BTLOG"; then
      _pd_failed=1
      continue
    fi
    [ "$(cat "$_node" 2>/dev/null)" = "$_raw" ] || _pd_failed=1
  done < "$_snapshot"
  [ "$_pd_failed" = "0" ] && [ "$_pd_count" -gt 0 ]
}

cloud_line() {
  _cg=$(cfg_get cloud_guard 1)
  if [ "$_cg" = "1" ]; then _s="开"; else _s="关"; fi
  _f=$MODDIR/state/cloud_guard.state
  _lc="-"; _rl="待巡检"; _bt=0
  if [ -f "$_f" ]; then
    _lc=$(grep '^last_check=' "$_f" 2>/dev/null | tail -n 1 | cut -d= -f2)
    _r=$(grep '^last_result=' "$_f" 2>/dev/null | tail -n 1 | cut -d= -f2)
    _bt=$(grep '^blocked_total=' "$_f" 2>/dev/null | tail -n 1 | cut -d= -f2)
    case "$_r" in
      clean) _rl="正常" ;;
      blocked) _rl="有拦截" ;;
      off) _rl="未启用" ;;
      *) _rl="待巡检" ;;
    esac
  fi
  [ -n "$_lc" ] || _lc="-"
  [ -n "$_bt" ] || _bt=0
  echo "云控屏蔽 : ${_s} | 巡检:${_lc} ${_rl} | 拦截:${_bt}"
}

baa_probe_fmt() {
  _t="$BAA_TGT"
  [ -r "$_t" ] || { echo unknown; return; }
  if head -c 8 "$_t" 2>/dev/null | grep -q 'BAA_ENC:'; then echo enc; return; fi
  if head -c 64 "$_t" 2>/dev/null | grep -q '{'; then echo plain; return; fi
  echo unknown
}

baa_use_fmt() {
  _cfg=$(cfg_get baa_fmt auto)
  case "$_cfg" in enc|plain) echo "$_cfg"; return ;; esac
  if [ "$(baa_state)" != "active" ]; then
    _p=$(baa_probe_fmt)
    case "$_p" in enc|plain)
      mkdir -p "$MODDIR/state" 2>/dev/null
      echo "$_p" > "$MODDIR/state/baa_fmt" 2>/dev/null
      echo "$_p"; return ;;
    esac
  fi
  _c=$(cat "$MODDIR/state/baa_fmt" 2>/dev/null)
  case "$_c" in plain) echo plain ;; *) echo enc ;; esac
}

baa_refresh_src() {
  _m=normal
  _f="$MODDIR/state/baa/modes/$_m.json"
  if [ "$(cfg_get cloud_guard 1)" = "1" ] && [ -f "$MODDIR/state/baa/modes/${_m}_nocloud.json" ]; then
    _f="$MODDIR/state/baa/modes/${_m}_nocloud.json"
  fi
  if [ "$(baa_use_fmt)" = "plain" ]; then
    _c="${_f%.json}_plain.json"
    [ -f "$_c" ] && _f="$_c"
  fi
  [ -f "$_f" ] || return 1
  cp -f "$_f" "$BAA_SRC" || return 1
  cmp -s "$_f" "$BAA_SRC" || return 1
  echo "$(basename "$_f")"
}

baa_detect_target() {
  _std=/odm/etc/charger/BAA_config_$DEV_CODE.json
  if [ -f "$_std" ]; then BAA_TGT="$_std"; return 0; fi
  for _d in /odm/etc/charger /vendor/etc/charger /my_product/etc/charger \
            /system/etc/charger /system_ext/etc/charger /product/etc/charger; do
    [ -d "$_d" ] || continue
    if [ -f "$_d/BAA_config_$DEV_CODE.json" ]; then
      BAA_TGT="$_d/BAA_config_$DEV_CODE.json"; return 0
    fi
    _any=$(ls "$_d"/BAA_config_*.json 2>/dev/null | head -n 1)
    [ -n "$_any" ] && { BAA_TGT="$_any"; return 0; }
  done
  BAA_TGT="$_std"
  return 1
}

[ -f "$BAA_TGT" ] || baa_detect_target 2>/dev/null

BT_CODES="xuanyuan dada haotian nezha myron annibale bixi onyx popsicle miro songyuan warsaw pudding pandora byron"

bt_print() {
  if command -v print >/dev/null 2>&1; then print "$@"; else ui_print "$@"; fi
}

bt_dev_name() {
  case "$1" in
    xuanyuan) echo "小米15 Ultra" ;;
    dada)     echo "小米15" ;;
    haotian)  echo "小米15 Pro" ;;
    nezha)    echo "小米17 Ultra" ;;
    myron)    echo "Redmi K90 Pro Max" ;;
    annibale) echo "Redmi K90" ;;
    bixi)     echo "小米 MIX Flip2" ;;
    onyx)     echo "Redmi Turbo 4 Pro" ;;
    popsicle) echo "小米17 Pro Max" ;;
    miro)     echo "Redmi K80 Pro" ;;
    songyuan) echo "Redmi K100 Pro Max" ;;
    warsaw)   echo "Redmi K90 Ultra" ;;
    pudding)  echo "小米17" ;;
    pandora)  echo "小米17 Pro" ;;
    byron)    echo "小米17 Max" ;;
    *)        echo "未知机型" ;;
  esac
}

bt_detect_device() {
  BT_DEV=$(getprop ro.product.device)
  BT_VD=$(getprop ro.product.vendor.device)
  BT_NM=$(getprop ro.product.name)
  BT_MODEL=$(getprop ro.product.model)
  BT_CODE=""
  for _c in $BT_CODES; do
    if [ "$BT_DEV" = "$_c" ] || [ "$BT_VD" = "$_c" ] || [ "$BT_NM" = "$_c" ]; then
      BT_CODE=$_c
      break
    fi
  done
  if [ -n "$BT_CODE" ]; then
    BT_SUPPORTED=1
    BT_NAME=$(bt_dev_name "$BT_CODE")
  else
    BT_SUPPORTED=0
    BT_NAME="未知机型"
  fi
}

bt_set_kv() {
  cfg_set "$1" "$2"
}

bt_merge_conf() {
  _old="$1"
  _new="$MODDIR/config/battery.conf"
  [ -f "$_old" ] && [ -f "$_new" ] || return 0
  while IFS= read -r _line; do
    case "$_line" in
      ''|\#*) continue ;;
      *=*) ;;
      *) continue ;;
    esac
    _k=${_line%%=*}
    case "$_k" in
      ''|*[!A-Za-z0-9_]*) continue ;;
    esac
    sed -i "/^${_k}=/d" "$_new" 2>/dev/null
    printf '%s\n' "$_line" >> "$_new"
  done < "$_old"
}

bt_kill_old() {
  command -v pgrep >/dev/null 2>&1 || return 0
  for _pat in '/core/scripts/battery/battery_charge\.sh' \
              '/core/scripts/battery/battery_cycle\.sh' \
              '/core/scripts/battery/battery_cloud\.sh' \
              '/core/scripts/battery/battery_fv\.sh' \
              '/core/scripts/battery/battery_fv_handler\.sh' \
              '/core/scripts/battery/battery_watchdog\.sh' \
              '/core/scripts/battery/battery_apl\.sh' \
              '/core/bin/freepps' \
              '/core/bin/inotifyd' \
              ; do
    for _p in $(pgrep -f "$_pat" 2>/dev/null); do kill -9 "$_p" 2>/dev/null; done
  done
  for _pf in /data/local/tmp/xt_fv_guard.pid \
             /data/local/tmp/xt_cycle_guard.pid \
             /data/local/tmp/xt_charge_guard.pid \
             /data/local/tmp/xt_cloud_guard.pid \
             "$MODDIR/state/fv_guard.pid" \
             "$MODDIR/state/cycle_guard.pid" ; do
    [ -f "$_pf" ] || continue
    _op=$(cat "$_pf" 2>/dev/null)
    case "$_op" in
      ''|*[!0-9]*) ;;
      *)
        if command -v tc_proc_matches >/dev/null 2>&1; then
          tc_proc_matches "$_op" "battery_fv.sh" || tc_proc_matches "$_op" "battery_cycle.sh" || tc_proc_matches "$_op" "battery_charge.sh" || tc_proc_matches "$_op" "battery_cloud.sh" || _op=0
        fi
        [ "$_op" != "0" ] && kill -9 "$_op" 2>/dev/null
        ;;
    esac
  done
  return 0
}

bt_migrate() {
  _prev="/data/adb/modules/${MODDIR##*/}"
  _old="/data/adb/modules/battery_tune"

  if [ -f "$_prev/config/battery.conf" ]; then
    bt_merge_conf "$_prev/config/battery.conf"
    bt_print " - 电池解容：已保留升级前设置"
  elif [ -f "$_old/config/settings.conf" ]; then
    bt_merge_conf "$_old/config/settings.conf"
    bt_print " - 电池解容：已从独立模块迁移设置"
  fi

  for _src in "$_prev/state" "$_old/state"; do
    [ -d "$_src" ] || continue
    mkdir -p "$MODDIR/state" 2>/dev/null
    cp -af "$_src/." "$MODDIR/state/" 2>/dev/null
    bt_print " - 电池解容：已迁移运行状态"
    break
  done

  if [ -f "$_old/module.prop" ] && [ "$_prev" != "$_old" ]; then
    touch "$_old/disable" 2>/dev/null
    {
      echo '#!/system/bin/sh'
      echo '# 已并入 热炸了工具箱，此旧模块由集成模块接管'
      echo 'exit 0'
    } > "$_old/uninstall.sh" 2>/dev/null
    bt_print " - 检测到独立电池解容工具箱，已迁移并标记禁用"
    bt_print "   重启后可在 Root 管理器中手动删除旧模块"
  fi
}

bt_deploy_payload() {
  _base="$MODDIR"
  _pool="$_base/assets/baa/pool/$BT_CODE"
  if [ "$BT_SUPPORTED" = "1" ]; then
    [ -d "$_pool" ] || return 1
    mkdir -p "$_base/state/baa/modes" || return 1
    for _f in normal.json normal_nocloud.json normal_plain.json normal_nocloud_plain.json; do
      [ -f "$_pool/$_f" ] || return 1
      cp -f "$_pool/$_f" "$_base/state/baa/modes/" || return 1
    done
    cp -f "$_pool/stock_BAA_config_$BT_CODE.json" "$_base/state/baa/stock_BAA_config_$BT_CODE.json" || return 1
    cp -f "$_pool/payload_BAA_config_$BT_CODE.json" "$_base/state/baa/payload_BAA_config_$BT_CODE.json" || return 1
  fi
  return 0
}

bt_persistent_root() {
  if [ -d /data/adb/ksu ] || [ -d /data/adb/magisk ] || [ -d /data/adb/ap ]; then
    return 0
  fi
  if [ -x /data/adb/ksu/bin/ksud ] || [ -x /data/adb/magisk/magisk ] || [ -x /data/adb/ap/bin/apd ]; then
    return 0
  fi
  return 1
}

bt_is_hyperos4() {
  _v=$(getprop ro.mi.os.version.name 2>/dev/null)
  case "$_v" in
    OS4*|HyperOS*4*|4|4.*) return 0 ;;
    OS[0-9]*|HyperOS*) return 1 ;;
  esac
  _v=$(getprop ro.mi.os.version.incremental 2>/dev/null)
  case "$_v" in
    OS4*|HyperOS*4*) return 0 ;;
    OS[0-9]*|HyperOS*) return 1 ;;
  esac
  _v=$(getprop ro.mi.os.version.code 2>/dev/null)
  case "$_v" in
    4|4.*) return 0 ;;
    [0-9]*) return 1 ;;
  esac
  return 1
}

bt_key_choice() {
  BT_KEY_RESULT=skip
  _secs="${1:-30}"
  _lbl_up="${2:-刷入}"
  _lbl_dn="${3:-跳过}"
  case "$_secs" in ''|*[!0-9]*) _secs=30 ;; esac
  _TO=""
  if command -v timeout >/dev/null 2>&1; then
    _TO="timeout"
  elif [ -x /data/adb/ksu/bin/busybox ]; then
    _TO="/data/adb/ksu/bin/busybox timeout"
  elif [ -x /data/adb/magisk/busybox ]; then
    _TO="/data/adb/magisk/busybox timeout"
  elif command -v busybox >/dev/null 2>&1; then
    _TO="busybox timeout"
  elif command -v getevent >/dev/null 2>&1; then
    _TO=""
  else
    BT_KEY_RESULT=skip
    return
  fi
  _start=$(date +%s)
  _end=$(( _start + _secs ))
  _hard=$(( _secs + 15 ))
  _said10=0
  _said5=0
  while [ "$(date +%s)" -lt "$_end" ]; do
    if [ -n "$_TO" ]; then
      _ev=$($_TO 1 getevent -qlc 1 2>/dev/null)
    else
      _ev=$(getevent -qlc 1 2>/dev/null)
    fi
    case "$_ev" in
      *KEY_VOLUMEUP*) BT_KEY_RESULT=up; return ;;
      *KEY_VOLUMEDOWN*) BT_KEY_RESULT=down; return ;;
    esac
    [ $(( $(date +%s) - _start )) -gt "$_hard" ] && break
    _rem=$(( _end - $(date +%s) ))
    if [ "$_rem" -le 10 ] && [ "$_said10" = "0" ]; then
      bt_print "  (还剩约 10 秒：音量上=$_lbl_up / 音量下=$_lbl_dn)"
      _said10=1
    fi
    if [ "$_rem" -le 5 ] && [ "$_said5" = "0" ]; then
      bt_print "  (还剩约 5 秒：音量上=$_lbl_up / 音量下=$_lbl_dn)"
      _said5=1
    fi
  done
  BT_KEY_RESULT=skip
}

bt_flash_dtbo() {
  _img="$1"
  _slot="$2"
  if ! bt_is_hyperos4; then
    bt_print "  !! 当前系统不是 HyperOS 4，内置解容 DTBO 仅支持 HyperOS 4，已中止"
    return 1
  fi
  _dev="/dev/block/by-name/dtbo_$_slot"
  trap 'rm -f /data/local/tmp/dtbo_pad_install.img 2>/dev/null' EXIT INT TERM 2>/dev/null
  [ -e "$_dev" ] || { bt_print "  !! 目标分区不存在: $_dev"; return 1; }
  _fsz=$(stat -c %s "$_img" 2>/dev/null)
  _dsz=$(blockdev --getsize64 "$_dev" 2>/dev/null)
  if [ -n "$_dsz" ] && [ -n "$_fsz" ] && [ "$_fsz" -gt "$_dsz" ]; then
    bt_print "  !! 镜像大于分区，已中止"
    return 1
  fi
  _bk="/sdcard/Download/dtbo_backup"
  mkdir -p "$_bk" 2>/dev/null
  _bf="$_bk/dtbo_${_slot}_before_install_$(date +%Y%m%d-%H%M%S).img"
  bt_print "  -> 备份当前 dtbo_$_slot 到 $_bf"
  if ! dd if="$_dev" of="$_bf" bs=1M 2>/dev/null; then
    bt_print "  !! 备份失败，已中止"
    return 1
  fi
  sync
  _src="$_img"
  if [ -z "$_dsz" ]; then
    bt_print "  !! 无法读取分区大小（blockdev 不可用），为保证安全已中止刷入"
    echo "$(date '+%F %T') install_flash_ABORT no_blockdev slot=$_slot" >> "$_bk/manifest.txt" 2>/dev/null
    return 1
  elif [ "$_fsz" -lt "$_dsz" ]; then
    _pad=/data/local/tmp/dtbo_pad_install.img
    if cp -f "$_img" "$_pad" 2>/dev/null && truncate -s "$_dsz" "$_pad" 2>/dev/null && \
       [ "$(stat -c %s "$_pad" 2>/dev/null)" = "$_dsz" ]; then
      _src="$_pad"
      bt_print "    镜像已补齐至分区大小"
    else
      bt_print "  !! 镜像补齐失败（truncate 不可用/空间不足），为避免写坏分区已中止"
      rm -f "$_pad" 2>/dev/null
      echo "$(date '+%F %T') install_flash_ABORT pad_failed fsz=$_fsz dsz=$_dsz" >> "$_bk/manifest.txt" 2>/dev/null
      return 1
    fi
  fi
  bt_print "  -> 刷入解容 DTBO ..."
  if ! dd if="$_src" of="$_dev" bs=1M 2>/dev/null; then
    bt_print "  !! 写入失败"
    return 1
  fi
  sync
  _ssz=$(stat -c %s "$_src" 2>/dev/null)
  if [ -n "$_dsz" ]; then
    if [ "$_ssz" != "$_dsz" ]; then
      bt_print "  !! 内部错误：待写镜像大小与分区不一致，校验无法成立"
      echo "$(date '+%F %T') install_flash_ABORT size_mismatch ssz=$_ssz dsz=$_dsz" >> "$_bk/manifest.txt" 2>/dev/null
      return 1
    fi
    _nsha=$(head -c "$_dsz" "$_dev" 2>/dev/null | sha256sum | awk '{print $1}')
    _isha=$(sha256sum "$_src" 2>/dev/null | awk '{print $1}')
    _scope="整个分区 $_dsz B"
  else
    _nsha=$(head -c "$_ssz" "$_dev" 2>/dev/null | sha256sum | awk '{print $1}')
    _isha=$(sha256sum "$_src" 2>/dev/null | awk '{print $1}')
    _scope="镜像长度 $_ssz B（分区大小未知，尾部未校验）"
  fi
  if [ -n "$_nsha" ] && [ "$_nsha" = "$_isha" ]; then
    bt_print "  ✔ DTBO 刷入成功且校验一致（范围: $_scope；重启后生效）"
    echo "$(date '+%F %T') install_flash_OK $_slot $_nsha <- $_img scope=$_scope" >> "$_bk/manifest.txt" 2>/dev/null
    return 0
  fi
  bt_print "  ✘ 校验不一致！已保留备份: $_bf"
  echo "$(date '+%F %T') install_flash_VERIFY_FAIL $_slot part=$_nsha file=$_isha" >> "$_bk/manifest.txt" 2>/dev/null
  return 1
}

bt_dtbo_flow() {
  _base="$MODDIR"
  _img="$_base/assets/dtbo/$BT_CODE.img"
  [ -f "$_img" ] || { bt_print " - DTBO: 安装包不含 $BT_CODE 镜像，跳过"; return 0; }
  mkdir -p "$_base/state/dtbo" 2>/dev/null

  if ! bt_is_hyperos4; then
    bt_print " - DTBO: 当前系统不是 HyperOS 4"
    bt_print "   内置解容 DTBO 仅支持 HyperOS 4，已跳过刷入"
    echo "os_not_hyperos4" > "$_base/state/dtbo_choice" 2>/dev/null
    return 0
  fi

  if ! bt_persistent_root; then
    bt_print " - DTBO: 检测到临时 Root（无持久 Root 管理器），无法刷入"
    bt_print "   如需要解容 DTBO，请使用 Magisk / KernelSU / APatch 安装"
    echo "temp_root" > "$_base/state/dtbo_choice" 2>/dev/null
    cp -f "$_img" "$_base/state/dtbo/local.img" 2>/dev/null
    return 0
  fi

  _slot=$(getprop ro.boot.slot_suffix)
  _slot=${_slot#_}
  [ -z "$_slot" ] && _slot=b
  _devc="/dev/block/by-name/dtbo_$_slot"
  _fsz=$(stat -c %s "$_img" 2>/dev/null)
  _cur=""
  if [ -e "$_devc" ] && [ -n "$_fsz" ]; then
    _cur=$(head -c "$_fsz" "$_devc" 2>/dev/null | sha256sum | awk '{print $1}')
  fi
  _want=$(sha256sum "$_img" 2>/dev/null | awk '{print $1}')

  if [ -n "$_cur" ] && [ "$_cur" = "$_want" ]; then
    bt_print " - DTBO: 当前槽 dtbo_$_slot 已是解容版，无需刷入"
    echo "already" > "$_base/state/dtbo_choice" 2>/dev/null
    cp -f "$_img" "$_base/state/dtbo/local.img" 2>/dev/null
    return 0
  fi

  case "${BT_DTBO_CHOICE:-ask}" in
    flash) _ch=up ;;
    skip)  _ch=down ;;
    *)
      bt_print " - DTBO: 音量上键 (+) 刷入 / 音量下键 (-) 跳过"
      BT_KEY_RESULT=skip
      bt_key_choice 30 "刷入" "跳过"
      _ch="$BT_KEY_RESULT"
      ;;
  esac
  case "$_ch" in
    up)
      bt_print "  → 已选择：刷入解容 DTBO"
      if bt_flash_dtbo "$_img" "$_slot"; then
        echo "flashed" > "$_base/state/dtbo_choice" 2>/dev/null
      else
        echo "failed" > "$_base/state/dtbo_choice" 2>/dev/null
        bt_print "    镜像已保留，可在 WebUI「DTBO 工具」里重试"
      fi
      cp -f "$_img" "$_base/state/dtbo/local.img" 2>/dev/null
      ;;
    *)
      bt_print "  → 已跳过刷入 DTBO"
      echo "later" > "$_base/state/dtbo_choice" 2>/dev/null
      ;;
  esac
}

bt_install() {
  mkdir -p "$MODDIR/state" 2>/dev/null
  bt_kill_old
  bt_detect_device

  if [ "$BT_SUPPORTED" = "1" ]; then
    bt_print " - 电池解容：支持 $BT_NAME ($BT_CODE)"
  else
    bt_print " "
    bt_print " - 电池解容：不支持该机型解容"
    bt_print "   当前设备 $BT_MODEL (dev=$BT_DEV)"
    bt_print "   已跳过解容流程，仅安装 热炸了工具箱"
  fi

  bt_migrate
  bt_deploy_payload

  if [ "$BT_SUPPORTED" = "1" ]; then
    bt_set_kv dev_code "$BT_CODE"
    bt_dtbo_flow
  else
    bt_set_kv dev_code unsupported
    bt_set_kv unlock 0
    bt_set_kv cloud_guard 0
    bt_set_kv freepps 0
        rm -rf "$MODDIR/state" 2>/dev/null
  fi
}

bt_service_start() {
  [ "$IS_UNSUPPORTED" = "1" ] && return 0
  _i=0
  while [ "$(getprop sys.boot_completed)" != "1" ] && [ "$_i" -lt 90 ]; do
    sleep 2
    _i=$((_i + 1))
  done
  _u=$(cfg_get unlock 1)
  if [ "$_u" = "1" ]; then
    _st=$(sh "$MODDIR/scripts/battery/battery_baa.sh" check 2>/dev/null)
    case "$_st" in
      active) log "service: baa active" ;;
      *) baa_refresh_src >/dev/null 2>>"$BTLOG"; sh "$MODDIR/scripts/battery/battery_baa.sh" mount >>"$BTLOG" 2>&1 ;;
    esac
  else
    sh "$MODDIR/scripts/battery/battery_baa.sh" umount >>"$BTLOG" 2>&1
  fi
  if [ "$_u" = "1" ] && [ "$(cfg_get fv_guard 1)" = "1" ]; then
    sh "$MODDIR/scripts/battery/battery_fv.sh" start >>"$BTLOG" 2>&1
  else
    sh "$MODDIR/scripts/battery/battery_fv.sh" stop >>"$BTLOG" 2>&1
  fi
  _ps=$(pss_state)
  if [ ! -f "$BTSTATE/pss_initial" ] && [ -n "$_ps" ]; then
    echo "$_ps" > "$BTSTATE/pss_initial" 2>/dev/null
  fi
  if [ "$(cfg_get pss_disable 1)" = "1" ]; then
    _pl=$(cfg_get pss_low_soc 0)
    case "$_pl" in ''|*[!0-9]*) _pl=0 ;; esac
    if [ "$_pl" -gt 0 ] 2>/dev/null; then
      pss_guard_tick
    elif [ "$_ps" != "disabled" ]; then
      pm disable "$PSS" >>"$BTLOG" 2>&1
      echo 1 > "$BTSTATE/pss_disabled_by_module" 2>/dev/null
      rm -f "$BTSTATE/pss_dynamic" 2>/dev/null
    fi
  elif [ "$_ps" = "disabled" ] && [ "$(cat "$BTSTATE/pss_disabled_by_module" 2>/dev/null)" = "1" ]; then
    pm enable "$PSS" >>"$BTLOG" 2>&1
    rm -f "$BTSTATE/pss_disabled_by_module" 2>/dev/null
  fi
  cycle_real_capture
  _cf=$(cfg_get cycle_fake "")
  if [ -n "$_cf" ]; then
    _cur=$(cat "$CYCLE_NODE" 2>/dev/null)
    [ -n "$_cur" ] && [ "$_cur" != "$_cf" ] && { chmod 666 "$CYCLE_NODE" 2>/dev/null; echo "$_cf" > "$CYCLE_NODE" 2>/dev/null; }
    if [ -e "$CYCLE_NODE2" ]; then
      _cur2=$(cat "$CYCLE_NODE2" 2>/dev/null)
      [ -n "$_cur2" ] && [ "$_cur2" != "$_cf" ] && { chmod 666 "$CYCLE_NODE2" 2>/dev/null; echo "$_cf" > "$CYCLE_NODE2" 2>/dev/null; }
    fi
    sh "$MODDIR/scripts/battery/battery_cycle.sh" start >>"$BTLOG" 2>&1
  else
    sh "$MODDIR/scripts/battery/battery_cycle.sh" stop >>"$BTLOG" 2>&1
  fi
  xbt_kill '/core/scripts/battery/battery_cloud\.sh watch' '/core/scripts/battery/battery_cloud.sh watch'
  ( setsid sh "$MODDIR/scripts/battery/battery_cloud.sh" watch >/dev/null 2>&1 < /dev/null & )
  sh "$MODDIR/scripts/battery/battery_freepps.sh" boot >>"$BTLOG" 2>&1
  rm -f "$BTSTATE/inf_settle_ts" "$BTSTATE/inf_selfcheck_ts" "$BTSTATE/cg_last_write_ts" "$BTSTATE/cg_gap_log_ts" 2>/dev/null
  rm -f "$BTSTATE/inf_settled" "$BTSTATE/inf_settle_fail" 2>/dev/null
  _log_sz=$(wc -c < "$BTLOG" 2>/dev/null)
  case "$_log_sz" in
    ''|*[!0-9]*) ;;
    *) [ "$_log_sz" -gt 2097152 ] && { tail -n 10000 "$BTLOG" > "$BTLOG.rot" 2>/dev/null; mv -f "$BTLOG.rot" "$BTLOG" 2>/dev/null; } ;;
  esac
  return 0
}

bt_uninstall() {
  [ -f "$BTCONF" ] || return 0
  if grep -q '^dev_code=unsupported' "$BTCONF" 2>/dev/null; then
    return 0
  fi
  _bk="/sdcard/Download/HyperOS_XJ_battery_uninstall_$(date +%Y%m%d_%H%M%S)"
  mkdir -p "$_bk" 2>/dev/null
  cp -f "$BTCONF" "$_bk/" 2>/dev/null
  for _f in direct_current_defaults direct_control_defaults last_real_cycle.txt fv_default fv_default_src pss_initial; do
    [ -f "$BTSTATE/$_f" ] && cp -f "$BTSTATE/$_f" "$_bk/" 2>/dev/null
  done
  [ -d "$BTSTATE/cloud_quarantine" ] && cp -a "$BTSTATE/cloud_quarantine" "$_bk/" 2>/dev/null
  sh "$MODDIR/scripts/battery/battery_baa.sh" umount 2>/dev/null
  setprop ctl.restart batteryantiaging 2>/dev/null
  sh "$MODDIR/scripts/battery/battery_fv.sh" stop 2>/dev/null
  sh "$MODDIR/scripts/battery/battery_cycle.sh" stop 2>/dev/null
  for _pat in '/core/scripts/battery/battery_charge\.sh' '/core/scripts/battery/battery_watchdog\.sh' '/core/scripts/battery/battery_apl\.sh' '/core/scripts/battery/battery_cloud\.sh' '/core/scripts/battery/battery_fv\.sh' '/core/scripts/battery/battery_fv_handler\.sh' '/core/scripts/battery/battery_freepps' '/core/bin/freepps'; do
    xbt_kill "$_pat" "$_pat"
  done
  restore_current_limit 2>/dev/null
  restore_control_limit 2>/dev/null
  _th_done=0
  for _th in /sys/class/xm_power/charger/charger_thermal/wired_thermal_remove /sys/class/xm_power/charger/charger_thermal/wireless_thermal_remove; do
    [ -e "$_th" ] || continue
    _cur=$(cat "$_th" 2>/dev/null)
    if [ "$_cur" = "1" ]; then
      chmod 664 "$_th" 2>/dev/null
      echo 0 > "$_th" 2>/dev/null && _th_done=1
    fi
  done
  _fvd=$(cat "$BTSTATE/fv_default" 2>/dev/null)
  _fvsrc=$(cat "$BTSTATE/fv_default_src" 2>/dev/null)
  case "$_fvd" in
    ''|*[!0-9]*) ;;
    *)
      if [ "$_fvd" = "0" ] && [ "$_fvsrc" != "stock" ]; then _fvd=40; fi
      [ -e "$FV_NODE" ] && echo "$_fvd" > "$FV_NODE" 2>/dev/null
      ;;
  esac
  _tgt=""
  for _s in "$(cat "$CYCLE_REAL_NODE" 2>/dev/null)" "$(cat "$CYCLE_REAL_FILE" 2>/dev/null)" "$(cat "$CYCLE_NODE" 2>/dev/null)" "$(cat "$CYCLE_NODE2" 2>/dev/null)"; do
    case "$_s" in ''|*[!0-9]*) continue ;; esac
    if [ -z "$_tgt" ] || [ "$_s" -gt "$_tgt" ] 2>/dev/null; then _tgt="$_s"; fi
  done
  if [ -n "$_tgt" ]; then
    for _cn in "$CYCLE_NODE" "$CYCLE_NODE2"; do
      [ -e "$_cn" ] || continue
      _cur=$(cat "$_cn" 2>/dev/null)
      if [ "$_cur" != "$_tgt" ]; then chmod 666 "$_cn" 2>/dev/null; echo "$_tgt" > "$_cn" 2>/dev/null; fi
    done
  fi
  if [ "$(cat "$BTSTATE/pss_disabled_by_module" 2>/dev/null)" = "1" ]; then
    pm enable "$PSS" 2>/dev/null
  elif [ "$(cat "$BTSTATE/pss_initial" 2>/dev/null)" = "enabled" ]; then
    pm enable "$PSS" 2>/dev/null
  fi
  for _pv in /sys/class/qcom-battery/pd_verifed /sys/class/Charging_Adapter/pd_adapter/usbpd_verifed /sys/class/power_supply/usb/pd_verifed; do
    [ -e "$_pv" ] || continue
    chmod 664 "$_pv" 2>/dev/null
    echo 0 > "$_pv" 2>/dev/null
  done
  if [ -d /data/adb/modules/freepps ]; then
    rm -f /data/adb/modules/freepps/free 2>/dev/null
    if [ ! -f /data/adb/modules/freepps/module.prop ] && [ ! -f /data/adb/modules/freepps/service.sh ]; then
      rmdir /data/adb/modules/freepps 2>/dev/null
    fi
  fi
  _qd="$BTSTATE/cloud_quarantine"
  if [ -d "$_qd" ]; then
    for _f in "$_qd"/*; do
      [ -e "$_f" ] || continue
      _b=$(basename "$_f")
      case "$_b" in _sources.log) continue ;; esac
      _src=$(grep -F "${_b}|" "$_qd/_sources.log" 2>/dev/null | tail -n 1 | cut -d'|' -f2-)
      _orig=$(echo "$_b" | sed -E 's/^[0-9]{8}_[0-9]{6}__([0-9]+__)?//')
      if [ -n "$_src" ] && [ -d "$(dirname "$_src")" ] && [ ! -e "$_src" ]; then
        mv "$_f" "$_src" 2>/dev/null && continue
      fi
      for _d in /mnt/vendor/persist/charger/batteryantiaging/cloud_config /data/vendor/batteryantiaging/cloud_config; do
        [ -d "$_d" ] && mv "$_f" "$_d/$_orig" 2>/dev/null && break
      done
    done
  fi
  rm -f "$BTSTATE"/*.pid "$BTSTATE"/thermal_prev "$BTSTATE"/thermal_restore_active 2>/dev/null
  rm -rf "$BTSTATE/cloud_quarantine" 2>/dev/null
  return 0
}

bt_post_fs_data() {
  [ "$IS_UNSUPPORTED" = "1" ] && return 0
  rm -f /data/local/tmp/xt_fv_guard.pid "$MODDIR/state/fv_guard.pid" 2>/dev/null
  if [ "$(cfg_get unlock 1)" = "1" ]; then
    baa_refresh_src >/dev/null 2>>"$BTLOG"
    sh "$MODDIR/scripts/battery/battery_baa.sh" mount >>"$BTLOG" 2>&1
  fi
  if [ "$(cfg_get cloud_guard 1)" = "1" ]; then
    sh "$MODDIR/scripts/battery/battery_cloud.sh" early >>"$BTLOG" 2>&1
  fi
  return 0
}
