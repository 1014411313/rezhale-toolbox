#!/system/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
MODDIR=${MODDIR:-/data/adb/modules/rezhale_toolbox}
K5DIR="$MODDIR/core"
XJ_READONLY=1
export XJ_READONLY
. "$DIR/lib/env.sh"
unset XJ_READONLY
. "$DIR/lib/data.sh"
. "$DIR/lib/rear.sh"

usage() { echo "用法: xjctl.sh status|read|sysinfo|detect|power|thermal|battery|setting|bypass|rear|dtbo|log|diag|apply"; }

k5_run() (
  MODDIR="$K5DIR"; MODPATH="$K5DIR"; export MODDIR MODPATH
  [ -d "$K5DIR" ] || { echo "工具箱 运行目录不存在" >&2; return 1; }
  case "$1" in
    thermal) shift; exec sh "$K5DIR/scripts/thermal_core.sh" "$K5DIR" "$@" ;;
    power) shift; exec sh "$K5DIR/scripts/charge_power.sh" "$@" ;;
    unlock) shift; exec sh "$K5DIR/scripts/battery/battery_unlock.sh" "$@" ;;
    pss) shift; exec sh "$K5DIR/scripts/battery/battery_unlock.sh" pssguard "$@" ;;
    cycle) shift; exec sh "$K5DIR/scripts/battery/battery_unlock.sh" cycle "$@" ;;
    pps) shift; exec sh "$K5DIR/scripts/battery/battery_freepps.sh" "$@" ;;
    cloud) shift; exec sh "$K5DIR/scripts/battery/battery_cloud.sh" "$@" ;;
    *) return 2 ;;
  esac
)

k5_json_get() (
  SETTINGS_FILE="$K5DIR/config/settings.json"; CONFDIR="$K5DIR/config"
  . "$K5DIR/lib/common.sh" || return 1
  tc_json_get "$SETTINGS_FILE" "$1"
)

k5_json_valid() (
  _f="$K5DIR/config/settings.json"
  [ -s "$_f" ] || return 1
  SETTINGS_FILE="$_f"; CONFDIR="$K5DIR/config"
  . "$K5DIR/lib/common.sh" || return 1
  tc_settings_valid "$_f" || return 1
  awk '
    /^[[:space:]]*"[A-Za-z_][A-Za-z0-9_]*"[[:space:]]*:/ {
      l=$0; sub(/^[[:space:]]*"/, "", l); k=l; sub(/".*/, "", k)
      sub(/^[^"]*"[[:space:]]*:[[:space:]]*/, "", l); sub(/[[:space:]]*,?[[:space:]]*$/, "", l); v[k]=l
    }
    END {
      modes["default"]=1; modes["unlimited"]=1; modes["level_1"]=1; modes["level_2"]=1; modes["level_3"]=1; modes["level_4"]=1; modes["level_5"]=1
      for (k in modes) { if (substr(v["default_mode"],2,length(v["default_mode"])-2)==k) dm=1; if (substr(v["charge_level"],2,length(v["charge_level"])-2)==k) cm=1; if (substr(v["sleep_level"],2,length(v["sleep_level"])-2)==k) sm=1; if (substr(v["time_level"],2,length(v["time_level"])-2)==k) tm=1; if (substr(v["game_level"],2,length(v["game_level"])-2)==k) gm=1 }
      if (!dm || !cm || !sm || !tm || !gm) bad=1
      p=substr(v["power_mode"],2,length(v["power_mode"])-2)
      if (p !~ /^(inf|p90|p67|fast|mid|slow|custom)$/) bad=1
      w=v["power_custom_w"]+0; if (v["power_custom_w"] !~ /^[0-9]+$/ || w<5 || w>120) bad=1
      if (bad) exit 1
    }
  ' "$_f" 2>/dev/null
)

k5_lock_starttime() {
  _line=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  _line=${_line##*) }
  set -- $_line
  shift 19
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  printf '%s' "$1"
}

k5_lock_boot() {
  _boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
  case "$_boot" in ''|*[!A-Za-z0-9-]*) printf unknown ;; *) printf '%s' "$_boot" ;; esac
}

