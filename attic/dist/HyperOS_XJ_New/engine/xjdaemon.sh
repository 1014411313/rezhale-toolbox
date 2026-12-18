#!/system/bin/sh
# engine/xjdaemon.sh — 引擎唯一常驻进程。一个循环包掉：
#   采样 → 温控场景判定 → 旁路 → 功率档 → 电池守卫 → 背屏喂数 → 状态快照。

DIR=$(cd "$(dirname "$0")" && pwd)
. "$DIR/lib/env.sh"
. "$DIR/lib/data.sh"
. "$DIR/lib/power.sh"
. "$DIR/lib/thermal.sh"
. "$DIR/lib/rear.sh"
. "$DIR/lib/battery.sh"
. "$DIR/lib/pps.sh"
. "$DIR/lib/apl.sh"
. "$DIR/lib/diag_log.sh"
. "$DIR/lib/retention.sh"

# 电池子系统（BAA/PSS/fv/cycle/volt/cloud/APL）存在时，其守护负责这些节点；
# 引擎只保留功率/温控/背屏，避免两边同时写 cycle/fv/term/pd_verifed。
if [ -f "$MODDIR/battery/scripts/fv_guard.sh" ] && [ -f "$MODDIR/battery/service.sh" ]; then
  BT_GUARDS_EXTERNAL=1
else
  BT_GUARDS_EXTERNAL=0
fi

POLL_INTERVAL=$(profile_get poll_interval 5)
FG_INTERVAL=$(profile_get foreground_interval 10)
CHARGE_INTERVAL=$(profile_get charge_interval 1)

LOCKDIR="$STATE/daemon.lock.d"
LOCKFILE=/data/adb/rezhale_toolbox.daemon.write.lock
INSTANCE_LOCKFILE="$STATE/daemon.instance.lock"
UNINSTALLING="$STATE/uninstalling"
LOCK_KIND=
LOCK_BIN=
LOCK_PROBE_OK=

proc_starttime() {
  local stat_line
  stat_line=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  stat_line=${stat_line##*) }
  set -- $stat_line
  shift 19
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  printf '%s' "$1"
}

process_matches_script() {
  local pid="$1" expected="$2" start="$3" cmdline current_start
  case "$pid" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$pid" 2>/dev/null || return 1
  cmdline=$(tr '\000' ' ' < "/proc/$pid/cmdline" 2>/dev/null) || return 1
  case "$cmdline" in *"$expected"*) ;; *) return 1 ;; esac
  [ -z "$start" ] && return 0
  current_start=$(proc_starttime "$pid") || return 1
  [ "$current_start" = "$start" ]
}

flock_fd() {
  local fd="$1"
  shift
  case "$LOCK_KIND:$fd" in
    direct:8) "$LOCK_BIN" "$@" 8>&8 ;;
    direct:9) "$LOCK_BIN" "$@" 9>&9 ;;
    busybox:8) "$LOCK_BIN" flock "$@" 8>&8 ;;
    busybox:9) "$LOCK_BIN" flock "$@" 9>&9 ;;
    *) return 1 ;;
  esac
}

flock_probe() {
  (
  local probe="$1"
  exec 9>"$probe" || return 1
  flock_fd 9 -n 9 || { exec 9>&-; return 1; }
  sh -c 'IFS=" " read -r pid rest < /proc/self/stat || exit 1
    [ "$(readlink /proc/$pid/fd/9 2>/dev/null)" = "$1" ] || exit 1
    grep -q "lock:.*FLOCK.*WRITE" /proc/$pid/fdinfo/9 2>/dev/null' sh "$probe" 9>&9 || {
    flock_fd 9 -u 9 >/dev/null 2>&1
    exec 9>&-
    return 1
  }
  ( exec 8>"$probe" || exit 1; flock_fd 8 -n 8 ) >/dev/null 2>&1 && {
    flock_fd 9 -u 9 >/dev/null 2>&1
    exec 9>&-
    return 1
  }
  flock_fd 9 -u 9 >/dev/null 2>&1 || { exec 9>&-; return 1; }
  exec 9>&-
  exec 9>"$probe" || return 1
  flock_fd 9 -n 9 || { exec 9>&-; return 1; }
  flock_fd 9 -u 9 >/dev/null 2>&1 || { exec 9>&-; return 1; }
  exec 9>&-
  exec 8>"$probe" || return 1
  flock_fd 8 -n 8 || { exec 8>&-; return 1; }
  sh -c 'IFS=" " read -r pid rest < /proc/self/stat || exit 1
    [ "$(readlink /proc/$pid/fd/8 2>/dev/null)" = "$1" ] || exit 1
    grep -q "lock:.*FLOCK.*WRITE" /proc/$pid/fdinfo/8 2>/dev/null' sh "$probe" 8>&8 || {
    flock_fd 8 -u 8 >/dev/null 2>&1
    exec 8>&-
    return 1
  }
  ( exec 9>"$probe" || exit 1; flock_fd 9 -n 9 ) >/dev/null 2>&1 && {
    flock_fd 8 -u 8 >/dev/null 2>&1
    exec 8>&-
    return 1
  }
  flock_fd 8 -u 8 >/dev/null 2>&1 || { exec 8>&-; return 1; }
  exec 8>&-
  exec 8>"$probe" || return 1
  flock_fd 8 -n 8 || { exec 8>&-; return 1; }
  flock_fd 8 -u 8 >/dev/null 2>&1 || { exec 8>&-; return 1; }
  exec 8>&-
  )
}

