#!/system/bin/sh
MODDIR=${0%/*}
DATA_DIR=/data/adb/rezhale_toolbox
STATE="$DATA_DIR/state"
UNINSTALLING="$STATE/uninstalling"
_ts=$(date +%Y%m%d_%H%M%S)
DOWNLOAD=/sdcard/Download
BACKUP_BASE="$DOWNLOAD/rezhale_toolbox_uninstall_${_ts}_$$"
RECOVERY_DIR="${BACKUP_BASE}_recovery"
RECOVERY_ENTRY="$RECOVERY_DIR/recovery.sh"
BACKUP_FILE=
_backup_msg="未验证"
_restore_failed=
_restore_ok=
_boot_error=
_backup_ok=0
_recovery_ok=0
_module_clean=0
_module_contents_msg="未处理"
_module_remove_msg="未启动"
_module_cleanup_msg="尚未处理"
_recovery_msg="未准备"

log_failure() {
  _restore_failed="${_restore_failed}${_restore_failed:+、}$1"
  echo "还原失败：$1" >&2
}

process_starttime() {
  _stat=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
  _stat=${_stat##*) }
  set -- $_stat
  shift 19
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  printf '%s' "$1"
}

process_matches_script() {
  _p="$1"; _expected="$2"; _start="$3"
  case "$_p" in ''|*[!0-9]*) return 1 ;; esac
  [ -r "/proc/$_p/cmdline" ] || return 1
  _cmd=$(tr '\000' '\n' < "/proc/$_p/cmdline" 2>/dev/null) || return 1
  printf '%s\n' "$_cmd" | grep -Fqx -- "$_expected" || return 1
  [ -z "$_start" ] || [ "$(process_starttime "$_p")" = "$_start" ]
}

stop_boot_watcher() {
  for _expected in "$MODDIR/engine/boot.sh" "$MODDIR/engine/xjdaemon.sh"; do
    _i=0
    while [ "$_i" -lt 10 ]; do
      _pids=
      for _p in /proc/[0-9]*/cmdline; do
        [ -e "$_p" ] || continue
        [ -r "$_p" ] || return 1
        _pid=${_p#/proc/}; _pid=${_pid%/cmdline}
        [ "$_pid" = "$$" ] && continue
        _args=$(tr '\000' '\n' < "$_p" 2>/dev/null) || return 1
        printf '%s\n' "$_args" | grep -Fqx -- "$_expected" && _pids="$_pids $_pid"
      done
      [ -n "$_pids" ] || break
      for _pid in $_pids; do
        if process_matches_script "$_pid" "$_expected" ""; then
          kill -TERM "$_pid" 2>/dev/null || { process_matches_script "$_pid" "$_expected" "" && return 1; }
        fi
      done
      sleep 1
      _i=$((_i + 1))
    done
    for _pid in $_pids; do
      process_matches_script "$_pid" "$_expected" "" || continue
      kill -KILL "$_pid" 2>/dev/null || return 1
    done
    sleep 1
    for _pid in $_pids; do
      process_matches_script "$_pid" "$_expected" "" && return 1
    done
  done
  return 0
}

copy_recovery_bundle() {
  [ -d "$DOWNLOAD" ] || mkdir -p "$DOWNLOAD" 2>/dev/null || return 1
  mkdir -p "$RECOVERY_DIR/module" 2>/dev/null || return 1
  cp -R "$MODDIR/engine" "$RECOVERY_DIR/module/engine" 2>/dev/null || return 1
  cp -R "$MODDIR/core" "$RECOVERY_DIR/module/core" 2>/dev/null || return 1
  for _item in module.prop default_settings.json backdrop; do
    [ ! -e "$MODDIR/$_item" ] || cp -R "$MODDIR/$_item" "$RECOVERY_DIR/module/$_item" 2>/dev/null || return 1
  done
  cat > "$RECOVERY_ENTRY" <<'EOF'
#!/system/bin/sh
BASE=${0%/*}
ENGINE="$BASE/module/engine/xjdaemon.sh"
CORE_STOP="$BASE/module/core/stop.sh"
[ -f "$ENGINE" ] && [ -f "$CORE_STOP" ] || { echo "恢复引擎/底层停止入口缺失" >&2; exit 1; }
[ -e /data/adb/rezhale_toolbox/state/uninstalling ] || {
  echo "卸载停机标记已清除；请先确认模块守护仍停止，再恢复节点。" >&2
  exit 1
}
sh "$CORE_STOP" restore || exit 1
sh "$ENGINE" --uninstall-restore
EOF
  chmod 0755 "$RECOVERY_ENTRY" 2>/dev/null || return 1
  [ -s "$RECOVERY_DIR/module/engine/xjdaemon.sh" ] &&
    [ -s "$RECOVERY_DIR/module/engine/xjctl.sh" ] &&
    [ -x "$RECOVERY_ENTRY" ]
}

hash_tree() (
  cd "$1" || exit 1
  find . -type f -exec sha256sum '{}' \; 2>/dev/null | LC_ALL=C sort
)

list_tree() (
  cd "$1" || exit 1
  find . -mindepth 1 -print 2>/dev/null | LC_ALL=C sort
)

verify_archive() {
  _archive="$1"; _kind="$2"; _tmp="$3"
  [ -s "$_archive" ] || return 1
  _size=$(wc -c < "$_archive" 2>/dev/null) || return 1
  case "$_size" in ''|*[!0-9]*) return 1 ;; esac
  [ "$_size" -gt 0 ] || return 1
  _sha=$(sha256sum "$_archive" 2>/dev/null | awk '{print $1}')
  case "$_sha" in ''|*[!0-9a-f]*) return 1 ;; esac
  case "$_kind" in
    zip) unzip -tqq "$_archive" >/dev/null 2>&1 || return 1
         unzip -qq "$_archive" -d "$_tmp/verify" >/dev/null 2>&1 || return 1 ;;
    tar) tar -tzf "$_archive" >/dev/null 2>&1 || return 1
         tar -xzf "$_archive" -C "$_tmp/verify" >/dev/null 2>&1 || return 1 ;;
    *) return 1 ;;
  esac
  hash_tree "$_tmp/stage/data" > "$_tmp/expected.hash" || return 1
  hash_tree "$_tmp/verify/data" > "$_tmp/actual.hash" || return 1
  cmp -s "$_tmp/expected.hash" "$_tmp/actual.hash" || return 1
  list_tree "$_tmp/stage/data" > "$_tmp/expected.list" || return 1
  list_tree "$_tmp/verify/data" > "$_tmp/actual.list" || return 1
  cmp -s "$_tmp/expected.list" "$_tmp/actual.list" || return 1
  [ ! -f "$DATA_DIR/config/settings.json" ] || [ -f "$_tmp/verify/data/config/settings.json" ] || return 1
  printf 'file=%s\nsize=%s\nsha256=%s\n' "$_archive" "$_size" "$_sha" > "${_archive}.verified" || return 1
  [ "$(wc -c < "$_archive" 2>/dev/null)" = "$(sed -n '2s/^size=//p' "${_archive}.verified")" ] || return 1
  [ "$(sha256sum "$_archive" 2>/dev/null | awk '{print $1}')" = "$(sed -n '3s/^sha256=//p' "${_archive}.verified")" ] || return 1
  return 0
}

make_user_backup() {
  [ -d "$DATA_DIR" ] || { _backup_msg="无用户数据目录"; _backup_ok=1; return 0; }
  [ -d "$DOWNLOAD" ] || mkdir -p "$DOWNLOAD" 2>/dev/null || { _backup_msg="下载目录不可用"; return 1; }
  _tmp="$DOWNLOAD/.rezhale_uninstall_stage_$$"
  mkdir -p "$_tmp/stage" "$_tmp/verify" 2>/dev/null || { _backup_msg="无法创建校验目录"; return 1; }
  cp -R "$DATA_DIR" "$_tmp/stage/data" 2>/dev/null || { _backup_msg="用户数据快照复制失败"; return 1; }
  [ -s "$MODDIR/core/config/settings.json" ] && [ -s "$MODDIR/core/config/battery.conf" ] || {
    _backup_msg="底层 配置缺失，拒绝删除且保留模块目录"; return 1;
  }
  mkdir -p "$_tmp/stage/data/backup/core" 2>/dev/null || { _backup_msg="底层 配置备份目录创建失败"; return 1; }
  cp -p "$MODDIR/core/config/settings.json" "$MODDIR/core/config/battery.conf" \
    "$_tmp/stage/data/backup/core/" 2>/dev/null || { _backup_msg="底层 配置备份失败"; return 1; }
  rm -rf "$_tmp/stage/data/recovery" "$_tmp/stage/data/battery/state/dtbo_backup" 2>/dev/null
  _created=0
  if command -v zip >/dev/null 2>&1 && command -v unzip >/dev/null 2>&1; then
    if (cd "$_tmp/stage" && zip -qr "${BACKUP_BASE}.zip" data 2>/dev/null) && verify_archive "${BACKUP_BASE}.zip" zip "$_tmp"; then
      BACKUP_FILE="${BACKUP_BASE}.zip"
      _created=1
    else
      mkdir -p "$_tmp/verify" 2>/dev/null
    fi
  fi
  if [ "$_created" != 1 ] && command -v tar >/dev/null 2>&1; then
    if tar -czf "${BACKUP_BASE}.tar.gz" -C "$_tmp/stage" data 2>/dev/null && verify_archive "${BACKUP_BASE}.tar.gz" tar "$_tmp"; then
      BACKUP_FILE="${BACKUP_BASE}.tar.gz"
      _created=1
    fi
  fi
  rm -rf "$_tmp" 2>/dev/null
  [ "$_created" = 1 ] || { _backup_msg="归档、大小、SHA-256、目录清单或文件摘要校验失败"; return 1; }
  _backup_ok=1
  _backup_msg="已验证：$BACKUP_FILE（大小与 SHA-256 清单已写入 .verified）"
  return 0
}

cleanup_state_markers() {
  rm -f "$STATE/uninstalling" "$STATE/uninstall.started" \
    "$STATE/daemon.pid" "$STATE/daemon.owner" "$STATE/boot.pid" \
    "$STATE/daemon.lock.d/pid" "$STATE/uninstall.restore.results" 2>/dev/null || return 1
  for _marker in "$STATE/uninstalling" "$STATE/uninstall.started" \
    "$STATE/daemon.pid" "$STATE/daemon.owner" "$STATE/boot.pid" \
    "$STATE/daemon.lock.d/pid" "$STATE/uninstall.restore.results"; do
    [ ! -e "$_marker" ] || return 1
  done
}

[ -d "$STATE" ] || mkdir -p "$STATE" 2>/dev/null || { echo "无法创建停机状态目录" >&2; exit 1; }
: > "$UNINSTALLING" 2>/dev/null || { echo "无法建立卸载停机标记" >&2; exit 1; }
printf '%s\n' "$(date '+%F %T')" > "$STATE/uninstall.started" 2>/dev/null

if ! stop_boot_watcher; then
  _boot_error="boot watcher 在 15 秒内未退出"
fi
if [ -n "$_boot_error" ]; then
  log_failure "$_boot_error"
else
  if copy_recovery_bundle; then
    _recovery_ok=1
    _recovery_msg="已准备：$RECOVERY_ENTRY"
  else
    log_failure "独立恢复工具/引擎资源复制失败；模块目录将保留"
  fi
  if sh "$MODDIR/core/stop.sh" restore; then
    _restore_ok="底层温控/电池控制"
  else
    _rc=$?
    log_failure "底层 停止或节点恢复（rc=$_rc）"
  fi
  if [ -z "$_restore_failed" ]; then
    if sh "$MODDIR/engine/xjdaemon.sh" --uninstall-restore; then
      _restore_ok="${_restore_ok}${_restore_ok:+、}背屏"
    else
      _rc=$?
      log_failure "背屏恢复（rc=$_rc）"
    fi
  fi
  if make_user_backup; then :; else log_failure "用户配置备份：$_backup_msg"; fi
fi

echo "还原成功项: ${_restore_ok:-无}"
echo "还原失败项: ${_restore_failed:-无}"
echo "用户数据备份: $_backup_msg"
echo "独立恢复入口: ${RECOVERY_ENTRY}（${_recovery_ok:+已准备}${_recovery_ok:-未准备}）"
echo "DTBO 备份路径本轮跳过，未复制、移动或删除。"

if [ -z "$_restore_failed" ] && [ "$_backup_ok" = 1 ] && [ "$_recovery_ok" = 1 ]; then
  echo "保留用户数据目录及配置、日志、温控/DTBO备份：$DATA_DIR"
  case "$MODDIR" in
    /data/adb/modules/*|/data/adb/modules_update/*)
      case "${MODDIR%/*}" in
        /data/adb/modules|/data/adb/modules_update)
          _contents_rc=0
          find "$MODDIR" -mindepth 1 -maxdepth 1 ! -name 'uninstall.sh' -exec rm -rf {} + 2>/dev/null || _contents_rc=$?
          _remaining=$(find "$MODDIR" -mindepth 1 -maxdepth 1 ! -name 'uninstall.sh' -print 2>/dev/null)
          _list_rc=$?
          if [ "$_contents_rc" -eq 0 ] && [ "$_list_rc" -eq 0 ] && [ -z "$_remaining" ]; then
            _module_contents_msg="成功：未发现残留直接子项"
            _cleanup_result="$RECOVERY_DIR/module_cleanup.result"
            rm -f "$_cleanup_result" 2>/dev/null
            (
              sleep 2
              rm -rf "$MODDIR"
              _remove_rc=$?
              _module_entry=$(find "${MODDIR%/*}" -mindepth 1 -maxdepth 1 -name "${MODDIR##*/}" -print 2>/dev/null)
              _entry_rc=$?
              if [ "$_remove_rc" -eq 0 ] && [ "$_entry_rc" -eq 0 ] && [ -z "$_module_entry" ] && [ ! -e "$MODDIR" ]; then
                printf '0|module directory removed\n' > "$_cleanup_result"
                exit 0
              fi
              printf '1|module directory remains (rm rc=%s)\n' "$_remove_rc" > "$_cleanup_result"
              exit 1
            ) >/dev/null 2>&1 &
            _cleanup_pid=$!
            if wait "$_cleanup_pid"; then _remove_rc=0; else _remove_rc=$?; fi
            if [ "$_remove_rc" -eq 0 ] && [ -s "$_cleanup_result" ] &&
              [ "$(sed -n '1p' "$_cleanup_result" 2>/dev/null)" = '0|module directory removed' ] &&
              [ ! -e "$MODDIR" ]; then
              _module_remove_msg="成功：延迟删除进程已退出且模块目录不存在"
              _module_clean=1
              _module_cleanup_msg="模块内容清理及延迟目录删除均已验证成功"
            else
              _module_remove_msg="失败：延迟删除进程失败或目录仍存在"
              _module_cleanup_msg="延迟目录删除失败或验证不通过；独立恢复包已保留"
              printf 'module_cleanup=%s\n' "$_module_cleanup_msg" > "$RECOVERY_DIR/module_cleanup.result" 2>/dev/null
              log_failure "$_module_cleanup_msg"
            fi
          else
            _module_contents_msg="失败：内容清理命令失败或仍有直接子项"
            _module_cleanup_msg="模块内容清理失败或仍有直接子项；未启动目录删除，独立恢复包已保留"
            printf 'module_cleanup=%s\n' "$_module_cleanup_msg" > "$RECOVERY_DIR/module_cleanup.result" 2>/dev/null
            log_failure "$_module_cleanup_msg"
          fi
          ;;
        *)
          _module_cleanup_msg="模块路径不在允许的直接子项范围；未删除"
          log_failure "$_module_cleanup_msg"
          ;;
      esac
      ;;
    *)
      _module_cleanup_msg="模块路径不在允许的模块目录范围；未删除"
      log_failure "$_module_cleanup_msg"
      ;;
  esac
  if [ "$_module_clean" = 1 ]; then
    _recovery_msg="保留 底层 配置、状态与恢复资源备份：$RECOVERY_DIR"
  fi