k5_lock_owner_alive() (
  _owner=$1
  IFS='|' read -r _pid _boot _start _token <<EOF
$_owner
EOF
  case "$_pid:$_boot:$_start:$_token" in
    ''|*[!0-9A-Za-z_.:-]*) return 1 ;;
  esac
  case "$_pid" in ''|*[!0-9]*) return 1 ;; esac
  _current_boot=$(k5_lock_boot)
  if [ "$_boot" != unknown ] && [ "$_current_boot" != unknown ] && [ "$_boot" != "$_current_boot" ]; then
    return 1
  fi
  if [ "$_start" != unknown ]; then
    _current_start=$(k5_lock_starttime "$_pid")
    if [ -n "$_current_start" ]; then
      [ "$_current_start" = "$_start" ]
      return $?
    fi
  fi
  kill -0 "$_pid" 2>/dev/null
)

k5_lock_owner_stale() (
  _owner=$1
  [ -n "$_owner" ] || return 1
  IFS='|' read -r _pid _boot _start _token <<EOF
$_owner
EOF
  case "$_pid:$_boot:$_start:$_token" in
    ''|*[!0-9A-Za-z_.:-]*) return 1 ;;
  esac
  _current_boot=$(k5_lock_boot)
  if [ "$_boot" != unknown ] && [ "$_current_boot" != unknown ] && [ "$_boot" != "$_current_boot" ]; then
    return 0
  fi
  ! k5_lock_owner_alive "$_owner"
)

k5_lock_release() (
  _lock="$K5DIR/config/.settings.lock" _reap="$K5DIR/config/.settings.lock.reap" _token=$1
  [ -n "$_token" ] || return 1
  mkdir "$_reap" 2>/dev/null || return 1
  _rc=0
  if [ "$(cat "$_lock/owner" 2>/dev/null)" = "$_token" ]; then
    _release="$_lock.release.$$"
    if [ ! -e "$_release" ] && mv "$_lock" "$_release" 2>/dev/null; then
      if [ "$(cat "$_release/owner" 2>/dev/null)" = "$_token" ]; then
        rm -f "$_release/owner" 2>/dev/null && rmdir "$_release" 2>/dev/null || _rc=1
      else
        _rc=1
      fi
    else
      _rc=1
    fi
  else
    _rc=1
  fi
  rmdir "$_reap" 2>/dev/null || _rc=1
  return "$_rc"
)

k5_lock_abort() {
  k5_lock_release "$K5_LOCK_TOKEN" >/dev/null 2>&1
  exit 143
}

k5_lock_acquire() {
  _lock="$K5DIR/config/.settings.lock" _reap="$K5DIR/config/.settings.lock.reap"
  _attempt=0 _boot=$(k5_lock_boot) _start=$(k5_lock_starttime "$$")
  [ -n "$_start" ] || _start=unknown
  while [ "$_attempt" -lt 600 ]; do
    if mkdir "$_lock" 2>/dev/null; then
      K5_LOCK_TOKEN="$$|$_boot|$_start|$(date +%s)_$_attempt"
      _owner_tmp="$_lock/owner.tmp.$$"
      if printf '%s\n' "$K5_LOCK_TOKEN" > "$_owner_tmp" 2>/dev/null &&
         mv -f "$_owner_tmp" "$_lock/owner" 2>/dev/null &&
         [ "$(cat "$_lock/owner" 2>/dev/null)" = "$K5_LOCK_TOKEN" ]; then
        return 0
      fi
      rm -f "$_owner_tmp" "$_lock/owner" 2>/dev/null
      rmdir "$_lock" 2>/dev/null
      return 1
    fi
    if [ -d "$_lock" ]; then
      _owner=$(cat "$_lock/owner" 2>/dev/null)
      if k5_lock_owner_stale "$_owner" && mkdir "$_reap" 2>/dev/null; then
        _check=$(cat "$_lock/owner" 2>/dev/null)
        if [ "$_check" = "$_owner" ] && k5_lock_owner_stale "$_check"; then
          _stale="$_lock.stale.$$.$_attempt"
          if [ ! -e "$_stale" ] && mv "$_lock" "$_stale" 2>/dev/null; then
            rm -f "$_stale/owner" 2>/dev/null
            rmdir "$_stale" 2>/dev/null
          fi
        fi
        rmdir "$_reap" 2>/dev/null
      fi
    fi
    sleep 0.1
    _attempt=$((_attempt + 1))
  done
  return 1
}