find_flock() {
  if [ -n "$LOCK_PROBE_OK" ]; then
    case "$LOCK_KIND" in
      direct|busybox)
        [ -n "$LOCK_BIN" ] && [ "$LOCK_PROBE_OK" = "$LOCK_KIND:$LOCK_BIN" ] && return 0
        ;;
    esac
    LOCK_PROBE_OK=
    LOCK_KIND=
    LOCK_BIN=
    return 1
  fi
  local probe="$STATE/.flock-probe.$$"
  LOCK_KIND=
  LOCK_BIN=
  mkdir -p "$STATE" || return 1
  : > "$probe" 2>/dev/null || return 1
  if command -v flock >/dev/null 2>&1; then
    LOCK_KIND=direct
    LOCK_BIN=$(command -v flock)
    flock_probe "$probe" >/dev/null 2>&1 && { LOCK_PROBE_OK="$LOCK_KIND:$LOCK_BIN"; rm -f "$probe"; return 0; }
    LOCK_KIND=
    LOCK_BIN=
  fi
  for LOCK_BIN in /data/adb/magisk/busybox /data/adb/ksu/bin/busybox; do
    [ -x "$LOCK_BIN" ] || continue
    "$LOCK_BIN" flock --help >/dev/null 2>&1 || continue
    LOCK_KIND=busybox
    flock_probe "$probe" >/dev/null 2>&1 && { LOCK_PROBE_OK="$LOCK_KIND:$LOCK_BIN"; rm -f "$probe"; return 0; }
  done
  if command -v busybox >/dev/null 2>&1; then
    LOCK_BIN=$(command -v busybox)
    if "$LOCK_BIN" flock --help >/dev/null 2>&1; then
      LOCK_KIND=busybox
      flock_probe "$probe" >/dev/null 2>&1 && { LOCK_PROBE_OK="$LOCK_KIND:$LOCK_BIN"; rm -f "$probe"; return 0; }
    fi
  fi
  rm -f "$probe" 2>/dev/null
  LOCK_KIND=
  LOCK_BIN=
  return 1
}

shell_pid() {
  local rest
  IFS=' ' read -r XJ_SHELL_PID rest < /proc/self/stat || return 1
  case "$XJ_SHELL_PID" in ''|*[!0-9]*) return 1 ;; esac
}

lock_fd_owned() {
  local expected="${1:-$LOCKFILE}" fd=9 target pid
  [ "$expected" != "$INSTANCE_LOCKFILE" ] || fd=8
  shell_pid || return 1
  pid="$XJ_SHELL_PID"
  target=$(readlink "/proc/$pid/fd/$fd" 2>/dev/null) || return 1
  [ "$target" = "$expected" ] || return 1
  grep -q 'lock:.*FLOCK.*WRITE' "/proc/$pid/fdinfo/$fd" 2>/dev/null
}

writer_lock_acquire() {
  find_flock || { log "flock unavailable; node writes skipped"; return 1; }
  mkdir -p "${LOCKFILE%/*}" 2>/dev/null || return 1
  exec 9>"$LOCKFILE" || return 1
  flock_fd 9 -n 9 || { LOCK_PROBE_OK=; exec 9>&-; return 1; }
  lock_fd_owned "$LOCKFILE" || { writer_lock_release; LOCK_PROBE_OK=; return 1; }
}

writer_lock_release() {
  flock_fd 9 -u 9 2>/dev/null || LOCK_PROBE_OK=
  exec 9>&-
}

run_locked() {
  local mode="$1" tries=0 result_file rc lockfile
  shift
  if [ "$mode" = uninstall ]; then
    [ -e "$UNINSTALLING" ] || return 3
  elif [ "$mode" = ctl ] && [ "${XJ_UNINSTALL_RESTORE:-0}" = 1 ]; then
    [ -e "$UNINSTALLING" ] || return 3
  else
    [ ! -e "$UNINSTALLING" ] || return 3
  fi
  find_flock || { log "flock unavailable; node writes skipped"; return 1; }
  lockfile="$LOCKFILE"
  [ "$mode" != daemon ] || lockfile="$INSTANCE_LOCKFILE"
  mkdir -p "$STATE" "$LOCKDIR" "${lockfile%/*}" 2>/dev/null || return 1
  if [ "$mode" != uninstall ]; then
    if [ "$mode" = daemon ]; then
      exec 8>"$lockfile" || return 1
      flock_fd 8 -n 8 || { exec 8>&-; return 1; }
      sh "$DIR/xjdaemon.sh" --locked "$mode" "$@" 8>&8
      rc=$?
      flock_fd 8 -u 8 2>/dev/null
      exec 8>&-
      return "$rc"
    fi
    exec 9>"$lockfile" || return 1
    flock_fd 9 -n 9 || { exec 9>&-; return 1; }
    sh "$DIR/xjdaemon.sh" --locked "$mode" "$@" 9>&9
    rc=$?
    flock_fd 9 -u 9 2>/dev/null
    exec 9>&-
    return "$rc"
  fi
  result_file="$STATE/uninstall.lock-acquired.$$"
  while [ "$tries" -lt 45 ]; do
    rm -f "$result_file" 2>/dev/null
    (
      exec 8>"$INSTANCE_LOCKFILE" || exit 1
      flock_fd 8 -n 8 || exit 1
      exec 9>"$LOCKFILE" || exit 1
      flock_fd 9 -n 9 || exit 1
      XJ_LOCK_ACQUIRED_FILE="$result_file" sh "$DIR/xjdaemon.sh" --locked uninstall 8>&8 9>&9
    )
    rc=$?
    if [ -e "$result_file" ]; then
      rm -f "$result_file" 2>/dev/null
      return "$rc"
    fi
    [ ! -e "$UNINSTALLING" ] || sleep 1
    tries=$((tries + 1))
  done
  rm -f "$result_file" 2>/dev/null
  log "uninstall wait for node writer timed out (${tries}s)"
  return 1
}

