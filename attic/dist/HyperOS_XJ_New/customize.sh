#!/system/bin/sh
SKIPUNZIP=0
MODPATH=${MODPATH:-/data/adb/modules_update/rezhale_toolbox}
MODDIR="$MODPATH"
DATA_DIR=/data/adb/rezhale_toolbox
OLD_DIR=/data/adb/modules/rezhale_toolbox
print() { ui_print "$@"; }

print " - 热炸了工具箱（新架构）"

_legacy_module=/data/adb/modules/HyperOS_XJ

[ "$(cd "$MODPATH" 2>/dev/null && pwd -P)" = "$MODPATH" ] &&
    [ "$(grep -cx 'id=rezhale_toolbox' "$MODPATH/module.prop" 2>/dev/null)" = 1 ] || {
    print " [!] 安装目录身份或真实路径不符，拒绝清洁安装"; exit 1;
}
for _target in "$OLD_DIR" "$_legacy_module" "$DATA_DIR" /data/adb/HyperOS_XJ; do
    case "$MODPATH/" in "$_target/"*) print " [!] 安装目录与旧来源重叠，停止安装"; exit 1 ;; esac
    case "$_target/" in "$MODPATH/"*) print " [!] 安装目录包含旧来源，停止安装"; exit 1 ;; esac
done
for _target in /data/adb /data/adb/modules; do
    [ ! -e "$_target" ] && [ ! -L "$_target" ] && continue
    [ "$(cd "$_target" 2>/dev/null && pwd -P)" = "$_target" ] || {
        print " [!] 模块父目录路径不安全，停止安装：$_target"; exit 1;
    }
done
for _target in "$DATA_DIR" "$DATA_DIR/config" "$DATA_DIR/cache" "$DATA_DIR/state" \
               "$DATA_DIR/log" "$DATA_DIR/battery" "$DATA_DIR/battery/state" "$DATA_DIR/backup"; do
    [ ! -L "$_target" ] || { print " [!] 数据目标包含符号链接，停止安装：$_target"; exit 1; }
done
mkdir -p "$DATA_DIR/config" "$DATA_DIR/cache" "$DATA_DIR/state" "$DATA_DIR/log" \
         "$DATA_DIR/battery/state" "$DATA_DIR/backup" || exit 1
_legacy_data=/data/adb/HyperOS_XJ

