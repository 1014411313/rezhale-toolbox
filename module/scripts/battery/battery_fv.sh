#!/system/bin/sh

SELF_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
case "$SELF_DIR" in */scripts/battery) MODDIR="${SELF_DIR%/scripts/battery}" ;; *) MODDIR="$SELF_DIR" ;; esac
. "$MODDIR/lib/battery.sh"

PIDFILE=$MODDIR/state/fv_guard.pid
HANDLER=$MODDIR/scripts/battery/battery_fv_handler.sh
GUARD_SCRIPT=$MODDIR/scripts/battery/battery_fv.sh

_guard_alive() {
  xbt_guard_alive "$1"
}

_spawn() {
  xbt_guard_enter || return 1
  if [ ! -f "$MODDIR/state/fv_default" ]; then
    mkdir -p "$MODDIR/state" 2>/dev/null
    _fv0=""; _src=""
    if [ -f "$BAA_STOCK" ]; then
      _raw0=$(cat "$BAA_STOCK" 2>/dev/null)
      case "$_raw0" in
        BAA_ENC:*) : ;;
        *)
          _fv0=$(printf '%s' "$_raw0" | grep -o '"smart_fv"[^}]*"value":[0-9]*' 2>/dev/null | \
                 grep -o '[0-9]*$' | sort -n | tail -n 1)
          [ -n "$_fv0" ] && _src="stock"
          ;;
      esac
    fi
    if [ -z "$_fv0" ]; then

      case "$DEV_CODE" in
        xuanyuan|haotian|dada|nezha|myron|annibale|bixi|onyx|popsicle|miro|songyuan|warsaw|pudding|pandora|byron)
          _fv0=40; _src="table" ;;
        *) : ;;
      esac
    fi
    if [ -z "$_fv0" ]; then
      _fv0=$(cat "$FV_NODE" 2>/dev/null)
      _src="node"
    fi
    case "$_fv0" in
      ''|*[!0-9]*) : ;;
      *)
        echo "$_fv0" > "$MODDIR/state/fv_default" 2>/dev/null
        echo "$_src" > "$MODDIR/state/fv_default_src" 2>/dev/null
        log "fv_guard: uninstall-restore target smart_fv=${_fv0} (source=$_src)"
        ;;
    esac
  fi
  /system/bin/inotifyd "$HANDLER" "$FV_NODE:w" >/dev/null 2>&1 8>&- &
  GUARD_WATCH=$!
  log "fv_guard: started pid=$$"
  while true; do
    _v=$(cat "$FV_NODE" 2>/dev/null)
    if [ -n "$_v" ] && [ "$_v" != "0" ]; then
      echo 0 > "$FV_NODE" 2>/dev/null
      log "fv_guard: [loop] $_v -> 0"
    fi
    xbt_guard_sleep
  done
}

start_guard() {
  xbt_guard_start
}

stop_guard() {
  xbt_guard_stop || return 1
  log "fv_guard: stopped"
  echo "stopped"
}

status_guard() {
  _fv=$(cat "$FV_NODE" 2>/dev/null)
  if [ -f "$PIDFILE" ] && _guard_alive "$(cat "$PIDFILE" 2>/dev/null)"; then
    echo "running (pid $(cat $PIDFILE), fv=$_fv)"
  else
    echo "not running (fv=$_fv)"
  fi
}

case "$1" in
  start) start_guard ;;
  _spawn) _spawn ;;
  stop) stop_guard ;;
  status) status_guard ;;
  *) echo "usage: $0 start|stop|status"; exit 9 ;;
esac