lock_owner_publish() {
  local start boot_id tmp
  start=$(proc_starttime "$$") || return 1
  boot_id=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
  [ -n "$boot_id" ] || boot_id=unknown
  tmp="$STATE/daemon.owner.tmp.$$"
  printf '%s\n%s\n%s\n%s\n' "$$" "$start" "$boot_id" "$DIR/xjdaemon.sh" > "$tmp" 2>/dev/null || return 1
  mv -f "$tmp" "$STATE/daemon.owner" 2>/dev/null || { rm -f "$tmp"; return 1; }
  printf '%s\n' "$$" > "$STATE/daemon.pid" 2>/dev/null || return 1
  printf '%s\n' "$$" > "$LOCKDIR/pid" 2>/dev/null || return 1
}

lock_owner_remove() {
  local pid start
  pid=$(sed -n '1p' "$STATE/daemon.owner" 2>/dev/null)
  start=$(sed -n '2p' "$STATE/daemon.owner" 2>/dev/null)
  [ "$pid" = "$$" ] && [ "$start" = "$(proc_starttime "$$")" ] || return 0
  rm -f "$STATE/daemon.owner" "$STATE/daemon.pid" "$LOCKDIR/pid" 2>/dev/null
}

legacy_daemon_alive() {
  local pid
  pid=$(cat "$LOCKDIR/pid" 2>/dev/null)
  [ -n "$pid" ] || return 1
  [ "$pid" = "$$" ] && return 1
  process_matches_script "$pid" "$DIR/xjdaemon.sh" ""
}

locked_dispatch() {
  local mode="$1" expected_lock="$LOCKFILE"
  [ "$mode" != daemon ] || expected_lock="$INSTANCE_LOCKFILE"
  lock_fd_owned "$expected_lock" || { log "flock descriptor validation failed; node writes skipped"; return 1; }
  if [ "$mode" = uninstall ]; then
    [ -e "$UNINSTALLING" ] || return 3
  elif [ "$mode" = ctl ] && [ "${XJ_UNINSTALL_RESTORE:-0}" = 1 ]; then
    [ -e "$UNINSTALLING" ] || return 3
  else
    [ ! -e "$UNINSTALLING" ] || { log "uninstall marker blocks node writes"; return 3; }
  fi
  if [ "$mode" = daemon ]; then
    if legacy_daemon_alive; then
      log "legacy daemon still owns node writer slot"
      return 1
    fi
    lock_owner_publish || { lock_owner_remove; return 1; }
    trap 'lock_owner_remove' EXIT
    trap 'exit 0' INT TERM HUP
  fi
  if [ "$mode" = uninstall ]; then
    : > "${XJ_LOCK_ACQUIRED_FILE:-/dev/null}" 2>/dev/null || return 1
    XJ_UNINSTALL_RESTORE=1
    XJCTL_LOCK_MODE=--locked-uninstall
    export XJ_UNINSTALL_RESTORE XJCTL_LOCK_MODE
  elif [ "$mode" = ctl ]; then
    if [ "${XJ_UNINSTALL_RESTORE:-0}" = 1 ]; then
      [ -e "$UNINSTALLING" ] || return 3
      XJCTL_LOCK_MODE=--locked-uninstall
    else
      [ ! -e "$UNINSTALLING" ] || return 3
      XJCTL_LOCK_MODE=--locked
    fi
    export XJCTL_LOCK_MODE
  fi
  return 0
}
screen_on() { [ "$(dumpsys deviceidle get screen 2>/dev/null)" != "false" ]; }