for _entry in "$OLD_DIR|rezhale_toolbox" "$_legacy_module|HyperOS_XJ"; do
    _path=${_entry%\|*}; _id=${_entry#*\|}
    [ -e "$_path" ] || [ -L "$_path" ] || continue
    [ ! -L "$_path" ] && [ -f "$_path/module.prop" ] && \
        [ "$(grep -cx "id=$_id" "$_path/module.prop" 2>/dev/null)" = 1 ] || {
        print " [!] 旧模块身份不匹配，停止安装并保留：$_path"; exit 1;
    }
done
if [ -e "$_legacy_data" ] || [ -L "$_legacy_data" ]; then
    [ ! -L "$_legacy_data" ] && [ -d "$_legacy_data" ] || {
        print " [!] 旧数据路径不安全，停止安装并保留：$_legacy_data"; exit 1;
    }
    if [ -e "$_legacy_data/engine/xjdaemon.sh" ] || [ -e "$_legacy_data/engine/boot.sh" ]; then
        [ -f "$_legacy_data/module.prop" ] && \
            [ "$(grep -cx 'id=HyperOS_XJ' "$_legacy_data/module.prop" 2>/dev/null)" = 1 ] || {
            print " [!] 旧数据目录存在运行引擎但缺少精确模块身份，拒绝恢复未知控制"; exit 1;
        }
    fi
fi

if [ -d "$OLD_DIR" ] && [ -d "$_legacy_module" ]; then
    print " [!] 检测到两个旧模块目录并存，无法确定唯一控制来源；停止安装且保留两者"
    exit 1
fi

_clean_root_safe() {
    local _root=$1
    [ ! -L "$_root" ] || return 1
    [ -e "$_root" ] || return 0
    [ -d "$_root" ] && [ "$(cd "$_root" 2>/dev/null && pwd -P)" = "$_root" ]
}

_old_core=
for _candidate in "$OLD_DIR/core" "$OLD_DIR/k5" "$_legacy_module/core" "$_legacy_module/k5"; do
    [ -f "$_candidate/stop.sh" ] || continue
    [ ! -L "$_candidate" ] && [ -z "$_old_core" ] || {
        print " [!] 旧底层来源不唯一或路径不安全，停止安装"; exit 1;
    }
    _old_core=$_candidate
done

for _target in "$OLD_DIR" "$_legacy_module" "$DATA_DIR" "$_legacy_data"; do
    _clean_root_safe "$_target" || { print " [!] 清理根目录身份或真实路径不符，停止安装：$_target"; exit 1; }
done
for _marker in "$MODPATH/disable" "$DATA_DIR/state/uninstalling"; do
    [ ! -L "$_marker" ] && { [ ! -e "$_marker" ] || [ -f "$_marker" ]; } && : > "$_marker" || {
        print " [!] 无法安全建立停机标记：$_marker"; exit 1;
    }
done
for _target in "$OLD_DIR" "$_legacy_module" "$_legacy_data"; do
    [ ! -d "$_target" ] && continue
    [ ! -L "$_target/disable" ] && { [ ! -e "$_target/disable" ] || [ -f "$_target/disable" ]; } &&
        : > "$_target/disable" || exit 1
done
_migration_backup=$(mktemp -d "$MODPATH/.legacy-restore-XXXXXX") || exit 1
_stop_exact() {
    _expected=$1
    _has_arg() {
        _target=$1 _args=$2
        _nl='
'
        case "$_nl$_args$_nl" in *"$_nl$_target$_nl"*) return 0 ;; esac
        return 1
    }
    _i=0
    _pids=
    while [ "$_i" -lt 6 ]; do
        _pids=
        for _p in /proc/[0-9]*/cmdline; do
            [ -e "$_p" ] || continue
            [ -r "$_p" ] || return 1
            _pid=${_p#/proc/}; _pid=${_pid%/cmdline}
            [ "$_pid" = "$$" ] && continue
            _args=$(tr '\000' '\n' < "$_p" 2>/dev/null) || { [ -e "$_p" ] && return 1; continue; }
            _has_arg "$_expected" "$_args" && _pids="$_pids $_pid"
        done
        [ -n "$_pids" ] || return 0
        for _pid in $_pids; do
            _p="/proc/$_pid/cmdline"
            [ -e "$_p" ] || continue
            [ -r "$_p" ] || return 1
            _args=$(tr '\000' '\n' < "$_p" 2>/dev/null) || { [ -e "$_p" ] && return 1; continue; }
            _has_arg "$_expected" "$_args" || continue
            kill -TERM "$_pid" 2>/dev/null || { kill -0 "$_pid" 2>/dev/null && return 1; }
        done
        sleep 1
        _i=$((_i + 1))
    done
    for _pid in $_pids; do
        _p="/proc/$_pid/cmdline"
        [ -e "$_p" ] || continue
        [ -r "$_p" ] || return 1
        _args=$(tr '\000' '\n' < "$_p" 2>/dev/null) || { [ -e "$_p" ] && return 1; continue; }
        _has_arg "$_expected" "$_args" || continue
        kill -KILL "$_pid" 2>/dev/null || { kill -0 "$_pid" 2>/dev/null && return 1; }
    done
    sleep 1
    for _pid in $_pids; do
        _p="/proc/$_pid/cmdline"
        [ -e "$_p" ] || continue
        [ -r "$_p" ] || return 1
        _args=$(tr '\000' '\n' < "$_p" 2>/dev/null) || { [ -e "$_p" ] && return 1; continue; }
        _has_arg "$_expected" "$_args" && return 1
    done
    return 0
}

for _engine in "$OLD_DIR/service.sh" "$OLD_DIR/engine/boot.sh" "$OLD_DIR/engine/xjdaemon.sh" \
               "$_legacy_module/service.sh" "$_legacy_module/engine/boot.sh" "$_legacy_module/engine/xjdaemon.sh" \
               "$_legacy_data/service.sh" "$_legacy_data/engine/boot.sh" "$_legacy_data/engine/xjdaemon.sh"; do
    [ -f "$_engine" ] || continue
    _stop_exact "$_engine" || { print " [!] 无法确认旧守护进程已停止：$_engine"; exit 1; }
done
_patch_legacy_battery() {
    local _base=$1 _lib="$1/engine/lib/battery.sh" _before _after _awk _tmp _reverse _saved _rc _bad
    [ -e "$_lib" ] || [ -L "$_lib" ] || return 0
    [ ! -L "$_base/engine" ] && [ ! -L "$_base/engine/lib" ] &&
        [ ! -L "$_lib" ] && [ -f "$_lib" ] && [ -r "$_lib" ] || return 1
    _bad='\$\{(recorded|target|spec|record)(%%\|\*|#\*\|)\}'
    grep -Eq "$_bad" "$_lib"
    _rc=$?
    [ "$_rc" = 1 ] && return 0
    [ "$_rc" = 0 ] || return 1
    _before=$(cat <<'EOF'
    case "$recorded" in *'|'*) local recorded_device=${recorded%%|*}; target=${recorded#*|}; target=${target%%|*} ;; *) blog "BAA target record invalid; unmount skipped"; return 1 ;; esac
  node=${spec%%|*}; original=${spec#*|}
  node=${record%%|*}
  record=${record#*|}
  original=${record%%|*}
  phase=${record#*|}
EOF
)
    _after=$(cat <<'EOF'
    case "$recorded" in *'|'*) local recorded_device=${recorded%%\|*}; target=${recorded#*\|}; target=${target%%\|*} ;; *) blog "BAA target record invalid; unmount skipped"; return 1 ;; esac
  node=${spec%%\|*}; original=${spec#*\|}
  node=${record%%\|*}
  record=${record#*\|}
  original=${record%%\|*}
  phase=${record#*\|}
EOF
)
    _awk='BEGIN {
            n=split(ENVIRON["XJ_PATCH_FROM"], from, "\n"); split(ENVIRON["XJ_PATCH_TO"], to, "\n")
            original=ENVIRON["XJ_PATCH_ORIGINAL"]
            if (original != "") while ((getline line < original) > 0) prior[line]=1
        }
        { for (i=1; i<=n; i++) if ($0 == from[i] || $0 == to[i]) {
            seen[i]++; if (original == "" || prior[to[i]]) $0=to[i]; break
        }; print }
        END { for (i=1; i<=n; i++) if (seen[i] > 1) exit 1 }'
    _tmp=$(mktemp "$_lib.compat.XXXXXX") || return 1
    _reverse=$(mktemp "$_migration_backup/legacy-verify.XXXXXX") || { rm -f "$_tmp"; return 1; }
    _saved="$_migration_backup/legacy-battery.sh"
    _rc=0
    if [ -e "$_saved" ] || [ -L "$_saved" ]; then
        _rc=1
    elif ! cp -p "$_lib" "$_saved" || ! cmp -s "$_lib" "$_saved"; then
        _rc=1
    elif ! cp -p "$_lib" "$_tmp" ||
         ! XJ_PATCH_ORIGINAL= XJ_PATCH_FROM="$_before" XJ_PATCH_TO="$_after" awk "$_awk" "$_saved" > "$_tmp" ||
         ! sh -n "$_tmp"; then
        _rc=1
    elif grep -Eq "$_bad" "$_tmp" || [ "$?" != 1 ]; then
        _rc=1
    elif XJ_PATCH_ORIGINAL="$_saved" XJ_PATCH_FROM="$_after" XJ_PATCH_TO="$_before" awk "$_awk" "$_tmp" > "$_reverse" &&
         cmp -s "$_reverse" "$_saved" && cmp -s "$_lib" "$_saved" &&
         cp -p "$_tmp" "$_reverse" && mv -f "$_tmp" "$_lib" && cmp -s "$_lib" "$_reverse"; then
        print " - 已备份并修正旧版恢复记录的 Shell 兼容性：$_saved"
    else
        _rc=1
    fi
    rm -f "$_tmp" "$_reverse"
    return "$_rc"
}

_restore_legacy_engine() {
    local _base=$1 _required
    _patch_legacy_battery "$_base" || {
        print " [!] 旧版恢复库无法安全修正或校验，保留备份并停止安装"; return 1;
    }
    sh "$_base/engine/xjdaemon.sh" --uninstall-restore || {
        print " [!] 旧模块恢复失败，拒绝启动新控制"; return 1;
    }
    for _required in '背屏叠加/时钟' 'BAA挂载与PSS' 'smart_fv与循环计数' '充电节点' '禁用引擎' '温控默认' '公版PPS验证节点'; do
        grep -Fqx "$_required|0" "$DATA_DIR/state/uninstall.restore.results" 2>/dev/null || {
            print " [!] 旧模块恢复结果缺失/失败：$_required；拒绝启动新控制"; return 1;
        }
    done
}

rm -f "$DATA_DIR/state/uninstall.restore.results" || exit 1
if [ -n "$_old_core" ]; then
    sh "$_old_core/stop.sh" restore || { print " [!] 旧底层停止/恢复失败，拒绝启动新控制"; exit 1; }
    sh "${_old_core%/*}/engine/xjdaemon.sh" --uninstall-restore || { print " [!] 旧底层模块背屏恢复失败，拒绝启动新控制"; exit 1; }
elif [ -f "$OLD_DIR/engine/xjdaemon.sh" ]; then
    _restore_legacy_engine "$OLD_DIR" || exit 1
elif [ -f "$_legacy_module/engine/xjdaemon.sh" ]; then
    _restore_legacy_engine "$_legacy_module" || exit 1
elif [ -f "$_legacy_data/engine/xjdaemon.sh" ]; then
    _restore_legacy_engine "$_legacy_data" || exit 1
elif [ -d "$OLD_DIR" ] || [ -d "$_legacy_module" ]; then
    print " [!] 旧模块缺少可识别的恢复入口，拒绝删除"; exit 1
fi

_clean_mount_safe() {
    local _target=$1 _info _relative
    _relative=/adb/${_target#*/data/adb/}
    for _info in /proc/self/mountinfo /proc/1/mountinfo; do
        [ -r "$_info" ] && awk -v p="$_target" -v q="$_relative" '
            function inside(v, base) { return v == base || index(v, base "/") == 1 }
            NF < 10 { bad=1 }
            { if (inside($4,p) || inside($4,q) || inside($5,p)) bad=1; count++ }
            END { exit (bad || !count) }
        ' "$_info" || return 1
    done
}

for _target in "$OLD_DIR" "$_legacy_module" "$_legacy_data" "$DATA_DIR"; do
    [ ! -L "$_target" ] && _clean_mount_safe "$_target" && _clean_root_safe "$_target" || {
        print " [!] 清理目标仍有挂载、链接或无法核验，已保持停机：$_target"; exit 1;
    }
done
for _target in "$OLD_DIR" "$_legacy_module" "$_legacy_data"; do
    [ -e "$_target" ] || continue
    rm -rf "$_target" && [ ! -e "$_target" ] || {
        print " [!] 旧模块清理失败，已保持停机：$_target"; exit 1;
    }
done
for _target in "$DATA_DIR"/* "$DATA_DIR"/.[!.]* "$DATA_DIR"/..?* \
               "$DATA_DIR/state"/* "$DATA_DIR/state"/.[!.]* "$DATA_DIR/state"/..?*; do
    [ -e "$_target" ] || [ -L "$_target" ] || continue
    case "$_target" in "$DATA_DIR/state"|"$DATA_DIR/state/uninstalling") continue ;; esac
    rm -rf "$_target" && [ ! -e "$_target" ] || {
        print " [!] 旧数据清理失败，已保持停机：$_target"; exit 1;
    }
done
mkdir -p "$DATA_DIR/config" "$DATA_DIR/cache" "$DATA_DIR/state" "$DATA_DIR/log" \
         "$DATA_DIR/battery/state" "$DATA_DIR/backup" || exit 1
cp -f "$MODPATH/default_settings.json" "$DATA_DIR/config/settings.json" || exit 1
if ! MODPATH="$MODPATH/core" MODDIR="$MODPATH/core" sh "$MODPATH/core/init.sh"; then
    print " [!] 底层配置初始化失败，停机标记保留"
    exit 1
fi
rm -rf "$_migration_backup" && [ ! -e "$_migration_backup" ] || exit 1

_apk="$MODPATH/app/rezhale_toolbox.apk"
_apk_ok=0
if [ -f "$_apk" ]; then
    # -r 覆盖安装保留旧数据；失败不先卸载绕签名（那会丢数据，也可能被当成绕过签名限制）。
    _out=$(pm install -r "$_apk" 2>&1)
    _rc=$?
    if [ "$_rc" -eq 0 ]; then
        _apk_ok=1
    else
        print " [!] App 安装失败（pm install 退出码 $_rc）：$(printf '%s\n' "$_out" | sed -n '1,2p' | tr '\n' ' ')"
        print " [!] 常见原因：新旧包签名不一致、系统拒绝降级、空间不足"
        print "     手动处理（模块数据保留）：备份后卸载 com.hyperos.xj，再安装 $_apk"
    fi
else
    print " [!] 模块内缺少 APK：$_apk（包不完整，App 不会装上）"
fi

# 安装结果以「已装包 vs 模块 module.prop」核对；设备上不假设有 aapt，只用 dumpsys。
# 只有版本对得上才报成功，安装失败或包没被替换时给可执行信息。
_mod_vc=$(sed -n 's/^versionCode=//p' "$MODPATH/module.prop" 2>/dev/null | head -n 1)
_mod_vn=$(sed -n 's/^version=//p' "$MODPATH/module.prop" 2>/dev/null | head -n 1)
_inst_vc=$(dumpsys package com.hyperos.xj 2>/dev/null | sed -n 's/.*versionCode=\([0-9][0-9]*\).*/\1/p' | head -n 1)
_inst_vn=$(dumpsys package com.hyperos.xj 2>/dev/null | sed -n 's/.*versionName=\([^ ]*\).*/\1/p' | head -n 1)
if [ -f "$_apk" ]; then
    if [ "$_apk_ok" != "1" ]; then
        print " [!] 本次没能装上 App（原因见上），模块其余功能照常。"
    elif ! pm path com.hyperos.xj >/dev/null 2>&1; then
        print " [!] pm 报告安装成功但查不到 com.hyperos.xj，请手动安装 $_apk"
    elif [ -z "$_inst_vc" ] || [ -z "$_inst_vn" ]; then
        print " [!] App 已安装，但读不到已装版本（dumpsys 不可用）：请到系统设置确认是 $_mod_vn ($_mod_vc)，否则手动安装 $_apk"
    elif [ "$_inst_vc" = "$_mod_vc" ] && [ "$_inst_vn" = "$_mod_vn" ]; then
        print " - App 已安装：$_inst_vn ($_inst_vc)，与模块版本一致（UI + 背屏 LSP 接口一体）"
        print " - 请在 LSPosed 中启用 com.hyperos.xj，scope 勾选 com.xiaomi.subscreencenter"
    else
        print " [!] App 版本与模块不一致：已装 $_inst_vn ($_inst_vc)，模块 $_mod_vn ($_mod_vc)"
        print "     多为系统没替换包（签名/降级限制）：手动安装 $_apk；仍失败则备份数据后卸载 com.hyperos.xj 再装"
    fi
fi

set_perm_recursive "$MODPATH" 0 0 0755 0644 2>/dev/null
for _s in "$MODPATH/service.sh" "$MODPATH/post-fs-data.sh" "$MODPATH/customize.sh" \
          "$MODPATH/uninstall.sh" "$MODPATH/action.sh" "$MODPATH"/engine/*.sh \
          "$MODPATH/core"/*.sh "$MODPATH/core/scripts"/*.sh "$MODPATH/core/scripts/battery"/*.sh; do
    [ -f "$_s" ] && set_perm "$_s" 0 0 0755 2>/dev/null
done
[ ! -f "$MODPATH/core/bin/freepps" ] || set_perm "$MODPATH/core/bin/freepps" 0 0 0755 2>/dev/null
for _s in "$MODPATH"/engine/lib/*.sh; do
    [ -f "$_s" ] && set_perm "$_s" 0 0 0644 2>/dev/null
done
set_perm "$MODPATH/module.prop" 0 0 0644 2>/dev/null
set_perm "$MODPATH/app/rezhale_toolbox.apk" 0 0 0644 2>/dev/null

rm -f "$MODPATH/disable" && [ ! -e "$MODPATH/disable" ] || exit 1
if [ -e "$DATA_DIR/state/uninstalling" ]; then
    if rm -f "$DATA_DIR/state/uninstalling" 2>/dev/null && [ ! -e "$DATA_DIR/state/uninstalling" ]; then
        print " - 已清理本模块卸载停机标记，清洁安装后可正常启动"
    else
        print " [!] 无法清理本模块卸载停机标记，安装失败并保持停机"
        exit 1
    fi
fi

print " - 完成。首次开机后工具箱底层接管温控/充电，背屏由工具箱独立维护。"
