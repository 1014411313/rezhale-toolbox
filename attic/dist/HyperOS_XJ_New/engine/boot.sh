#!/system/bin/sh
# engine/boot.sh — 开机服务入口：拉起唯一常驻进程 xjdaemon，并做掉线看护。

DIR=$(cd "$(dirname "$0")" && pwd)
. "$DIR/lib/env.sh"

mkdir -p "$STATE" 2>/dev/null
PIDFILE="$STATE/daemon.pid"
OWNERFILE="$STATE/daemon.owner"
BOOT_PIDFILE="$STATE/boot.pid"
UNINSTALLING="$STATE/uninstalling"

proc_starttime() {
  _stat=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  _stat=${_stat##*) }
  set -- $_stat
  shift 19
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  printf '%s' "$1"
}

process_matches_daemon() {
  _p="$1"; _expected="$2"; _start="$3"
  case "$_p" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$_p" 2>/dev/null || return 1
  _cmd=$(tr '\000' ' ' < "/proc/$_p/cmdline" 2>/dev/null) || return 1
  case "$_cmd" in *"$_expected"*) ;; *) return 1 ;; esac
  [ -z "$_start" ] || [ "$(proc_starttime "$_p")" = "$_start" ]
}

boot_cleanup() {
  [ "$(sed -n '1p' "$BOOT_PIDFILE" 2>/dev/null)" = "$$" ] &&
    [ "$(sed -n '2p' "$BOOT_PIDFILE" 2>/dev/null)" = "$(proc_starttime "$$")" ] && rm -f "$BOOT_PIDFILE" 2>/dev/null
}

wait_boot() {
  _i=0
  while [ "$(getprop sys.boot_completed 2>/dev/null)" != "1" ]; do
    [ ! -e "$UNINSTALLING" ] || return 0
    _i=$((_i + 1))
    [ "$_i" -ge 180 ] && break
    sleep 1
  done
}

# 存活判定只认真实进程，不认 pidfile：旧 pidfile 的 pid 重启后可能被系统进程复用

# 存活判定：pidfile 优先，缺失时回退到 daemon 锁目录里的 pid（两者都由 daemon 写出）。
daemon_alive() {
  _p=$(sed -n '1p' "$OWNERFILE" 2>/dev/null)
  _start=$(sed -n '2p' "$OWNERFILE" 2>/dev/null)
  _path=$(sed -n '4p' "$OWNERFILE" 2>/dev/null)
  if [ -n "$_p" ] && [ "$_path" = "$DIR/xjdaemon.sh" ] && process_matches_daemon "$_p" "$_path" "$_start"; then
    return 0
  fi
  _p=$(cat "$STATE/daemon.lock.d/pid" 2>/dev/null)
  process_matches_daemon "$_p" "$DIR/xjdaemon.sh" "" && return 0
  _p=$(cat "$PIDFILE" 2>/dev/null)
  process_matches_daemon "$_p" "$DIR/xjdaemon.sh" "" && return 0
  return 1
}

# 旧模块 id 的残留进程：只在拉起 daemon 前清一次，且整个扫描套 timeout。
# cmdline 读取可能被正在退出的进程卡住，不能让看护循环陪着一起死。
kill_stale_daemons() {
  timeout 5 sh -c '
    DIR="'"$DIR"'"
    for d in /proc/[0-9]*; do
      [ -r "$d/cmdline" ] || continue
      cl=$(tr "\0" " " < "$d/cmdline" 2>/dev/null) || continue
      case "$cl" in
        *xjdaemon.sh*) ;;
        *) continue ;;
      esac
      case "$cl" in
        *"$DIR/xjdaemon.sh"*) continue ;;
      esac
      kill "${d#/proc/}" 2>/dev/null && echo "killed ${d#/proc/}"
    done
  ' 2>/dev/null | while read -r _l; do log "stale daemon: $_l"; done
}

start_daemon() {
  [ ! -e "$UNINSTALLING" ] || return 0
  daemon_alive && return 0
  [ ! -e "$UNINSTALLING" ] || return 0
  setsid sh "$DIR/xjdaemon.sh" >> "$LOGDIR/daemon.log" 2>&1 < /dev/null &
  # daemon 先跑 bootstrap/factory_backup/data_detect 再写 pidfile，可能超过几秒；
  # 这里轮询等待，且不能把等待期间才写好的 pidfile 删掉——那会让看护永远误判 lost。
  _w=0
  while [ "$_w" -lt 15 ]; do
    sleep 1
    _w=$((_w + 1))
    [ ! -e "$UNINSTALLING" ] || return 0
    daemon_alive && { log "xjdaemon started pid=$(cat "$PIDFILE" 2>/dev/null)"; return 0; }
  done
  log "xjdaemon started, pidfile 未就绪（${_w}s 内未见）"
}

case "$1" in
  --now)
    start_daemon
    exit 0
    ;;
  --once)
    sh "$DIR/xjdaemon.sh" --once
    exit 0
    ;;
esac

[ ! -e "$UNINSTALLING" ] || exit 0
printf '%s\n%s\n' "$$" "$(proc_starttime "$$")" > "$BOOT_PIDFILE" 2>/dev/null
trap 'boot_cleanup' EXIT
trap 'exit 0' INT TERM HUP
wait_boot
[ ! -e "$UNINSTALLING" ] || exit 0
log "boot service start (waited)"

# 配置与数据缓存就绪
if [ ! -e "$UNINSTALLING" ] && [ ! -s "$CONFDIR/settings.json" ] && [ -s "$MODDIR/default_settings.json" ]; then
  cp -f "$MODDIR/default_settings.json" "$CONFDIR/settings.json" 2>/dev/null
fi
[ -e "$UNINSTALLING" ] || { [ -s "$CACHE/ps.cache" ] && [ -s "$CACHE/detail.list" ] || sh "$DIR/xjctl.sh" detect >/dev/null 2>&1; }
[ ! -e "$UNINSTALLING" ] || exit 0
start_daemon

while true; do
  [ ! -e "$UNINSTALLING" ] || { log "uninstall marker found, watcher exit"; exit 0; }
  sleep 1
  [ ! -e "$UNINSTALLING" ] || { log "uninstall marker found, watcher exit"; exit 0; }
  _watch=$(( ${_watch:-0} + 1 ))
  [ "$_watch" -ge 60 ] || continue
  _watch=0
  [ -f "$MODDIR/disable" ] && continue
  daemon_alive || { log "daemon lost, restarting"; start_daemon; }
done