fi

_rep="$DOWNLOAD/rezhale_toolbox_uninstall_${_ts}_report.txt"
_report_ok=0
_report_read_ok=0
_recovery_cleanup_ok=0
_report_owned=0
_report_id=
_report_tmp="$DOWNLOAD/.rezhale_toolbox_uninstall_report_$$.tmp"
_marker_msg="未清理"
write_uninstall_report() {
  _data_line="保留用户数据: $DATA_DIR"
  [ -d "$DATA_DIR" ] || _data_line="用户数据目录状态异常"
  _module_line="模块资源仍在: $MODDIR"
  [ -e "$MODDIR/module.prop" ] || _module_line="模块资源已清除或目录不可访问"
  _report_content=$(printf '%s\n' \
    '===== 卸载还原报告 =====' \
    "还原成功项: ${_restore_ok:-无}" \
    "还原失败项: ${_restore_failed:-无}" \
    "用户数据备份: $_backup_msg" \
    "独立恢复入口/恢复包状态: $_recovery_msg" \
    "模块内容清理: $_module_contents_msg" \
    "延迟模块目录删除: $_module_remove_msg" \
    "模块清理结果: $_module_cleanup_msg" \
    "停机标记清理: $_marker_msg" \
    'DTBO 备份路径本轮跳过，未复制、移动或删除。' \
    "$_data_line" \
    "$_module_line") || return 1
  _expected_size=$(printf '%s\n' "$_report_content" | wc -c) || return 1
  (set -C; : > "$_report_tmp") 2>/dev/null || return 1
  if ! printf '%s\n' "$_report_content" > "$_report_tmp" 2>/dev/null; then
    rm -f "$_report_tmp" 2>/dev/null
    return 1
  fi
  _actual_size=$(wc -c < "$_report_tmp" 2>/dev/null) || { rm -f "$_report_tmp" 2>/dev/null; return 1; }
  if [ "$_actual_size" != "$_expected_size" ] || [ ! -s "$_report_tmp" ] || ! cat "$_report_tmp" >/dev/null 2>&1; then
    rm -f "$_report_tmp" 2>/dev/null
    return 1
  fi
  if [ "$_report_owned" = 1 ]; then
    _current_report_id=$(ls -id "$_rep" 2>/dev/null | awk '{print $1}')
    if [ -z "$_report_id" ] || [ "$_current_report_id" != "$_report_id" ]; then
      rm -f "$_report_tmp" 2>/dev/null
      return 1
    fi
    mv -f "$_report_tmp" "$_rep" 2>/dev/null || { rm -f "$_report_tmp" 2>/dev/null; return 1; }
  else
    if [ -e "$_rep" ] || [ -L "$_rep" ]; then
      rm -f "$_report_tmp" 2>/dev/null
      return 1
    fi
    ln "$_report_tmp" "$_rep" 2>/dev/null || { rm -f "$_report_tmp" 2>/dev/null; return 1; }
    _report_owned=1
    rm -f "$_report_tmp" 2>/dev/null
  fi
  _report_id=$(ls -id "$_rep" 2>/dev/null | awk '{print $1}')
  [ -n "$_report_id" ] && [ -s "$_rep" ] && [ -r "$_rep" ] && [ "$(wc -c < "$_rep" 2>/dev/null)" = "$_expected_size" ] && cat "$_rep" >/dev/null 2>&1
}