foreground_pkg() {
  _fg=$(dumpsys window 2>/dev/null | grep -m1 'mCurrentFocus' | sed -e 's/.*mCurrentFocus=//' -e 's/}.*//' -e 's/.*[ {]//')
  [ -z "$_fg" ] && _fg=$(dumpsys activity activities 2>/dev/null | grep -m1 'mResumedActivity' | sed -e 's/.*mResumedActivity=//' -e 's/}.*//' -e 's/.*[ {]//')
  case "$_fg" in
    */*) echo "${_fg%%/*}" ;;
    *.) echo "" ;;
    *) case "$_fg" in *[!A-Za-z0-9._]*) echo "" ;; *) echo "$_fg" ;; esac ;;
  esac
}

is_gaming() {
  _pkgs=$(json_get game_apps "")
  [ -n "$_pkgs" ] || return 1
  _fg=$(cat "$CONFDIR/.fg_pkg" 2>/dev/null)
  [ -n "$_fg" ] || return 1
  for _p in $(echo "$_pkgs" | tr '|' ' '); do [ "$_fg" = "$_p" ] && return 0; done
  return 1
}

plan_in_window() {
  _s=$(json_get power_plan_start 23); _e=$(json_get power_plan_end 7)
  case "$_s" in ''|*[!0-9]*) _s=23 ;; esac
  case "$_e" in ''|*[!0-9]*) _e=7 ;; esac
  _s=${_s#0}; [ -n "$_s" ] || _s=0
  _e=${_e#0}; [ -n "$_e" ] || _e=0
  [ "$_s" -le 23 ] && [ "$_e" -le 23 ] || return 1
  _h=$(date +%H); _h=${_h#0}; [ -n "$_h" ] || _h=0
  if [ "$_s" -eq "$_e" ]; then return 0
  elif [ "$_s" -lt "$_e" ]; then [ "$_h" -ge "$_s" ] && [ "$_h" -lt "$_e" ]
  else [ "$_h" -ge "$_s" ] || [ "$_h" -lt "$_e" ]; fi
}

# 用户上限与计划上限取严，温度反馈在电流目标层连续调节。
effective_tier() {
  local _tier _m
  _tier=$(power_tier)
  if [ "$(json_get power_plan_on false)" = "true" ] && plan_in_window; then
    _m=$(norm_power "$(json_get power_plan_mode slow)")
    if [ "$_tier" = inf ] || { [ "$_m" != inf ] && [ "$(tier_watt "$_m")" -lt "$(tier_watt "$_tier")" ]; }; then
      _tier=$_m
    fi
  fi
  echo "$_tier"
}

bypass_decide() {
  _tc=$1
  [ "$(cat "$CONFDIR/bypass_manual" 2>/dev/null)" = "1" ] && { echo "1:manual"; return 0; }
  _t_on=$(json_get bypass_temp_on 0); case "$_t_on" in ''|*[!0-9]*) _t_on=0 ;; esac
  _t_off=$(json_get bypass_temp_off 0); case "$_t_off" in ''|*[!0-9]*) _t_off=0 ;; esac
  _lvl=$(json_get bypass_level 0); case "$_lvl" in ''|*[!0-9]*) _lvl=0 ;; esac
  # 温度触发带迟滞：已处于旁路时用回落阈值，否则用开启阈值。
  if [ "$_t_on" -gt 0 ]; then
    _eff_on=$_t_on
    [ -f "$CONFDIR/bypass_active" ] && [ "$_t_off" -gt 0 ] && [ "$_t_off" -lt "$_t_on" ] && _eff_on=$_t_off
    [ "$_tc" -ge "$_eff_on" ] && { echo "1:temp"; return 0; }
  fi
  [ "$_lvl" -gt 2 ] && [ "$_lvl" -le 100 ] && [ "$BAT_CAP" -ge "$_lvl" ] && { echo "1:level"; return 0; }
  [ "$(cat "$CONFDIR/bypass_allow" 2>/dev/null)" = "1" ] && { echo "1:game"; return 0; }
  echo 0
}

apply_fps() {
  _fps=$1
  case "$_fps" in ''|*[!0-9]*) _fps=0 ;; esac
  [ "$(cat "$CONFDIR/.fps_applied" 2>/dev/null)" = "$_fps" ] && return 0
  if [ "$_fps" = "0" ]; then
    _pk=$(cat "$CONFDIR/rt_fps_peak_orig" 2>/dev/null); _mn=$(cat "$CONFDIR/rt_fps_min_orig" 2>/dev/null)
    [ -n "$_pk" ] && settings put system peak_refresh_rate "$_pk" 2>/dev/null
    [ -n "$_mn" ] && settings put system min_refresh_rate "$_mn" 2>/dev/null
    rm -f "$CONFDIR/rt_fps_peak_orig" "$CONFDIR/rt_fps_min_orig" 2>/dev/null
  else
    [ -f "$CONFDIR/rt_fps_peak_orig" ] || {
      settings get system peak_refresh_rate 2>/dev/null > "$CONFDIR/rt_fps_peak_orig"
      settings get system min_refresh_rate 2>/dev/null > "$CONFDIR/rt_fps_min_orig"
    }
    settings put system min_refresh_rate "$_fps" 2>/dev/null
    settings put system peak_refresh_rate "$_fps" 2>/dev/null
  fi
  printf '%s' "$_fps" > "$CONFDIR/.fps_applied"
}

runtime_now() {
  IFS=' ' read -r _uptime _idle < /proc/uptime
  XJ_NOW=${_uptime%%.*}
}

app_visible() {
  local until now
  until=
  { IFS= read -r until < /storage/emulated/0/Android/data/com.hyperos.xj/files/visible.until; } 2>/dev/null
  case "$until" in ''|*[!0-9]*) return 1 ;; esac
  now=$(date +%s)
  [ "$until" -gt "$now" ] && [ "$until" -le $((now + 20)) ]
}

publish_tick() {
  local mode interval
  mode=$(cat "$CONFDIR/current_mode" 2>/dev/null)
  update_status "$mode"
  interval=30
  app_visible && interval=1
  if [ "$XJ_CONFIG_CHANGED" = 1 ] || [ "$XJ_CONNECTION_CHANGED" = 1 ] ||
     [ "${XJ_STATUS_MODE:-}" != "$mode" ] || [ $((XJ_NOW - ${XJ_STATUS_AT:-0})) -ge "$interval" ]; then
    write_status_json
    XJ_STATUS_AT=$XJ_NOW
    XJ_STATUS_MODE=$mode
  fi
  interval=60
  [ "$USB_CONNECTED:$WIRELESS_CONNECTED" = 0:0 ] || interval=5
  if [ "$XJ_CONNECTION_CHANGED" = 1 ] || [ "$XJ_CONFIG_CHANGED" = 1 ] ||
     [ $((XJ_NOW - ${XJ_DIAG_AT:-0})) -ge "$interval" ]; then
    diag_log_tick
    XJ_DIAG_AT=$XJ_NOW
  fi
}

connection_read() {
  local node value _connection
  USB_CONNECTED=0; WIRELESS_CONNECTED=0
  for node in /sys/class/power_supply/usb/present /sys/class/power_supply/usb/online; do
    value=
    if [ -r "$node" ] && IFS= read -r value < "$node"; then
      [ "$value" != 1 ] || USB_CONNECTED=1
    fi
    case "$node" in */present) USB_PRESENT_RAW=${value:--} ;; */online) USB_ONLINE_RAW=${value:--} ;; esac
  done
  for node in /sys/class/power_supply/wireless/present /sys/class/power_supply/wireless/online; do
    value=
    if [ -r "$node" ] && IFS= read -r value < "$node"; then
      [ "$value" != 1 ] || WIRELESS_CONNECTED=1
    fi
    case "$node" in */present) WIRELESS_PRESENT_RAW=${value:--} ;; */online) WIRELESS_ONLINE_RAW=${value:--} ;; esac
  done
  [ "${IS_CHARGING:-0}" != 1 ] || [ "$WIRELESS_CONNECTED" = 1 ] || USB_CONNECTED=1
  XJ_CONNECTION_CHANGED=0
  _connection="$USB_CONNECTED:$WIRELESS_CONNECTED:${IS_CHARGING:-0}"
  [ "${XJ_CONNECTION:-}" = "$_connection" ] || XJ_CONNECTION_CHANGED=1
  XJ_CONNECTION=$_connection
}