k5_json_set_many() (
  _cfg="$K5DIR/config/settings.json"
  k5_lock_acquire || { echo "工具箱 配置正在写入或锁状态无法确认" >&2; return 1; }
  trap 'k5_lock_abort' INT TERM HUP
  trap 'k5_lock_release "$K5_LOCK_TOKEN" >/dev/null 2>&1' EXIT
  _lock="$K5DIR/config/.settings.lock"
  k5_json_valid || { echo "工具箱 settings.json 无效，拒绝写入" >&2; return 1; }
  _tmp="$_cfg.tmp.$$"; cp -p "$_cfg" "$_tmp" 2>/dev/null || { rm -f "$_tmp"; return 1; }
  _rc=0
  while [ "$#" -ge 3 ]; do
    _key=$1; _value=$2; _type=$3; shift 3
    case "$_key" in enabled|default_mode|charge_mode|charge_level|sleep_level|time_start|time_end|time_level|game_mode|game_level|game_apps|game_fps|game_bypass|bypass_temp_on|bypass_temp_off|bypass_level|bypass_current|hyperos4|power_on|power_mode|power_custom_w) ;; power_plan_*|no_hitemp_stop|charge_gov|joyose_clean|term_v|charge_cutoff|charge_cutoff_ma) echo "不支持的设置项: $_key" >&2; _rc=2; break ;; *) echo "未知设置项: $_key" >&2; _rc=2; break ;; esac
    case "$_type" in
      bool) case "$_value" in true|false) _json=$_value ;; *) _rc=2; break ;; esac ;;
      num)
        case "$_value" in ''|*[!0-9]*) _rc=2; break ;; esac
        while [ "${#_value}" -gt 1 ] && [ "${_value#0}" != "$_value" ]; do _value=${_value#0}; done
        _json=$_value ;;
      str) _esc=$(printf '%s' "$_value" | sed 's/\\/\\\\/g; s/"/\\"/g') || { _rc=1; break; }; _json="\"$_esc\"" ;;
      *) _rc=2; break ;;
    esac
    case "$_key:$_value" in
      default_mode:*|charge_level:*|sleep_level:*|time_level:*|game_level:*) case "$_value" in default|unlimited|level_1|level_2|level_3|level_4|level_5) ;; *) _rc=2; break ;; esac ;;
      game_apps:*) case "$_value" in *[!A-Za-z0-9_.\|]*) _rc=2; break ;; esac ;;
      time_start:*|time_end:*) case "$_value" in [0-9]|[01][0-9]|2[0-3]) ;; *) _rc=2; break ;; esac ;;
      power_mode:*) case "$_value" in inf|p90|p67|fast|mid|slow|custom) ;; *) _rc=2; break ;; esac ;;
      power_custom_w:*) [ "$_value" -ge 5 ] && [ "$_value" -le 120 ] || { _rc=2; break; } ;;
    esac
    XJ_JSON_KEY="$_key" XJ_JSON_VALUE="$_json" awk '
      { line=$0; if (match(line,/^[[:space:]]*"[^"]+"[[:space:]]*:[[:space:]]*/)) { h=substr(line,RSTART,RLENGTH); k=h; sub(/^[[:space:]]*"/,"",k); sub(/".*/,"",k); if (k==ENVIRON["XJ_JSON_KEY"]) { prefix=substr(line,1,RSTART+RLENGTH-1); rest=substr(line,RSTART+RLENGTH); comma=(rest ~ /,[[:space:]]*$/)?",":""; line=prefix ENVIRON["XJ_JSON_VALUE"] comma; found++ } } print line }
      END { if (found!=1) exit 1 }
    ' "$_tmp" > "$_tmp.next" && mv -f "$_tmp.next" "$_tmp" || { _rc=1; break; }
  done
  [ "$#" -eq 0 ] || _rc=2
  if [ "$_rc" = 0 ]; then
    SETTINGS_FILE="$_tmp" CONFDIR="$K5DIR/config" . "$K5DIR/lib/common.sh"
    tc_settings_valid "$_tmp" || _rc=1
    [ "$_rc" != 0 ] || mv -f "$_tmp" "$_cfg" || _rc=1
  fi
  rm -f "$_tmp" "$_tmp.next" 2>/dev/null
  return "$_rc"
)

k5_json_set() { k5_json_set_many "$1" "$2" "$3"; }
k5_power_tier() (
  _mode=$(k5_json_get power_mode); _mode=${_mode#\"}; _mode=${_mode%\"}
  case "$_mode" in inf) echo inf ;; custom) k5_json_get power_custom_w | tr -d '\"'; echo ;; p90) echo 90 ;; p67) echo 67 ;; fast) echo 40 ;; mid) echo 25 ;; slow) echo 10 ;; *) echo inf ;; esac
)

