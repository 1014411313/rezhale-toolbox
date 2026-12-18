#!/system/bin/sh
DIR=$(cd "$(dirname "$0")" && pwd)
MODDIR=${MODDIR:-/data/adb/modules/rezhale_toolbox}
XJ_READONLY=1
export XJ_READONLY
. "$DIR/lib/env.sh"
unset XJ_READONLY
. "$DIR/lib/rear.sh"

UNINSTALLING="$STATE/uninstalling"
PIDFILE="$STATE/rear-daemon.pid"
OWNERFILE="$STATE/rear-daemon.owner"
LOCKDIR="$STATE/rear-daemon.lock"
REAPDIR="$STATE/rear-daemon.reap"

proc_starttime() {
  _line=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  _line=${_line##*) }
  set -- $_line
  shift 19
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  printf '%s' "$1"
}

process_is_rear_daemon() {
  _pid=$1 _start=$2
  case "$_pid" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$_pid" 2>/dev/null || return 1
  _args=$(tr '\000' '\n' < "/proc/$_pid/cmdline" 2>/dev/null) || return 1
  printf '%s\n' "$_args" | grep -Fxq "$DIR/xjdaemon.sh" || return 1
  [ -z "$_start" ] || [ "$(proc_starttime "$_pid")" = "$_start" ]
}

cleanup() {
  _pid=$(sed -n '1p' "$OWNERFILE" 2>/dev/null)
  _start=$(sed -n '2p' "$OWNERFILE" 2>/dev/null)
  if [ "$_pid" = "$$" ] && [ "$_start" = "$(proc_starttime "$$")" ]; then
    rm -f "$PIDFILE" "$OWNERFILE" 2>/dev/null
    rmdir "$LOCKDIR" 2>/dev/null
  fi
}

run_loop() {
  while [ ! -e "$UNINSTALLING" ] && [ ! -f "$MODDIR/disable" ] && [ -d "$MODDIR" ]; do
    rear_tick
    sleep "${XJ_REAR_INTERVAL:-5}"
  done
  rear_stop >/dev/null 2>&1
}

case "${1:-}" in
  --once) rear_tick; exit $? ;;
  --uninstall-restore) sh "$DIR/xjctl.sh" rear off; exit $? ;;
  --xjctl) shift; exec sh "$DIR/xjctl.sh" "$@" ;;
esac

mkdir -p "$STATE" 2>/dev/null || exit 1
_acquired=0
_attempt=0
while [ "$_acquired" = 0 ] && [ "$_attempt" -lt 30 ]; do
  if mkdir "$LOCKDIR" 2>/dev/null; then
    _start=$(proc_starttime "$$") || { rmdir "$LOCKDIR" 2>/dev/null; exit 1; }
    printf '%s\n%s\n' "$$" "$_start" > "$OWNERFILE.tmp.$$" || { rmdir "$LOCKDIR"; exit 1; }
    mv -f "$OWNERFILE.tmp.$$" "$OWNERFILE" || { rm -f "$OWNERFILE.tmp.$$"; rmdir "$LOCKDIR"; exit 1; }
    printf '%s\n' "$$" > "$PIDFILE.tmp.$$" && mv -f "$PIDFILE.tmp.$$" "$PIDFILE" || { rm -f "$PIDFILE.tmp.$$"; cleanup; exit 1; }
    _acquired=1
    continue
  fi
  _pid=$(sed -n '1p' "$OWNERFILE" 2>/dev/null)
  _start=$(sed -n '2p' "$OWNERFILE" 2>/dev/null)
  process_is_rear_daemon "$_pid" "$_start" && exit 0
  _mtime=$(stat -c %Y "$LOCKDIR" 2>/dev/null)
  _now=$(date +%s 2>/dev/null)
  case "$_mtime:$_now" in *[!0-9:]*) _age=0 ;; *) _age=$((_now - _mtime)); [ "$_age" -ge 0 ] || _age=0 ;; esac
  if [ "$_age" -ge 10 ] && mkdir "$REAPDIR" 2>/dev/null; then
    _pid2=$(sed -n '1p' "$OWNERFILE" 2>/dev/null)
    _start2=$(sed -n '2p' "$OWNERFILE" 2>/dev/null)
    if [ "$_pid" = "$_pid2" ] && [ "$_start" = "$_start2" ] && ! process_is_rear_daemon "$_pid2" "$_start2"; then
      rm -f "$OWNERFILE" "$PIDFILE" 2>/dev/null
      rmdir "$LOCKDIR" 2>/dev/null
    fi
    rmdir "$REAPDIR" 2>/dev/null
  fi
  sleep 1
  _attempt=$((_attempt + 1))
done
[ "$_acquired" = 1 ] || exit 0
trap 'cleanup' EXIT
trap 'exit 0' INT TERM HUP
run_loop