run_tick() {
  local _label _on _games _game_enabled _want_bypass _d _target _ts _te _tl _h _sl _gaming _scene _t_limit _tb _src _thermal_rc
  local _diag_reason _diag_selected _diag_pre_guard _diag_screen _diag_early_reason _diag_early_mode _diag_early_rc _diag_early_step _apl_rc _power_rc _restore_rc
  TICK_N=$((TICK_N + 1))
  runtime_now
  runtime_config_refresh
  if [ -z "$THERMAL_DAEMON" ] || [ -z "$THERMAL_PATH" ]; then
    bootstrap || return 1
  fi
  sample
  connection_read
  if [ "$XJ_CONFIG_CHANGED" = 1 ] || [ $((XJ_NOW - ${XJ_PROPERTY_AT:-0})) -ge 60 ]; then
    hitemp_guard
    hyperos_keepalive
    XJ_PROPERTY_AT=$XJ_NOW
  fi

  _label=""
  if [ -f "$MODDIR/disable" ]; then
    _label=disabled
  elif [ "$(json_get enabled true)" = "false" ]; then
    _label=off
  fi
  # 公版 PPS 仅由持锁的常驻进程写入；禁用时等拔线归还节点。
  if [ "$XJ_PPS_OWNER" = 1 ]; then
    if [ -n "$_label" ]; then
      pps_tick 0
    else
      pps_tick "$(cfg_get freepps 0)"
    fi
  fi
  if [ -n "$_label" ]; then
    _diag_early_reason=$_label
    _diag_early_mode=$_diag_early_reason
    _diag_early_step=apply_default
    if [ "${XJ_DISABLED_HANDLED:-}" != "$_label" ]; then
      _diag_early_step=release_charge
      release_charge || { _diag_early_rc=$?; _diag_early_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_diag_early_mode" ] || _diag_early_mode=-; diag_scene_tick "$_diag_early_reason+failure:$_diag_early_step" default default "$_diag_early_mode" "$_diag_early_rc" -; return 1; }
      _diag_early_step=battery_suspend
      battery_suspend || { _diag_early_rc=$?; _diag_early_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_diag_early_mode" ] || _diag_early_mode=-; diag_scene_tick "$_diag_early_reason+failure:$_diag_early_step" default default "$_diag_early_mode" "$_diag_early_rc" -; return 1; }
      _diag_early_step=apply_fps
      apply_fps 0 || { _diag_early_rc=$?; _diag_early_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_diag_early_mode" ] || _diag_early_mode=-; diag_scene_tick "$_diag_early_reason+failure:$_diag_early_step" default default "$_diag_early_mode" "$_diag_early_rc" -; return 1; }
      _diag_early_step=rear_stop
      rear_stop || { _diag_early_rc=$?; _diag_early_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_diag_early_mode" ] || _diag_early_mode=-; diag_scene_tick "$_diag_early_reason+failure:$_diag_early_step" default default "$_diag_early_mode" "$_diag_early_rc" -; return 1; }
      _diag_early_step=apply_default
      apply_default || { _diag_early_rc=$?; _diag_early_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_diag_early_mode" ] || _diag_early_mode=-; diag_scene_tick "$_diag_early_reason+failure:$_diag_early_step" default default "$_diag_early_mode" "$_diag_early_rc" -; return 1; }
      printf '%s' "$_diag_early_mode" > "$CONFDIR/current_mode"
      update_status "$_diag_early_mode"
      XJ_DISABLED_HANDLED=$_diag_early_reason
      write_status_json
    fi
    _diag_early_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_diag_early_mode" ] || _diag_early_mode=-
    diag_scene_tick "$_diag_early_reason" default default "$_diag_early_mode" 0 -
    return 0
  fi
  XJ_DISABLED_HANDLED=

  # 诊断数据保留：只留最近 1 天，每天清一次（函数内自查时间戳，未到期直接返回）。
  if [ $((XJ_NOW - ${XJ_RETENTION_AT:-0})) -ge 3600 ] || [ "${XJ_RETENTION_AT:-0}" = 0 ]; then
    retention_tick
    XJ_RETENTION_AT=$XJ_NOW
  fi

  _on=0
  _diag_screen=-
  _games=$(json_get game_apps "")
  _game_enabled=$(json_get game_mode true)
  if [ "$USB_CONNECTED" = 1 ] || [ "$WIRELESS_CONNECTED" = 1 ] || { [ "$_game_enabled" = true ] && [ -n "$_games" ]; }; then
    screen_on && _on=1
    _diag_screen=$_on
  fi
  if [ "$_on" = 1 ] && [ "$_game_enabled" = true ] && [ -n "$_games" ]; then
    if [ "$XJ_CONFIG_CHANGED" = 1 ] || [ $((XJ_NOW - ${XJ_FG_AT:-0})) -ge "$FG_INTERVAL" ]; then
      foreground_pkg > "$CONFDIR/.fg_pkg"
      XJ_FG_AT=$XJ_NOW
    fi
  elif [ "${XJ_FG_AT:-0}" != 0 ]; then
    : > "$CONFDIR/.fg_pkg"
    XJ_FG_AT=0
  fi

  _want_bypass=0
  if [ "$MTK_MODE" != "1" ] && [ "$IS_CHARGING" = "1" ]; then
    if [ "$(json_get game_mode true)" = "true" ] && [ "$_on" = "1" ] && [ "$(json_get game_bypass false)" = "true" ] && is_gaming; then
      printf '1' > "$CONFDIR/bypass_allow"
    else
      rm -f "$CONFDIR/bypass_allow" 2>/dev/null
    fi
    _d=$(bypass_decide $((BAT_TEMP / 10)))
    case "$_d" in 1:*) _want_bypass=1 ;; 1) _want_bypass=1 ;; esac
  fi
  if [ "$_want_bypass" = "1" ]; then
    local _bypass_active_owned=0
    if [ ! -e "$CONFDIR/bypass_active" ]; then
      printf '1' > "$CONFDIR/bypass_active" || return 1
      _bypass_active_owned=1
    fi
    apply_bypass || {
      _diag_early_rc=$?
      [ "$_bypass_active_owned" != 1 ] || rm -f "$CONFDIR/bypass_active"
      diag_scene_tick "bypass:${_d#*:}+failure:apply_bypass" bypass bypass bypass "$_diag_early_rc" "$_diag_screen"
      return 1
    }
    diag_scene_tick "bypass:${_d#*:}" bypass bypass bypass 0 "$_diag_screen"
    publish_tick
    [ "$BT_GUARDS_EXTERNAL" = "1" ] || battery_guard_tick
    rear_tick
    return 0
  fi

  # 离开旁路时先交还充电节点。
  if [ -f "$CONFDIR/bypass_active" ] || [ -f "$BT_STATE/bypass_current_saved" ]; then
    release_charge || { _diag_early_rc=$?; _diag_early_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_diag_early_mode" ] || _diag_early_mode=-; diag_scene_tick release_bypass+failure:release_charge "$_diag_early_mode" "$_diag_early_mode" "$_diag_early_mode" "$_diag_early_rc" "$_diag_screen"; return 1; }
  fi

  _target="default"
  _diag_reason=default
  if { [ "$USB_CONNECTED" = 1 ] || [ "$WIRELESS_CONNECTED" = 1 ]; } && [ "$MTK_MODE" != 1 ]; then
    if [ "$(json_get charge_mode true)" = "true" ]; then
      _target=$(json_get charge_level unlimited)
      _diag_reason=charge
      _ts=$(json_get time_start 0); _te=$(json_get time_end 0); _tl=$(json_get time_level level_1)
      case "$_ts" in ''|*[!0-9]*) _ts=0 ;; esac
      case "$_te" in ''|*[!0-9]*) _te=0 ;; esac
      [ "$_ts" -le 23 ] || _ts=0
      [ "$_te" -le 23 ] || _te=0
      _h=$(date +%H); _h=${_h#0}; [ -n "$_h" ] || _h=0
      if [ "$_ts" -ne 0 ] && [ "$_te" -ne 0 ] && [ "$_ts" -ne "$_te" ]; then
        if [ "$_ts" -gt "$_te" ]; then { [ "$_h" -ge "$_ts" ] || [ "$_h" -lt "$_te" ]; } && { _target="$_tl"; _diag_reason=time; }; else { [ "$_h" -ge "$_ts" ] && [ "$_h" -lt "$_te" ]; } && { _target="$_tl"; _diag_reason=time; }; fi
      fi
      [ "$_on" = "0" ] && { _sl=$(json_get sleep_level ""); [ -n "$_sl" ] && { _target="$_sl"; _diag_reason=sleep; }; }
    else
      _target=$(json_get default_mode default)
      _diag_reason=charge_disabled
    fi
  else
    _target=$(json_get default_mode default)
    [ "$MTK_MODE" != 1 ] || _diag_reason=mtk_default
  fi

  _gaming=0
  if [ "$_game_enabled" = true ] && [ -n "$_games" ] && [ "$_on" = 1 ] && is_gaming; then
    _gaming=1
    _target=$(json_get game_level unlimited)
    _diag_reason=game
  fi
  _diag_selected=$_target

  # 场景标记：normal（非充电非游戏）/ charge / game
  _scene="normal"
  { [ "$USB_CONNECTED" = 1 ] || [ "$WIRELESS_CONNECTED" = 1 ]; } && [ "$MTK_MODE" != 1 ] && _scene=charge
  [ "$_gaming" = "1" ] && _scene="game"

  # 普通/游戏场景：电池温度 ≥ 档位上限 → 交回官方温控（解除档位对温度的接管）；
  # 回落到「上限-2℃」再恢复档位；带滞回防抖动。充电场景不交回，功率由 APL 温度线处理。
  if [ "$_scene" = "normal" ] || [ "$_scene" = "game" ]; then
    _t_limit=$(apl_level_temp_c "$_target")
    if [ -n "$_t_limit" ]; then
      _tb=$(( BAT_TEMP / 10 ))
      if [ "$_tb" -ge "$_t_limit" ]; then
        printf '%s' "$_target" > "$CONFDIR/.thermal_handback_mode" 2>/dev/null
        : > "$CONFDIR/.thermal_handback" 2>/dev/null
      elif [ -f "$CONFDIR/.thermal_handback" ] && [ "$_tb" -le $(( _t_limit - 2 )) ]; then
        rm -f "$CONFDIR/.thermal_handback" 2>/dev/null
      fi
      [ -f "$CONFDIR/.thermal_handback" ] && { _target="default"; _diag_reason="$_diag_reason+thermal_return"; }
    fi
  else
    rm -f "$CONFDIR/.thermal_handback" "$CONFDIR/.thermal_handback_mode" 2>/dev/null
  fi

  valid_mode "$_target" || { _target=$(cat "$CONFDIR/current_mode" 2>/dev/null); valid_mode "$_target" || _target="default"; _diag_reason="$_diag_reason+invalid_mode"; }
  _diag_pre_guard=$_target
  _target=$(guard_apply "$_target")
  [ "$_target" = "$_diag_pre_guard" ] || _diag_reason="$_diag_reason+guard"

  [ "$_gaming" = "1" ] && apply_fps "$(json_get game_fps 0)" || apply_fps 0

  case "$_target" in
    default) apply_default ;;
    unlimited) apply_conf_mode unlimited "$MODDIR/t_blank" ;;
    level_1|level_2|level_3|level_4|level_5)
      _src=$(src_for_mode "$_target")
      if [ -s "$_src" ] && [ "$(wc -c < "$_src" 2>/dev/null || echo 0)" -ge 512 ]; then
        apply_conf_mode "$_target" "$_src"
      else
        _diag_reason="$_diag_reason+missing_conf"
        apply_default
      fi
      ;;
    *) apply_default ;;
  esac
  _thermal_rc=$?
  diag_scene_tick "$_diag_reason" "$_diag_selected" "$_diag_pre_guard" "$_target" "$_thermal_rc" "$_diag_screen"

  # 温控场景已更新后再计算功率，避免切档这一拍沿用上一档的温度线。
  _apl_rc=0; _power_rc=0; _restore_rc=0
  if [ "$USB_CONNECTED" = 1 ] && [ "$WIRELESS_CONNECTED" != 1 ]; then
    _m=$(cat "$CONFDIR/current_mode" 2>/dev/null)
    diag_charge_tick
    if [ "${BAT_TEMP_VALID:-1}" = 1 ]; then
      apl_tick || _apl_rc=$?
    fi
    if [ "$_apl_rc" = 0 ]; then
      power_apply "$(effective_tier)" || _power_rc=$?
      XJ_POWER_ACTIVE=1
    elif [ "${XJ_POWER_ACTIVE:-0}" = 1 ]; then
      rm -f "$STATE/apl_target_ma" "$STATE/apl_urgent" 2>/dev/null
      power_restore || _restore_rc=$?
      [ "$_restore_rc" = 0 ] && XJ_POWER_ACTIVE=0
    fi
  elif [ "$USB_CONNECTED" != 1 ] && [ "$WIRELESS_CONNECTED" != 1 ]; then
    apl_tick || _apl_rc=$?
    if [ "${XJ_POWER_ACTIVE:-0}" = 1 ] || [ -f "$STATE/apl_target_ma" ]; then
      rm -f "$STATE/apl_target_ma" "$STATE/apl_urgent" 2>/dev/null
      power_restore || _restore_rc=$?
      [ "$_restore_rc" = 0 ] && XJ_POWER_ACTIVE=0
    fi
  elif [ "${XJ_POWER_ACTIVE:-0}" = 1 ] || [ -f "$STATE/apl_target_ma" ]; then
    rm -f "$STATE/apl_target_ma" "$STATE/apl_urgent" 2>/dev/null
    power_restore || _restore_rc=$?
    [ "$_restore_rc" = 0 ] && XJ_POWER_ACTIVE=0
  fi

  [ "$BT_GUARDS_EXTERNAL" = "1" ] || battery_guard_tick
  rear_tick
  publish_tick
  [ $((TICK_N % 12)) -eq 0 ] && update_module_desc
  [ "$_thermal_rc" = 0 ] || return "$_thermal_rc"
  [ "$_restore_rc" = 0 ] || return "$_restore_rc"
  [ "$_apl_rc" = 0 ] || return "$_apl_rc"
  return "$_power_rc"
}