k5_cfg_get() {
  _v=$(grep -a "^$1=" "$K5DIR/config/battery.conf" 2>/dev/null | tail -n1 | cut -d= -f2-)
  [ -n "$_v" ] && printf '%s' "$_v" || printf '%s' "${2:-}"
}

k5_battery_state() {
  [ -s "$K5DIR/config/battery.conf" ] || { printf unknown; return; }
  _dev=$(grep -a '^dev_code=' "$K5DIR/config/battery.conf" 2>/dev/null | tail -n1 | cut -d= -f2-)
  case "$_dev" in
    xuanyuan|dada|haotian|nezha|myron|annibale|bixi|onyx|popsicle|miro|songyuan|warsaw|pudding|pandora|byron) printf supported ;;
    unsupported) printf unsupported ;;
    *) printf unknown ;;
  esac
}

k5_battery_config_valid() {
  awk -F= '
    NF>=2 && $1 ~ /^[A-Za-z0-9_]+$/ { count[$1]++; val[$1]=substr($0,index($0,"=")+1) }
    END {
      split("unlock fv_guard pss_disable pss_low_soc pss_low_hyst cycle_fake backup_dir power_limit cloud_guard freepps baa_fmt cg_min_write_gap cg_disc_min_sec thermal_ceil dev_code", req, " ")
      for (i in req) if (count[req[i]]!=1) bad=1
      for (i=1;i<=15;i++) if (req[i]!="cycle_fake" && req[i]!="thermal_ceil" && val[req[i]]=="") bad=1
      if (val["unlock"] !~ /^[01]$/ || val["fv_guard"] !~ /^[01]$/ || val["pss_disable"] !~ /^[01]$/ || val["cloud_guard"] !~ /^[01]$/ || val["freepps"] !~ /^[01]$/) bad=1
      if (val["pss_low_soc"] !~ /^[0-9]+$/ || val["pss_low_hyst"] !~ /^[0-9]+$/ || val["cg_min_write_gap"] !~ /^[0-9]+$/ || val["cg_disc_min_sec"] !~ /^[0-9]+$/) bad=1
      if (bad) exit 1
    }
  ' "$K5DIR/config/battery.conf" 2>/dev/null
}