if write_uninstall_report; then
  _report_ok=1
else
  _module_clean=0
  log_failure "卸载报告无法写入或验证；停机标记与独立恢复包保留"
fi

if [ "$_module_clean" = 1 ] && [ "$_report_ok" = 1 ]; then
  if cleanup_state_markers; then
    _marker_msg="成功：白名单标记均已删除并验证"
  else
    _marker_msg="失败：至少一个白名单标记仍存在或删除失败"
    _module_clean=0
    : > "$UNINSTALLING" 2>/dev/null
    log_failure "$_marker_msg；已尝试恢复卸载停机标记，独立恢复包保留"
  fi
  if write_uninstall_report; then
    _report_ok=1
  else
    _report_ok=0
    _module_clean=0
    : > "$UNINSTALLING" 2>/dev/null
    log_failure "卸载报告最终状态无法写入或验证；已尝试恢复卸载停机标记，独立恢复包保留"
  fi
fi

if cat "$_rep" 2>/dev/null; then
  _report_read_ok=1
else
  _report_read_ok=0
  _module_clean=0
  : > "$UNINSTALLING" 2>/dev/null
  log_failure "卸载报告读取失败；已尝试恢复卸载停机标记，独立恢复包保留"
fi
if [ -z "$_restore_failed" ] && [ "$_backup_ok" = 1 ] && [ "$_recovery_ok" = 1 ] && [ "$_module_clean" = 1 ] && [ "$_report_ok" = 1 ] && [ "$_report_read_ok" = 1 ]; then
  [ -d "$RECOVERY_DIR/module/core" ] && [ -f "$RECOVERY_ENTRY" ] && _recovery_cleanup_ok=1
fi
[ -z "$_restore_failed" ] && [ "$_backup_ok" = 1 ] && [ "$_recovery_ok" = 1 ] && [ "$_module_clean" = 1 ] && [ "$_report_ok" = 1 ] && [ "$_report_read_ok" = 1 ] && [ "$_recovery_cleanup_ok" = 1 ]