TICK_N=0
XJ_PPS_OWNER=0
case "$1" in
  --locked)
    case "$2" in once|daemon|tick|init|uninstall|ctl) _daemon_mode=$2 ;; *) exit 2 ;; esac
    shift 2
    if [ "$_daemon_mode" = daemon ]; then
      lock_fd_owned "$INSTANCE_LOCKFILE" || { log "locked dispatch missing flock descriptor"; exit 1; }
    else
      lock_fd_owned || { log "locked dispatch missing flock descriptor"; exit 1; }
    fi
    ;;
  --xjctl)
    shift
    if lock_fd_owned; then
      sh "$DIR/xjdaemon.sh" --locked ctl "$@" 9>&9
    else
      run_locked ctl "$@"
    fi
    exit $? ;;
  --once)
    run_locked once
    exit $? ;;
  --uninstall-restore)
    run_locked uninstall
    exit $? ;;
  *)
    [ ! -e "$UNINSTALLING" ] || { log "uninstall marker found, startup skipped"; exit 0; }
    run_locked daemon
    exit $? ;;
esac

locked_dispatch "$_daemon_mode" || exit $?
if [ "$_daemon_mode" = ctl ]; then exec sh "$DIR/xjctl.sh" "$@"; fi
if [ "$_daemon_mode" = tick ]; then run_tick; exit $?; fi
if [ "$_daemon_mode" = init ]; then
  bootstrap || log "初始化失败，稍后重试"
  factory_backup
  [ -s "$CACHE/ps.cache" ] && [ -s "$CACHE/detail.list" ] || data_detect >/dev/null 2>&1
  exit 0