k5_setting_dump() {
  k5_json_valid || { echo "工具箱 settings.json 缺失或无效" >&2; return 1; }
  for _k in enabled default_mode charge_mode charge_level sleep_level time_start time_end time_level game_mode game_level game_apps game_fps game_bypass bypass_temp_on bypass_temp_off bypass_level bypass_current hyperos4; do
    _v=$(k5_json_get "$_k") || return 1
    case "$_v" in true|false) ;; *) _v=${_v#\"}; _v=${_v%\"} ;; esac
    [ -n "$_v" ] || [ "$_k" = game_apps ] || return 1
    printf '%s=%s\n' "$_k" "$_v"
  done
  echo backend=k5
}

status_json() {
  k5_json_valid && _ready=1 || _ready=0
  _bstate=$(k5_battery_state)
  case "$_bstate" in supported) _bs=1; k5_battery_config_valid || _ready=0 ;; unsupported) _bs=0 ;; *) _bs=; _ready=0 ;; esac
  _mode=$(cat "$K5DIR/config/current_mode" 2>/dev/null); [ -n "$_mode" ] || _mode=default
  _default=$(k5_json_get default_mode); _default=${_default#\"}; _default=${_default%\"}
  _power=$(k5_power_tier)
  _unlock=$(k5_cfg_get unlock 0); _cloud=$(k5_cfg_get cloud_guard 0); _pss=$(k5_cfg_get pss_disable 0); _cycle=$(k5_cfg_get cycle_fake "")
  _freepps=0; _freepps_supported=0
  _pps_reason="FreePPS 状态检查失败，已按不可用处理"
  _pps_status=$(k5_run pps status 2>/dev/null); _pps_rc=$?
  if [ "$_pps_rc" = 0 ]; then
    _pps_available=; _pps_reported_reason=
    while IFS= read -r _line; do
      case "$_line" in
        available=*) _pps_available=${_line#available=} ;;
        reason=*) _pps_reported_reason=${_line#reason=} ;;
      esac
    done <<EOF
$_pps_status
EOF
    if [ "$_pps_available" = 0 ] && [ -n "$_pps_reported_reason" ]; then
      _pps_reason=$_pps_reported_reason
    elif [ "$_pps_available" = 1 ]; then
      _pps_reason="FreePPS 状态与本测试包的禁用策略冲突，已按不可用处理"
    fi
  fi
  if [ "$_bstate" != unsupported ] && { [ "$_bs" != 1 ] || ! k5_battery_config_valid; }; then _unlock=; _cloud=; _pss=; _cycle=; fi
  _apl=0; _pid=$(cat "$K5DIR/state/apl.pid" 2>/dev/null)
  case "$_pid" in ''|*[!0-9]*) ;; *) kill -0 "$_pid" 2>/dev/null && tr '\000' '\n' < "/proc/$_pid/cmdline" 2>/dev/null | grep -Fxq "$K5DIR/scripts/battery/battery_apl.sh" && _apl=1 ;; esac
  _bypass=$(cat "$K5DIR/config/bypass_manual" 2>/dev/null); [ "$_bypass" = 1 ] || _bypass=0
  {
    ( XJ_READONLY=1; export XJ_READONLY; data_read ) 2>/dev/null | while IFS= read -r _l; do _k=${_l%%=*}; _v=${_l#*=}; js_line "$_k" "$_v" str; done
    if [ "$_ready" = 1 ]; then js_line backend k5 str; else js_line backend invalid str; fi
    js_line ready "$_ready" str
    js_line battery_supported "$_bs" str
    js_line thermal_mode "$_mode" str
    js_line thermal_default "$_default" str
    js_line power_tier "$_power" str
    js_line unlock "$_unlock" str
    js_line freepps "$_freepps" str
    js_line freepps_supported "$_freepps_supported" str
    js_line freepps_reason "$_pps_reason" str
    js_line cloud_guard "$_cloud" str
    js_line pss_disable "$_pss" str
    js_line apl_enable "$_apl" str
    js_line cycle_fake "$_cycle" str
    js_line bypass_manual "$_bypass" str
    js_line rearscreen "$(cfg_get rearscreen 0)" str
    js_line rearscreen_supported "$(XJ_READONLY=1 subscreen_supported_cached)" str
    js_line module_version "$(mod_version)" str
    js_line kernel "$(uname -r 2>/dev/null)" str
    js_line date "$(date +%F)" str
  } | js_emit
}

