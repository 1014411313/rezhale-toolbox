#!/system/bin/sh

SELF_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
case "$SELF_DIR" in */scripts/battery) MODDIR="${SELF_DIR%/scripts/battery}" ;; *) MODDIR="$SELF_DIR" ;; esac
. "$MODDIR/lib/battery.sh"
PIDFILE=$MODDIR/state/cycle_guard.pid
GUARD_SCRIPT=$MODDIR/scripts/battery/battery_cycle.sh
NODES="/sys/class/xm_power/fg_master/cyclecount /sys/class/power_supply/battery/cycle_count"

_guard_alive() {
  xbt_guard_alive "$1"
}

_apply() {
  CF=$(cfg_get cycle_fake "")
  [ -n "$CF" ] || return 0
  for _p in $NODES; do
    [ -e "$_p" ] || continue
    _cur=$(cat "$_p" 2>/dev/null)
    case "$_cur" in ''|*[!0-9]*) continue ;; esac
    [ "$_cur" = "$CF" ] && continue
    chmod 666 "$_p" 2>/dev/null
    echo "$CF" > "$_p" 2>/dev/null
    _now=$(cat "$_p" 2>/dev/null)
    [ "$_now" = "$CF" ] || continue

    _lt=$(cat $MODDIR/state/cycle_guard_lastlog 2>/dev/null)
    case "$_lt" in ''|*[!0-9]*) _lt=0 ;; esac
    _nw=$(date +%s)
    if [ $((_nw - _lt)) -gt 600 ]; then
      log "cycle_guard: $(basename $_p) $_cur -> $CF"
      echo "$_nw" > $MODDIR/state/cycle_guard_lastlog 2>/dev/null
    fi
  done
}

_spawn() {
  xbt_guard_enter || return 1
  log "cycle_guard: started pid=$$"
  while true; do
    _apply

    cycle_real_capture 2>/dev/null
    xbt_guard_sleep
  done
}

start_guard() {
  CF=$(cfg_get cycle_fake "")
  if [ -z "$CF" ]; then
    echo "idle (cycle_fake 未设置，无需守护)"
    return 0
  fi
  xbt_guard_start
}

stop_guard() {
  xbt_guard_stop || return 1
  log "cycle_guard: stopped"
  echo "stopped"
}

status_guard() {
  if [ -f "$PIDFILE" ] && _guard_alive "$(cat "$PIDFILE" 2>/dev/null)"; then
    echo "running (pid $(cat $PIDFILE))"
  else
    echo "not running"
  fi
}

case "$1" in
  start)   start_guard ;;
  _spawn)  _spawn ;;
  stop)    stop_guard ;;
  status)  status_guard ;;
  *) echo "usage: $0 start|stop|status"; exit 9 ;;
esac