fi
[ "$_daemon_mode" != daemon ] || printf '%s\n' "$$" > "$STATE/daemon.pid" 2>/dev/null
if [ "$_daemon_mode" = daemon ]; then
  run_locked init || { log "daemon initialization lock failed"; exit 1; }
fi
if [ "$_daemon_mode" = once ]; then
  run_tick
  exit $?
fi
uninstall_step() {
  local label="$1" rc
  shift
  "$@"
  rc=$?
  printf '%s|%s\n' "$label" "$rc" >> "$STATE/uninstall.restore.results" 2>/dev/null || rc=1
  [ "$rc" -eq 0 ] || { log "uninstall restore failed: $label rc=$rc"; UNINSTALL_RESTORE_FAILED=1; }
  return 0
}

uninstall_apply_default() {
  [ "$(json_get enabled true)" = false ] || return 1
  run_tick
}

if [ "$_daemon_mode" = uninstall ]; then
  : > "$STATE/uninstall.restore.results" 2>/dev/null || exit 1
  UNINSTALL_RESTORE_FAILED=0
  uninstall_step '背屏叠加/时钟' sh "$DIR/xjctl.sh" rear off
  uninstall_step 'BAA挂载与PSS' sh "$DIR/xjctl.sh" battery unlock off
  uninstall_step 'smart_fv与循环计数' sh "$DIR/xjctl.sh" battery restore
  uninstall_step '充电节点' sh "$DIR/xjctl.sh" power restore
  uninstall_step '禁用引擎' sh "$DIR/xjctl.sh" setting set enabled false
  uninstall_step '温控默认' uninstall_apply_default
  uninstall_step '公版PPS验证节点' sh "$DIR/xjctl.sh" battery pps restore
  [ "$UNINSTALL_RESTORE_FAILED" = 0 ] || exit 1
  rm -f "$STATE/daemon.pid" "$STATE/daemon.owner" "$LOCKDIR/pid" 2>/dev/null
  [ "$UNINSTALL_RESTORE_FAILED" = 0 ]
  exit $?