case "${1:-}" in
  status) status_json ;;
  read) XJ_READONLY=1 data_read ;;
  sysinfo) data_sysinfo ;;
  detect) XJ_READONLY=; data_detect >/dev/null ;;
  power)
    case "${2:-}" in
      get) k5_power_tier ;;
      set)
        _v=${3:-}
        case "$_v" in
          inf) k5_json_set_many power_on true bool power_mode inf str || exit $? ;;
          ''|*[!0-9]*) echo "非法功率上限: $_v" >&2; exit 2 ;;
          *)
            while [ "${#_v}" -gt 1 ] && [ "${_v#0}" != "$_v" ]; do _v=${_v#0}; done
            case "$_v" in [5-9]|[1-9][0-9]|1[01][0-9]|120) ;; *) echo "功率必须是 inf 或 5..120" >&2; exit 2 ;; esac
            k5_json_set_many power_on true bool power_mode custom str power_custom_w "$_v" num || exit $? ;;
        esac
        k5_run power apply || exit $?; echo "saved=$_v" ;;
      status) k5_run power status ;;
      restore) k5_json_set power_on false bool || exit $?; k5_run power off ;;
      *) usage; exit 9 ;;
    esac ;;
  thermal)
    case "${2:-}" in
      get) k5_json_get default_mode | tr -d '\"'; echo ;;
      set) case "${3:-}" in default|unlimited|level_1|level_2|level_3|level_4|level_5) ;; *) echo "非法温控档位" >&2; exit 2 ;; esac; k5_json_set default_mode "$3" str || exit $?; k5_run thermal tick || exit $?; echo "$3" ;;
      gov) echo "不支持旧 charge_gov；工具箱 不接受该设置" >&2; exit 2 ;;
      status) k5_run thermal status ;;
      *) usage; exit 9 ;;
    esac ;;
  battery)
    case "${2:-}" in
      unlock) case "${3:-}" in on|off) k5_run unlock "${3}" ;; status|'') k5_run unlock status ;; *) exit 9 ;; esac ;;
      pss) case "${3:-}" in on) k5_run pss on ;; off) k5_run pss off ;; status|'') k5_run unlock status ;; *) exit 9 ;; esac ;;
      pps) case "${3:-}" in on|off|restore|status) k5_run pps "${3}" ;; *) k5_run pps status ;; esac ;;
      cloud) case "${3:-}" in on|off|status) k5_run cloud "${3}" ;; *) k5_run cloud status ;; esac ;;
      cycle) case "${3:-}" in get|'') k5_run cycle ;; clear) k5_run cycle clear ;; *) k5_run cycle "${3}" ;; esac ;;
      apl) echo "工具箱 不支持旧版 APL 开关；APL 由 工具箱 充电控制管理" >&2; exit 2 ;;
      cutoff|volt|joyose|health) echo "工具箱 不支持 battery ${2}" >&2; exit 2 ;;
      status) k5_run unlock status ;;
      *) usage; exit 9 ;;
    esac ;;
  setting)
    case "${2:-}" in
      get) k5_json_get "${3:-}" | tr -d '\"'; echo ;;
      dump) k5_setting_dump ;;
      set)
        _k=${3:-}; _v=${4:-}
        case "$_k" in
          time_start|time_end|game_fps|bypass_temp_on|bypass_temp_off|bypass_level|bypass_current) _type=num ;;
          enabled|charge_mode|game_mode|game_bypass|hyperos4|power_on) _type=bool ;;
          default_mode|charge_level|sleep_level|time_level|game_level|game_apps|power_mode) _type=str ;;
          power_custom_w) _type=num ;;
          *) k5_json_set "$_k" "$_v" str; exit $? ;;
        esac
        k5_json_set "$_k" "$_v" "$_type" ;;
      *) usage; exit 9 ;;
    esac ;;
  bypass)
    case "${2:-}" in
      on) printf '1' > "$K5DIR/config/bypass_manual.tmp.$$" && mv -f "$K5DIR/config/bypass_manual.tmp.$$" "$K5DIR/config/bypass_manual" ;;
      off) rm -f "$K5DIR/config/bypass_manual" ;;
      status) [ "$(cat "$K5DIR/config/bypass_manual" 2>/dev/null)" = 1 ] && echo on || echo off ;;
      *) usage; exit 9 ;;
    esac ;;
  rear)
    case "${2:-}" in
      on) rear_enable ;;
      off) cfg_set rearscreen 0 || exit 1; rear_stop ;;
      status) rear_status ;;
      set)
        shift 2; [ $# -gt 0 ] || exit 2
        for _kv do
          case "$_kv" in *=*) ;; *) exit 2 ;; esac
          _k=${_kv%%=*}; _v=${_kv#*=}
          case "$_k" in
            fields) case "$_v" in ''|*[!a-z_,]*) exit 2 ;; esac; cfg_set rear_fields "$_v" || exit 1 ;;
            font_scale) case "$_v" in 0.85|1.0|1.2) ;; *) exit 2 ;; esac; cfg_set rear_font_scale "$_v" || exit 1 ;;
            accent) case "$_v" in \#[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]) ;; *) exit 2 ;; esac; cfg_set rear_accent "$_v" || exit 1 ;;
            bg) case "$_v" in ''|color:\#[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]) cfg_set rear_bg "$_v" || exit 1 ;; image:/*) _p=${_v#image:}; case "$_p" in *[!:/A-Za-z0-9_.-]*) exit 2 ;; esac; cfg_set rear_bg "$_v" || exit 1 ;; *) exit 2 ;; esac ;;
            *) echo "未知背屏设置项" >&2; exit 2 ;;
          esac
        done
        if [ "$(cfg_get rearscreen 0)" = 1 ]; then rear_push_config || exit $?; fi
        ;;
      *) usage; exit 9 ;;
    esac ;;
  dtbo)
    . "$DIR/lib/dtbo.sh"; _cmd=${2:-}; [ $# -ge 2 ] || exit 9; shift 2
    case "$_cmd" in status) dtbo_status "$@" ;; backup) dtbo_backup "$@" ;; backups) dtbo_backup_list "$@" ;; preflight) dtbo_preflight "$@" ;; flash) dtbo_flash "$@" ;; restore) dtbo_restore "$@" ;; download) dtbo_download "$@" ;; haslocal) dtbo_haslocal "$@" ;; resolve) dtbo_resolve "$@" ;; flashlocal) dtbo_flashlocal "$@" ;; list) dtbo_scan_list "$@" ;; dirs) dtbo_dirs_show "$@" ;; adddir) dtbo_dirs_add "$@" ;; deldir) dtbo_dirs_del "$@" ;; *) usage; exit 9 ;; esac ;;
  log) . "$DIR/lib/diag.sh"; diag_log "${2:-200}" ;;
  diag) [ "${2:-}" = pack ] || exit 9; . "$DIR/lib/diag.sh"; diag_pack ;;
  update) echo "更新检查暂不可用" >&2; exit 2 ;;
  apply) k5_run thermal tick ;;
  selfcheck) echo "SKIP: 旧版自检绑定旧控制引擎；请查看工具箱诊断日志"; exit 3 ;;
  help|'') usage ;;
  *) usage; exit 9 ;;
esac