fi
XJ_PPS_OWNER=1

# 开机先恢复原生背屏时钟，防止上次卡片投屏失败后重启仍黑屏。
if writer_lock_acquire; then
  locked_dispatch tick && rear_boot_recover
  writer_lock_release
else
  log "boot recovery lock acquisition failed"
fi

while true; do
  [ ! -e "$UNINSTALLING" ] || { log "uninstall marker found, daemon exit"; exit 0; }
  if writer_lock_acquire; then
    if locked_dispatch tick; then run_tick || _tick_rc=$?; else _tick_rc=$?; fi
    writer_lock_release
    [ "${_tick_rc:-0}" = 0 ] || log "tick failed rc=$_tick_rc"
    unset _tick_rc
  else
    log "tick lock acquisition failed"
  fi
  [ ! -e "$UNINSTALLING" ] || { log "uninstall marker found, daemon exit after tick"; exit 0; }
  # 充电中快循环：档位切换、闭环反馈、inf 安顿都需要更短的响应时间。
  _sleep=$POLL_INTERVAL
  app_visible && _sleep=1
  if [ "${USB_CONNECTED:-0}" = 1 ] || [ "${IS_CHARGING:-0}" = 1 ]; then
    _sleep=$CHARGE_INTERVAL
  fi
  _battery_interval=$(battery_poll_interval)
  case "$_battery_interval" in ''|*[!0-9]*) ;; *) [ "$_battery_interval" -ge "$_sleep" ] || _sleep=$_battery_interval ;; esac
  while [ "$_sleep" -gt 0 ] && [ ! -e "$UNINSTALLING" ]; do
    sleep 1
    _sleep=$((_sleep - 1))
  done
done
