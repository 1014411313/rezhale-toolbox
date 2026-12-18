#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */*) SELF_DIR="${SELF%/*}" ;;
    *) SELF_DIR="." ;;
esac
case "$SELF_DIR" in
    scripts) MODROOT="." ;;
    */scripts) MODROOT="${SELF_DIR%/scripts}" ;;
    *) MODROOT="$SELF_DIR" ;;
esac
MODDIR="${1:-$MODROOT}"
CMD="${2:-}"

case "$MODDIR" in
    probe|apply|tick|status|selfcheck|restore|log)
        CMD="$MODDIR"
        MODDIR="$MODROOT"
        ;;
esac

case "$MODDIR" in
    /*) ;;
    *) MODDIR=$(cd "$MODDIR" 2>/dev/null && pwd) ;;
esac

[ -n "$MODDIR" ] || exit 1
[ -f "$MODDIR/lib/common.sh" ] || exit 1
. "$MODDIR/lib/common.sh"

CONFDIR="$MODDIR/config"
LOCKDIR="$CONFDIR/.core_lock"
HEARTBEAT="$CONFDIR/.heartbeat"
PIDFILE="$CONFDIR/core.pid"
HEARTBEAT_LAST=0
LOCK_HELD=0
LOGDIR="$MODDIR/log"
LOGFILE="$LOGDIR/core.log"
BACKUP_DIR="$MODDIR/backup/thermal-config"
BACKUP_MIRROR="$MODDIR/backup/thermal-config"
PROFILE_FILE="$MODDIR/assets/profiles/default.conf"
SETTINGS_FILE="$CONFDIR/settings.json"
PROP_FILE="$MODDIR/module.prop"
PARENT_MODDIR="${MODDIR%/core}"

LAST_RESTART=0
FORCE=0
LAST_DESC=""
LAST_MODE=""
LAST_DESC_TS=0
THERMAL_CTX=""
IS_DAEMON=0

BUILD_VER=$(grep -m1 '^version=' "$PROP_FILE" 2>/dev/null | cut -d= -f2 | tr -d '\r')
[ -n "$BUILD_VER" ] || BUILD_VER="工具箱"

if [ -f "$CONFDIR/mtk_fix" ]; then MTK_MODE=1; else MTK_MODE=0; fi

BAT_TEMP=0
BAT_CUR=0
BAT_CAP=0
BAT_VOLT=0
BAT_STATUS="Unknown"
IS_CHARGING=0

mkdir -p "$CONFDIR" "$LOGDIR" 2>/dev/null

log() {
    tc_log "$LOGFILE" "$*"
}

lock_acquire() {
    local i=0 owner mt now
    while ! mkdir "$LOCKDIR" 2>/dev/null; do
        owner=$(cat "$LOCKDIR/pid" 2>/dev/null)
        if tc_uint "$owner" && ! tc_proc_matches "$owner" "thermal_core.sh"; then
            rm -rf "$LOCKDIR" 2>/dev/null
            continue
        fi
        mt=$(stat -c %Y "$LOCKDIR" 2>/dev/null)
        now=$(tc_now)
        if tc_uint "$mt" && tc_uint "$now" && [ $((now - mt)) -gt 600 ]; then
            rm -rf "$LOCKDIR" 2>/dev/null
            continue
        fi
        i=$((i + 1))
        [ "$i" -ge 20 ] && return 1
        sleep 1
    done
    printf '%s' "$$" > "$LOCKDIR/pid" 2>/dev/null
    LOCK_HELD=1
    return 0
}

lock_release() {
    [ "$LOCK_HELD" = "1" ] || return 0
    rm -rf "$LOCKDIR" 2>/dev/null
    LOCK_HELD=0
}

conf() {
    tc_settings_get "$1" "$2"
}

profile_get() {
    tc_profile_get "$1" "$2"
}

init_profile() {
    local model
    model=$(getprop ro.product.model 2>/dev/null)
    PROFILE_FILE="$MODDIR/assets/profiles/default.conf"
    if [ -n "$model" ]; then
        [ -f "$MODDIR/assets/profiles/$model.conf" ] && PROFILE_FILE="$MODDIR/assets/profiles/$model.conf"
        [ -f "$MODDIR/assets/profiles/$(printf '%s' "$model" | tr ' ' '_').conf" ] && PROFILE_FILE="$MODDIR/assets/profiles/$(printf '%s' "$model" | tr ' ' '_').conf"
    fi
    POLL_INTERVAL=$(profile_get poll_interval 3)
    FG_INTERVAL=$(profile_get fg_scan_interval "$(profile_get foreground_interval 10)")
    BYPASS_DEFAULT=$(profile_get bypass_current 500000)
    COOLDOWN=$(profile_get restart_cooldown 6)
    ENABLE_GUARD=$(profile_get enable_guard 1)
    TEMP_GUARD=$(profile_get temp_guard 480)
    LOCK_CONF=$(profile_get lock_conf 1)
    POLL_INTERVAL=$(tc_int "$POLL_INTERVAL" 3)
    FG_INTERVAL=$(tc_int "$FG_INTERVAL" 10)
    COOLDOWN=$(tc_int "$COOLDOWN" 6)
    TEMP_GUARD=$(tc_int "$TEMP_GUARD" 480)
    BYPASS_DEFAULT=$(tc_int "$BYPASS_DEFAULT" 500000)
    [ "$POLL_INTERVAL" -lt 1 ] && POLL_INTERVAL=1
    [ "$POLL_INTERVAL" -gt 60 ] && POLL_INTERVAL=60
    [ "$FG_INTERVAL" -lt 1 ] && FG_INTERVAL=1
    [ "$FG_INTERVAL" -gt 600 ] && FG_INTERVAL=600
    [ "$FG_INTERVAL" -lt "$POLL_INTERVAL" ] && FG_INTERVAL="$POLL_INTERVAL"
    [ "$COOLDOWN" -gt 3600 ] && COOLDOWN=3600
    [ "$TEMP_GUARD" -gt 1000 ] && TEMP_GUARD=1000
    case "$ENABLE_GUARD" in 0|1) ;; *) ENABLE_GUARD=1 ;; esac
    case "$LOCK_CONF" in 0|1) ;; *) LOCK_CONF=1 ;; esac
}

uniform_mode() {
    local dm sl
    dm=$(conf default_mode default)
    tc_valid_mode "$dm" || return 1
    [ "$dm" = "default" ] && return 1
    [ "$(conf charge_mode true)" = "true" ] || return 1
    [ "$(conf charge_level unlimited)" = "$dm" ] || return 1
    [ "$(conf time_level level_1)" = "$dm" ] || return 1
    sl=$(conf sleep_level "")
    [ -n "$sl" ] && [ "$sl" != "$dm" ] && return 1
    if [ "$(conf game_mode true)" = "true" ]; then
        [ "$(conf game_level unlimited)" = "$dm" ] || return 1
        case "$(conf game_fps 0)" in
            ''|0|null|false) ;;
            *) return 1 ;;
        esac
    fi
    printf '%s' "$dm"
    return 0
}

uniform_mode_cached() {
    local sig last m
    sig=$(tc_md5 "$SETTINGS_FILE")
    last=$(cat "$CONFDIR/.uni_sig" 2>/dev/null)
    if [ -z "$sig" ] || [ "$sig" != "$last" ]; then
        m=$(uniform_mode)
        tc_atomic_write "$CONFDIR/.uni_cache" "$m"
        [ -n "$sig" ] && tc_atomic_write "$CONFDIR/.uni_sig" "$sig"
        printf '%s' "$m"
        return 0
    fi
    cat "$CONFDIR/.uni_cache" 2>/dev/null
}

src_for_mode() {
    case "$1" in
        unlimited) printf '%s' "$MODDIR/assets/thermal/t_blank" ;;
        level_1|level_2|level_3|level_4|level_5) printf '%s' "$MODDIR/assets/thermal/${1#level_}/thermal-scene.conf" ;;
        *) printf '' ;;
    esac
}

set_desc() {
    tc_set_desc "$PROP_FILE" "$1"
}

set_status_err() {
    local d="异常｜$1"
    set_desc "$d"
    LAST_DESC="$d"
    LAST_MODE=""
    LAST_DESC_TS=$(tc_now)
    log "错误: $1"
}

update_status() {
    local mode="$1" desc t now
    desc="运行中｜$(tc_mode_label "$mode")"
    t=$(cat /sys/class/power_supply/battery/temp 2>/dev/null)
    case "$t" in
        ''|*[!0-9-]*) desc="$desc｜--.-℃" ;;
        *)
            [ "$t" -lt 0 ] && t=0
            desc="$desc｜$((t / 10)).$((t % 10))℃"
            ;;
    esac
    [ "$desc" = "$LAST_DESC" ] && return 0
    now=$(tc_now)
    if [ "$mode" = "$LAST_MODE" ] && tc_uint "$now" && [ $((now - LAST_DESC_TS)) -lt 60 ]; then
        return 0
    fi
    set_desc "$desc"
    LAST_DESC="$desc"
    LAST_MODE="$mode"
    LAST_DESC_TS="$now"
}

detect_daemon() {
    local d
    for d in mi_thermald thermal-engine thermald thermal-manager; do
        if command -v "$d" >/dev/null 2>&1 \
           || [ -x "/system/bin/$d" ] || [ -x "/vendor/bin/$d" ] \
           || [ -x "/system/vendor/bin/$d" ] || [ -x "/system_ext/bin/$d" ]; then
            printf '%s' "$d"
            return 0
        fi
    done
    return 1
}

daemon_running() {
    local d c
    [ -n "$THERMAL_DAEMON" ] || return 1
    if command -v pgrep >/dev/null 2>&1; then
        pgrep -f "$THERMAL_DAEMON" >/dev/null 2>&1 && return 0
    fi
    for d in /proc/[0-9]*; do
        [ -r "$d/cmdline" ] || continue
        c=$(tr '\0' ' ' < "$d/cmdline" 2>/dev/null)
        case "$c" in
            *"$THERMAL_DAEMON"*) return 0 ;;
        esac
    done
    return 1
}

detect_thermal_path() {
    local p
    for p in /data/vendor/thermal/config /data/thermal/config /data/vendor/thermal/thermal-config; do
        if [ -d "$p" ]; then printf '%s' "$p"; return 0; fi
    done
    if [ -d /data/vendor/thermal ] || [ ! -d /data/thermal ]; then
        printf '%s' "/data/vendor/thermal/config"
    else
        printf '%s' "/data/thermal/config"
    fi
}

detect_charge_node() {
    local n ov
    ov=$(profile_get charge_node "")
    case "$ov" in
        /sys/*) ;;
        *) ov="" ;;
    esac
    if [ -n "$ov" ] && [ -f "$ov" ] && [ -w "$ov" ]; then printf '%s' "$ov"; return 0; fi
    for n in /sys/class/xm_power/charger/charger_thermal/wired_chg_curr \
             /sys/class/power_supply/battery/constant_charge_current_max \
             /sys/class/power_supply/battery/charge_control_limit \
             /sys/class/power_supply/battery/constant_charge_current \
             /sys/class/power_supply/battery/input_current_limit; do
        if [ -f "$n" ] && [ -w "$n" ]; then printf '%s' "$n"; return 0; fi
    done
    return 1
}

detect_voltage_node() {
    local n
    for n in /sys/class/power_supply/battery/voltage_now \
             /sys/class/power_supply/battery/voltage_ocv; do
        if [ -f "$n" ]; then printf '%s' "$n"; return 0; fi
    done
    return 1
}

probe() {
    THERMAL_DAEMON=$(detect_daemon)
    THERMAL_PATH=$(detect_thermal_path)
    CHARGE_NODE=$(detect_charge_node)
    VOLTAGE_NODE=$(detect_voltage_node)
    PLATFORM=$(getprop ro.board.platform 2>/dev/null)
    MODEL=$(getprop ro.product.model 2>/dev/null)
    MARKET_NAME=$(getprop ro.product.marketname 2>/dev/null)
    [ -z "$MARKET_NAME" ] && MARKET_NAME="$MODEL"
    OS_VER=$(getprop ro.mi.os.version.incremental 2>/dev/null | sed 's/OS//' | cut -d'.' -f1)
    [ -z "$OS_VER" ] && OS_VER=$(getprop ro.miui.ui.version.name 2>/dev/null)

    tc_atomic_write "$CONFDIR/rt_thermal_daemon" "$THERMAL_DAEMON"
    tc_atomic_write "$CONFDIR/rt_thermal_path" "$THERMAL_PATH"
    tc_atomic_write "$CONFDIR/rt_charge_node" "$CHARGE_NODE"
    tc_atomic_write "$CONFDIR/rt_voltage_node" "$VOLTAGE_NODE"
    tc_atomic_write "$CONFDIR/rt_platform" "$PLATFORM"
    tc_atomic_write "$CONFDIR/rt_model" "$MODEL"

    printf '{"thermal_daemon":"%s","os_version":"%s","thermal_path":"%s","charge_node":"%s","voltage_node":"%s","platform":"%s","model":"%s","market_name":"%s","build":"%s"}\n' \
        "$(tc_json_escape "$THERMAL_DAEMON")" "$(tc_json_escape "$OS_VER")" \
        "$(tc_json_escape "$THERMAL_PATH")" "$(tc_json_escape "$CHARGE_NODE")" \
        "$(tc_json_escape "$VOLTAGE_NODE")" "$(tc_json_escape "$PLATFORM")" \
        "$(tc_json_escape "$MODEL")" "$(tc_json_escape "$MARKET_NAME")" \
        "$(tc_json_escape "$BUILD_VER")" > "$CONFDIR/runtime.json.tmp" 2>/dev/null \
        && mv -f "$CONFDIR/runtime.json.tmp" "$CONFDIR/runtime.json" 2>/dev/null

    log "探测: daemon=${THERMAL_DAEMON:-无} path=$THERMAL_PATH node=${CHARGE_NODE:-无} platform=$PLATFORM"
    [ -n "$THERMAL_DAEMON" ]
}

bootstrap() {
    THERMAL_DAEMON=$(cat "$CONFDIR/rt_thermal_daemon" 2>/dev/null)
    THERMAL_PATH=$(cat "$CONFDIR/rt_thermal_path" 2>/dev/null)
    CHARGE_NODE=$(cat "$CONFDIR/rt_charge_node" 2>/dev/null)
    case "$THERMAL_PATH" in
        /data/*/config|/data/*/thermal-config) ;;
        *) THERMAL_PATH="" ;;
    esac
    if [ -z "$THERMAL_DAEMON" ] || [ -z "$THERMAL_PATH" ] || [ ! -d "$THERMAL_PATH" ]; then
        probe || return 1
    fi
    [ -n "$CHARGE_NODE" ] || CHARGE_NODE=$(detect_charge_node)
    case "$CHARGE_NODE" in
        /sys/*) ;;
        *) CHARGE_NODE="" ;;
    esac
    return 0
}

ensure_thermal_dir() {
    case "$THERMAL_PATH" in
        /data/*/config|/data/*/thermal-config) ;;
        *) log "温控目录异常，拒绝创建：${THERMAL_PATH:-空}"; return 1 ;;
    esac
    if [ -f "$CONFDIR/.dir_ok" ] && [ -d "$THERMAL_PATH" ] \
       && [ "$(cat "$CONFDIR/.dir_ok" 2>/dev/null)" = "$THERMAL_PATH" ]; then
        return 0
    fi
    local parent ctx
    parent=$(dirname "$THERMAL_PATH")
    [ -d "$THERMAL_PATH" ] && THERMAL_CTX=$(tc_context_of "$THERMAL_PATH")
    [ -n "$THERMAL_CTX" ] || THERMAL_CTX=$(tc_context_of "$parent")
    chattr -R -i -a "$parent" 2>/dev/null
    if [ ! -d "$THERMAL_PATH" ]; then
        rm -f "$THERMAL_PATH" 2>/dev/null
        if [ ! -d "$parent" ]; then
            chattr -i -a "$(dirname "$parent")" 2>/dev/null
            rm -f "$parent" 2>/dev/null
            mkdir -p "$parent" 2>/dev/null
        fi
        mkdir -p "$THERMAL_PATH" 2>/dev/null
    fi
    chown root:system "$parent" "$THERMAL_PATH" 2>/dev/null
    chown -R root:system "$THERMAL_PATH" 2>/dev/null
    chmod 0771 "$parent" "$THERMAL_PATH" 2>/dev/null
    chmod -R 0771 "$THERMAL_PATH" 2>/dev/null
    if [ -n "$THERMAL_CTX" ]; then
        tc_apply_context "$THERMAL_PATH" "$THERMAL_CTX"
    else
        chcon -R u:object_r:thermal_data_file:s0 "$THERMAL_PATH" 2>/dev/null
    fi
    printf '%s' "$THERMAL_PATH" > "$CONFDIR/.dir_ok"
}

backup_ready() {
    tc_backup_valid "$BACKUP_DIR" || tc_backup_valid "$BACKUP_MIRROR"
}

backup_source() {
    if tc_backup_valid "$BACKUP_DIR"; then printf '%s' "$BACKUP_DIR"; else printf '%s' "$BACKUP_MIRROR"; fi
}

thermal_dirty() {
    local f
    [ -d "$THERMAL_PATH" ] || return 1
    for f in "$THERMAL_PATH"/* "$THERMAL_PATH"/.[!.]*; do
        [ -f "$f" ] || continue
        case "$f" in
            */.done) continue ;;
        esac
        tc_is_payload "$f" "$MODDIR" && return 0
    done
    return 1
}

factory_backup() {
    local n
    [ -n "$THERMAL_PATH" ] || bootstrap
    if backup_ready; then
        if tc_backup_valid "$BACKUP_DIR" && ! tc_backup_valid "$BACKUP_MIRROR"; then
            tc_copy_tree "$BACKUP_DIR" "$BACKUP_MIRROR"
        fi
        return 0
    fi
    [ -d "$THERMAL_PATH" ] || { log "原厂备份: 配置目录不存在，稍后重试"; return 1; }
    n=$(ls -A "$THERMAL_PATH" 2>/dev/null | wc -l)
    if [ "${n:-0}" -eq 0 ]; then
        log "原厂备份: 目录为空（可能被其它模块清理过），跳过"
        return 1
    fi
    if thermal_dirty; then
        log "原厂备份: 当前配置含模块写入内容，跳过以避免污染"
        return 1
    fi
    mkdir -p "$BACKUP_DIR" 2>/dev/null
    tc_copy_tree "$THERMAL_PATH" "$BACKUP_DIR"
    printf '%s from=%s files=%s\n' "$(date '+%F %T')" "$THERMAL_PATH" "$n" > "$BACKUP_DIR/.done"
    tc_copy_tree "$BACKUP_DIR" "$BACKUP_MIRROR"
    log "原厂备份完成: ${n} 个文件 → $BACKUP_DIR"
    return 0
}

restore_factory() {
    local bk ctx strict="${1:-}"
    bk=$(backup_source)
    ctx=$(tc_context_of "$THERMAL_PATH")
    [ -n "$ctx" ] || ctx="$THERMAL_CTX"
    case "$THERMAL_PATH" in
        */config|*/thermal-config) ;;
        *) set_status_err "温控目录异常，拒绝清空"; return 1 ;;
    esac
    if ! tc_backup_valid "$bk"; then
        [ "$strict" = "strict" ] && { log "恢复失败：缺少有效原厂温控备份"; return 1; }
        log "无原厂备份，交由守护进程重新生成默认配置"
        unlock_files || return 1
        chattr -R -i -a "$THERMAL_PATH" 2>/dev/null
        rm -rf "$THERMAL_PATH"/* 2>/dev/null || return 1
        rm -f "$THERMAL_PATH"/.[!.]* 2>/dev/null || return 1
        return 0
    fi
    unlock_files || { log "恢复失败：无法解除温控配置锁定"; return 1; }
    chattr -R -i -a "$THERMAL_PATH" 2>/dev/null
    rm -rf "$THERMAL_PATH"/* 2>/dev/null || return 1
    rm -f "$THERMAL_PATH"/.[!.]* 2>/dev/null || return 1
    tc_copy_tree "$bk" "$THERMAL_PATH" || { log "恢复失败：温控配置复制失败"; return 1; }
    rm -f "$THERMAL_PATH/.done" 2>/dev/null || return 1
    for f in "$bk"/*; do
        [ -f "$f" ] || continue
        [ -f "$THERMAL_PATH/${f##*/}" ] || { log "恢复失败：文件缺失 ${f##*/}"; return 1; }
        [ "$(tc_md5 "$f")" = "$(tc_md5 "$THERMAL_PATH/${f##*/}")" ] || { log "恢复失败：文件校验不符 ${f##*/}"; return 1; }
    done
    chown -R root:system "$THERMAL_PATH" 2>/dev/null || return 1
    chmod -R 0771 "$THERMAL_PATH" 2>/dev/null || return 1
    if [ -n "$ctx" ]; then
        tc_apply_context "$THERMAL_PATH" "$ctx" || return 1
    else
        chcon -R u:object_r:thermal_data_file:s0 "$THERMAL_PATH" 2>/dev/null || return 1
    fi
    printf '%s' "$THERMAL_PATH" > "$CONFDIR/.dir_ok" || return 1
    return 0
}

charge_node_now() {
    local ov n
    ov=$(profile_get charge_node "")
    case "$ov" in
        /sys/*) ;;
        *) ov="" ;;
    esac
    if [ -n "$ov" ] && [ -f "$ov" ] && [ -w "$ov" ]; then printf '%s' "$ov"; return 0; fi
    n=$(cat "$CONFDIR/rt_charge_node" 2>/dev/null)
    case "$n" in
        /sys/*) ;;
        *) n="" ;;
    esac
    if [ -n "$n" ] && [ -f "$n" ] && [ -w "$n" ]; then printf '%s' "$n"; return 0; fi
    detect_charge_node
}

save_charge_orig() {
    local refresh="$1" node v
    [ "$MTK_MODE" = "1" ] && return 0
    node=$(charge_node_now)
    [ -n "$node" ] || return 1
    if [ -s "$CONFDIR/rt_charge_orig" ] && [ "$refresh" != "refresh" ]; then
        return 0
    fi
    v=$(cat "$node" 2>/dev/null)
    case "$v" in
        ''|*[!0-9]*|0) log "充电电流原值不可用(node=$node v=$v)，将不做回写"; return 1 ;;
    esac
    tc_atomic_write "$CONFDIR/rt_charge_orig" "$v"
    tc_atomic_write "$CONFDIR/rt_charge_node" "$node"
    log "记录充电电流原值 = $v ($node)"
    return 0
}

set_charge_current() {
    local target="$1" strict="${2:-}" node cur last="" written=0 failed=0
    [ "$MTK_MODE" = "1" ] && return 0
    case "$target" in ''|*[!0-9]*) return 1 ;; esac
    for node in $(charge_node_now) $(cat "$CONFDIR/rt_charge_node" 2>/dev/null); do
        [ -n "$node" ] || continue
        [ "$node" = "$last" ] && continue
        last="$node"
        if [ ! -f "$node" ]; then
            [ "$strict" = "strict" ] && failed=1
            continue
        fi
        if [ ! -w "$node" ]; then
            [ "$strict" = "strict" ] && failed=1
            continue
        fi
        cur=$(cat "$node" 2>/dev/null)
        if [ "$cur" != "$target" ]; then
            chmod 0644 "$node" 2>/dev/null
            if ! printf '%s' "$target" > "$node" 2>/dev/null; then
                log "写入充电电流失败: $node=$target"
                failed=1
                continue
            fi
        fi
        if [ "$strict" = "strict" ]; then
            cur=$(cat "$node" 2>/dev/null)
            if [ "$cur" = "$target" ]; then written=1; else failed=1; fi
        fi
    done
    if [ "$strict" = "strict" ]; then [ "$failed" = "0" ] && [ "$written" = "1" ]; return $?; fi
    return 0
}

bypass_current() {
    local v orig
    v=$(conf bypass_current "$BYPASS_DEFAULT")
    v=$(tc_int "$v" 500000)
    orig=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
    [ "$v" -lt 500000 ] && v=500000
    if tc_uint "$orig" && [ "$orig" -gt 0 ] && [ "$v" -gt "$orig" ]; then
        v="$orig"
    fi
    printf '%s' "$v"
}

scan_thermal_dir() {
    local d
    for d in /system/vendor/etc /vendor/etc /odm/etc /system_ext/etc /system/etc; do
        [ -d "$d" ] && printf '%s\n' "$d"
    done
}

refresh_thermal_list() {
    local d f
    : > "$MODDIR/state/thermal_list" 2>/dev/null
    for d in $(scan_thermal_dir); do
        for f in "$d"/thermal*.conf; do
            [ -f "$f" ] && basename "$f"
        done
    done | sort -u > "$MODDIR/state/thermal_list" 2>/dev/null
    [ -s "$MODDIR/state/thermal_list" ]
}

write_map_files() {
    local i d n=0
    [ -s "$MODDIR/state/thermal_list" ] || refresh_thermal_list
    grep -i 'thermal-' "$MODDIR/state/thermal_list" 2>/dev/null | grep -i '\-map' | grep -iv '\-region\-map' > "$CONFDIR/.maps" 2>/dev/null
    while read -r i; do
        [ -n "$i" ] || continue
        for d in $(scan_thermal_dir); do
            if [ -f "$d/$i" ]; then
                cp -f "$MODDIR/assets/thermal/t_map" "$THERMAL_PATH/$i" 2>/dev/null && n=$((n + 1))
                break
            fi
        done
    done < "$CONFDIR/.maps"
    printf '%s' "$n"
}

lock_files() {
    local f
    [ "$LOCK_CONF" = "1" ] || return 0
    [ -f "$CONFDIR/.lock_fail" ] && return 0
    [ -f "$CONFDIR/.lock_unsupported" ] && return 0
    if ! chattr +i "$THERMAL_PATH/thermal-normal.conf" 2>/dev/null; then
        printf '1' > "$CONFDIR/.lock_unsupported"
        log "配置锁定不可用（当前文件系统不支持 chattr +i）"
        return 0
    fi
    [ -f "$CONFDIR/.maps" ] || return 0
    while read -r f; do
        [ -n "$f" ] && [ -f "$THERMAL_PATH/$f" ] && chattr +i "$THERMAL_PATH/$f" 2>/dev/null
    done < "$CONFDIR/.maps"
    return 0
}

unlock_files() {
    [ -n "$THERMAL_PATH" ] || return 0
    chattr -R -i -a "$THERMAL_PATH" 2>/dev/null
    return 0
}

daemon_ctl() {
    local action="$1" d="$THERMAL_DAEMON"
    [ -n "$d" ] || return 1
    case "$action" in
        stop)
            if command -v stop >/dev/null 2>&1; then stop "$d" 2>/dev/null
            else setprop "ctl.stop" "$d" 2>/dev/null
            fi
            ;;
        start)
            if command -v start >/dev/null 2>&1; then start "$d" 2>/dev/null
            else setprop "ctl.start" "$d" 2>/dev/null
            fi
            ;;
        restart)
            if command -v restart >/dev/null 2>&1; then restart "$d" 2>/dev/null
            else setprop "ctl.restart" "$d" 2>/dev/null
            fi
            ;;
    esac
}

restart_daemon() {
    local now i t
    now=$(tc_now)
    now=$(tc_int "$now" 0)
    if [ "$FORCE" != "1" ] && [ "${LAST_RESTART:-0}" -gt 0 ] && [ $((now - LAST_RESTART)) -lt "$COOLDOWN" ]; then
        log "重启节流: 距上次 $((now - LAST_RESTART))s < ${COOLDOWN}s"
        return 0
    fi
    LAST_RESTART=$now
    printf '%s' "$now" > "$CONFDIR/.last_restart"
    unlock_files
    daemon_ctl stop
    sleep 1
    daemon_ctl start
    i=0
    while [ "$i" -lt 5 ]; do
        sleep 1
        daemon_running && break
        i=$((i + 1))
    done
    if ! daemon_running; then
        daemon_ctl restart
        sleep 2
    fi
    if daemon_running; then
        rm -f "$CONFDIR/.daemon_down" 2>/dev/null
    else
        printf '1' > "$CONFDIR/.daemon_down"
        log "警告: $THERMAL_DAEMON 重启后未运行（部分机型首次开机需更久）"
    fi
    t=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
    if [ "$(cat "$CONFDIR/bypass_active" 2>/dev/null)" = "1" ]; then
        t=$(bypass_current)
    fi
    case "$t" in ''|*[!0-9]*) ;; *) set_charge_current "$t" ;; esac
    log "已重启温控进程 ${THERMAL_DAEMON:-未知}"
    return 0
}

apply_conf_mode() {
    local mode="$1" src="$2" tmd5 curmd5 curname n
    ensure_thermal_dir
    tmd5=$(tc_md5 "$src")
    curmd5=$(tc_md5 "$THERMAL_PATH/thermal-normal.conf")
    curname=$(cat "$CONFDIR/current_mode" 2>/dev/null)
    if [ -z "$tmd5" ]; then
        set_status_err "档位文件读取失败: $(basename "$src")"
        return 1
    fi
    if [ "$curmd5" != "$tmd5" ] || [ "$curname" != "$mode" ]; then
        unlock_files
        ensure_thermal_dir
        if ! cp -f "$src" "$THERMAL_PATH/thermal-normal.conf" 2>/dev/null; then
            set_status_err "写入温控配置失败（权限/只读）"
            return 1
        fi
        n=$(write_map_files)
        restart_daemon
        lock_files
        tc_atomic_write "$CONFDIR/current_mode" "$mode"
        update_status "$mode"
        log "切换 → $(tc_mode_label "$mode")，map=$n"
    fi
    return 0
}

thermal_sig() {
    local p="$1"
    [ -d "$p" ] || { printf 'none'; return 0; }
    (
        cd "$p" 2>/dev/null || { printf 'none'; return 0; }
        for f in *; do
            [ -f "$f" ] && printf '%s=%s\n' "$f" "$(tc_md5 "$f")"
        done
    ) | md5sum 2>/dev/null | cut -d' ' -f1
}

apply_default() {
    local cur sig last nowsig
    cur=$(cat "$CONFDIR/current_mode" 2>/dev/null)
    sig=$(thermal_sig "$THERMAL_PATH")
    last=$(cat "$CONFDIR/.default_sig" 2>/dev/null)
    if [ "$cur" = "default" ] && [ -n "$last" ] && [ "$sig" = "$last" ]; then
        log "已是系统默认且配置未变更，跳过重复还原"
        return 0
    fi
    ensure_thermal_dir
    restore_factory || return 1
    restart_daemon
    tc_atomic_write "$CONFDIR/current_mode" "default"
    update_status default
    nowsig=$(thermal_sig "$THERMAL_PATH")
    tc_atomic_write "$CONFDIR/.default_sig" "$nowsig"
    log "切换 → 系统默认（已还原原厂配置，指纹=${nowsig}）"
    return 0
}

apply_bypass() {
    local src="$MODDIR/assets/thermal/t_bypass_0" tmd5 curmd5
    if [ "$MTK_MODE" = "1" ]; then
        log "天玑修复模式：旁路供电已禁用，忽略本次请求"
        return 0
    fi
    ensure_thermal_dir
    tmd5=$(tc_md5 "$src")
    curmd5=$(tc_md5 "$THERMAL_PATH/thermal-normal.conf")
    if [ -n "$tmd5" ] && [ "$curmd5" != "$tmd5" ]; then
        unlock_files
        ensure_thermal_dir
        if ! cp -f "$src" "$THERMAL_PATH/thermal-normal.conf" 2>/dev/null; then
            set_status_err "写入旁路配置失败（权限/只读）"
            return 1
        fi
        write_map_files > /dev/null
        restart_daemon
        lock_files
    elif [ -n "$tmd5" ] && ! map_ok; then
        unlock_files
        write_map_files > /dev/null
        lock_files
    fi
    set_charge_current "$(bypass_current)"
    if [ "$(cat "$CONFDIR/current_mode" 2>/dev/null)" != "bypass" ]; then
        tc_atomic_write "$CONFDIR/current_mode" "bypass"
        update_status bypass
        log "切换 → 旁路供电 ($(bypass_current) uA)"
    fi
    return 0
}

expected_md5() {
    local src
    src=$(src_for_mode "$1")
    [ -n "$src" ] || return 1
    tc_md5 "$src"
}

map_ok() {
    local f
    [ -s "$CONFDIR/.maps" ] || return 0
    while read -r f; do
        [ -n "$f" ] || continue
        [ -f "$THERMAL_PATH/$f" ] || return 1
        [ "$(tc_md5 "$THERMAL_PATH/$f")" = "$TC_MD5_MAP" ] || return 1
    done < "$CONFDIR/.maps"
    return 0
}

heal_if_needed() {
    local mode exp cur n src force
    mode=$(cat "$CONFDIR/current_mode" 2>/dev/null)
    case "$mode" in unlimited|level_1|level_2|level_3|level_4|level_5) ;; *) return 0 ;; esac
    [ -f "$CONFDIR/.lock_fail" ] && return 0
    exp=$(expected_md5 "$mode")
    [ -n "$exp" ] || return 0
    cur=$(tc_md5 "$THERMAL_PATH/thermal-normal.conf")
    if [ "$cur" = "$exp" ] && map_ok; then
        printf '0' > "$CONFDIR/.heal"
        return 0
    fi
    n=$(cat "$CONFDIR/.heal" 2>/dev/null)
    n=$(tc_int "$n" 0)
    n=$((n + 1))
    printf '%s' "$n" > "$CONFDIR/.heal"
    if [ "$n" -gt 8 ]; then
        printf '1' > "$CONFDIR/.lock_fail"
        set_status_err "配置反复被回写，已停止自愈（可尝试关闭配置锁定）"
        log "自愈失败 8 次，放弃锁与自愈"
        return 0
    fi
    log "检测到配置被回写（第 $n 次），自愈中"
    src=$(src_for_mode "$mode")
    force="$FORCE"
    unlock_files
    if cp -f "$src" "$THERMAL_PATH/thermal-normal.conf" 2>/dev/null; then
        write_map_files > /dev/null
        FORCE=1
        restart_daemon
        FORCE="$force"
        log "自愈写回完成，已重启温控守护进程"
    else
        log "自愈写回失败：$src"
    fi
    lock_files
    return 0
}

screen_on() {
    local s out
    s=$(dumpsys deviceidle get screen 2>/dev/null)
    case "$s" in
        true) return 0 ;;
        false) return 1 ;;
    esac
    out=$(dumpsys power 2>/dev/null | grep -m1 'mWakefulness=')
    case "$out" in
        *mWakefulness=Awake*) return 0 ;;
        *mWakefulness=*) return 1 ;;
    esac
    return 0
}

foreground_pkg() {
    local fg=""
    fg=$(dumpsys window 2>/dev/null | grep -m1 'mCurrentFocus' | sed -e 's/.*mCurrentFocus=//' -e 's/}.*//' -e 's/.*[ {]//')
    if [ -z "$fg" ]; then
        fg=$(dumpsys activity activities 2>/dev/null | grep -m1 'mResumedActivity' | sed -e 's/.*mResumedActivity=//' -e 's/}.*//' -e 's/.*[ {]//')
    fi
    case "$fg" in
        */*) printf '%s' "${fg%%/*}" ;;
        *) case "$fg" in ''|*[!A-Za-z0-9._]*) printf '' ;; *) printf '%s' "$fg" ;; esac ;;
    esac
}

is_gaming() {
    local pkgs fg p
    pkgs=$(conf game_apps "")
    [ -n "$pkgs" ] || return 1
    fg=$(cat "$CONFDIR/.fg_pkg" 2>/dev/null)
    [ -n "$fg" ] || return 1
    for p in $(printf '%s' "$pkgs" | tr '|' ' '); do
        [ "$fg" = "$p" ] && return 0
    done
    return 1
}

apply_fps() {
    local fps="$1" strict="${2:-}" cur op om pk mn
    fps=$(tc_int "$fps" 0)
    if [ "$fps" -ne 0 ]; then
        [ "$fps" -lt 30 ] && fps=30
        [ "$fps" -gt 165 ] && fps=165
    fi
    cur=$(cat "$CONFDIR/.fps_applied" 2>/dev/null)
    [ "$cur" = "$fps" ] && [ "$strict" != "strict" ] && return 0
    if ! command -v settings >/dev/null 2>&1; then
        if [ "$strict" = "strict" ] && { [ -f "$CONFDIR/rt_fps_peak_orig" ] || [ -f "$CONFDIR/rt_fps_min_orig" ]; }; then return 1; fi
        return 0
    fi
    if [ "$fps" = "0" ]; then
        if [ -f "$CONFDIR/rt_fps_peak_orig" ]; then
            pk=$(cat "$CONFDIR/rt_fps_peak_orig" 2>/dev/null)
            case "$pk" in
                ''|null) settings delete system peak_refresh_rate 2>/dev/null || return 1 ;;
                *[!0-9.]*) [ "$strict" = "strict" ] && return 1 ;;
                *) settings put system peak_refresh_rate "$pk" 2>/dev/null || return 1 ;;
            esac
        fi
        if [ -f "$CONFDIR/rt_fps_min_orig" ]; then
            mn=$(cat "$CONFDIR/rt_fps_min_orig" 2>/dev/null)
            case "$mn" in
                ''|null) settings delete system min_refresh_rate 2>/dev/null || return 1 ;;
                *[!0-9.]*) [ "$strict" = "strict" ] && return 1 ;;
                *) settings put system min_refresh_rate "$mn" 2>/dev/null || return 1 ;;
            esac
        fi
        if [ "$strict" = "strict" ]; then
            if [ -f "$CONFDIR/rt_fps_peak_orig" ]; then
                op=$(settings get system peak_refresh_rate 2>/dev/null) || return 1
                [ "$op" = "${pk:-null}" ] || return 1
            fi
            if [ -f "$CONFDIR/rt_fps_min_orig" ]; then
                om=$(settings get system min_refresh_rate 2>/dev/null) || return 1
                [ "$om" = "${mn:-null}" ] || return 1
            fi
        else
            rm -f "$CONFDIR/rt_fps_peak_orig" "$CONFDIR/rt_fps_min_orig" 2>/dev/null || return 1
        fi
        log "刷新率已恢复原设置"
    else
        if [ ! -f "$CONFDIR/rt_fps_peak_orig" ]; then
            op=$(settings get system peak_refresh_rate 2>/dev/null)
            case "$op" in ''|null|*[!0-9.]*) op="null" ;; esac
            tc_atomic_write "$CONFDIR/rt_fps_peak_orig" "$op"
        fi
        if [ ! -f "$CONFDIR/rt_fps_min_orig" ]; then
            om=$(settings get system min_refresh_rate 2>/dev/null)
            case "$om" in ''|null|*[!0-9.]*) om="null" ;; esac
            tc_atomic_write "$CONFDIR/rt_fps_min_orig" "$om"
        fi
        settings put system min_refresh_rate "$fps" 2>/dev/null || { log "写入 min_refresh_rate 失败"; return 1; }
        settings put system peak_refresh_rate "$fps" 2>/dev/null || { log "写入 peak_refresh_rate 失败"; return 1; }
        log "刷新率已锁定 ${fps}Hz"
    fi
    tc_atomic_write "$CONFDIR/.fps_applied" "$fps"
    return 0
}

write_status_json() {
    local mode guard bp now
    mode=$(cat "$CONFDIR/current_mode" 2>/dev/null)
    [ -n "$mode" ] || mode="default"
    guard=$(cat "$CONFDIR/.guard" 2>/dev/null)
    [ "$guard" = "1" ] || guard="0"
    bp=$(cat "$CONFDIR/bypass_active" 2>/dev/null)
    [ -n "$bp" ] || bp="0"
    now=$(tc_int "$(tc_now)" 0)
    printf '{"temp":%s,"current":%s,"capacity":%s,"status":"%s","mode":"%s","voltage":%s,"bypass":"%s","guard":"%s","build":"%s","ts":%s}\n' \
        "${BAT_TEMP:-0}" "${BAT_CUR:-0}" "${BAT_CAP:-0}" "${BAT_STATUS:-Unknown}" \
        "$mode" "${BAT_VOLT:-0}" \
        "$bp" \
        "$guard" "$BUILD_VER" "$now" > "$CONFDIR/status.json.tmp" 2>/dev/null \
        && mv -f "$CONFDIR/status.json.tmp" "$CONFDIR/status.json" 2>/dev/null
}

guard_apply() {
    local mode="$1" t="${BAT_TEMP:-0}"
    [ "$ENABLE_GUARD" = "1" ] || { printf '0' > "$CONFDIR/.guard"; printf '%s' "$mode"; return 0; }
    if [ "$TEMP_GUARD" -gt 0 ] && [ "$t" -ge "$TEMP_GUARD" ]; then
        case "$mode" in
            unlimited|level_1|level_2|default)
                [ "$(cat "$CONFDIR/.guard" 2>/dev/null)" = "1" ] || log "温度守护触发：$((t / 10)).$((t % 10))℃ → 三档"
                printf '1' > "$CONFDIR/.guard"
                printf 'level_3'
                return 0
                ;;
        esac
    fi
    printf '0' > "$CONFDIR/.guard"
    printf '%s' "$mode"
}

bypass_decide() {
    local tc="$1" cap="${BAT_CAP:-0}" manual trig allow t_on t_off lvl
    manual=$(cat "$CONFDIR/bypass_manual" 2>/dev/null)
    trig=$(cat "$CONFDIR/bypass_trigger" 2>/dev/null)
    allow=$(cat "$CONFDIR/bypass_allow" 2>/dev/null)
    t_on=$(conf bypass_temp_on 0)
    t_off=$(conf bypass_temp_off 0)
    lvl=$(conf bypass_level 0)
    t_on=$(tc_int "$t_on" 0)
    t_off=$(tc_int "$t_off" 0)
    lvl=$(tc_int "$lvl" 0)
    [ "$t_on" -gt 60 ] && t_on=60
    [ "$t_off" -gt 60 ] && t_off=60
    [ "$lvl" -gt 100 ] && lvl=100
    if [ "$t_on" -gt 0 ] && { [ "$t_off" -le 0 ] || [ "$t_off" -ge "$t_on" ]; }; then
        t_off=$((t_on - 3))
        [ "$t_off" -lt 0 ] && t_off=0
    fi

    if [ "$manual" = "1" ]; then printf '1:manual'; return 0; fi
    if [ -n "$trig" ]; then
        case "$trig" in
            temp)  [ "$tc" -le "$t_off" ] && { printf '0'; return 0; } ;;
            level) [ "$cap" -lt "$lvl" ] && { printf '0'; return 0; } ;;
            game)  [ "$allow" = "1" ] || { printf '0'; return 0; } ;;
        esac
    fi
    if [ "$t_on" -gt 0 ] && [ "$tc" -ge "$t_on" ]; then printf '1:temp'; return 0; fi
    if [ "$lvl" -gt 0 ] && [ "$cap" -ge "$lvl" ]; then printf '1:level'; return 0; fi
    if [ "$allow" = "1" ]; then printf '1:game'; return 0; fi
    printf '0'
}

clear_bypass_state() {
    rm -f "$CONFDIR/bypass_active" "$CONFDIR/bypass_manual" "$CONFDIR/bypass_trigger" "$CONFDIR/bypass_allow" 2>/dev/null
}

hyperos_keepalive() {
    local now last ok rp k
    [ "$(conf hyperos4 false)" = "true" ] || return 0
    now=$(tc_now)
    last=$(cat "$CONFDIR/.hyp_ka" 2>/dev/null)
    last=$(tc_int "$last" 0)
    [ $((now - last)) -lt 30 ] && return 0
    tc_atomic_write "$CONFDIR/.hyp_ka" "$now"
    ok=1
    [ "$(getprop debug.game.video.support 2>/dev/null)" = "true" ] || ok=0
    [ "$(getprop debug.game.video.speed 2>/dev/null)" = "true" ] || ok=0
    [ "$ok" = "1" ] && return 0
    rp=""
    for c in /data/adb/ksu/bin/resetprop /data/adb/magisk/resetprop /data/adb/ap/bin/resetprop; do
        [ -x "$c" ] && { rp="$c"; break; }
    done
    [ -z "$rp" ] && command -v resetprop >/dev/null 2>&1 && rp="resetprop"
    for k in debug.game.video.support debug.game.video.speed; do
        [ -n "$rp" ] && "$rp" -n "$k" true >/dev/null 2>&1
        setprop "$k" true >/dev/null 2>&1
    done
    log "三倍速属性被系统重置，已自动重新应用"
    return 0
}

handle_disabled() {
    local target="$1"
    local cur
    cur=$(cat "$CONFDIR/current_mode" 2>/dev/null)
    [ "$cur" = "$target" ] && return 0
    apply_default || return 1
    apply_fps 0 || return 1
    clear_bypass_state || return 1
    sh "$MODDIR/scripts/charge_power.sh" off >/dev/null 2>&1 || return 1
    tc_atomic_write "$CONFDIR/current_mode" "$target" || return 1
    update_status "$target" || return 1
    log "模块状态=$target，已还原原厂配置"
    write_status_json
}

tick() {
    local now on uni skip_scene last_fg fg_now want_bypass trig d target ts te tl hour sl gaming src vn _num tick_failed=0

    now=$(tc_now)
    if [ "$IS_DAEMON" = "1" ] && tc_uint "$now" && [ $((now - HEARTBEAT_LAST)) -ge 15 ]; then
        tc_atomic_write "$HEARTBEAT" "$now"
        HEARTBEAT_LAST=$now
    fi

    ensure_thermal_dir

    if [ -f "$MODDIR/stop" ] || [ -f "$PARENT_MODDIR/disable" ] || [ -f "$PARENT_MODDIR/remove" ]; then
        handle_disabled disabled
        return $?
    fi
    if [ "$(conf enabled true)" = "false" ]; then
        handle_disabled off
        return $?
    fi

    hyperos_keepalive

    BAT_TEMP=$(cat /sys/class/power_supply/battery/temp 2>/dev/null)
    _num=${BAT_TEMP#-}
    case "$_num" in ''|*[!0-9]*) BAT_TEMP=0 ;; esac
    BAT_CUR=$(cat /sys/class/power_supply/battery/current_now 2>/dev/null)
    _num=${BAT_CUR#-}
    case "$_num" in ''|*[!0-9]*) BAT_CUR=0 ;; esac
    BAT_CAP=$(cat /sys/class/power_supply/battery/capacity 2>/dev/null)
    BAT_CAP=$(tc_int "$BAT_CAP" 0)
    BAT_STATUS=$(cat /sys/class/power_supply/battery/status 2>/dev/null)
    [ -n "$BAT_STATUS" ] || BAT_STATUS="Unknown"
    vn=$(cat "$CONFDIR/rt_voltage_node" 2>/dev/null)
    BAT_VOLT=0
    [ -n "$vn" ] && [ -f "$vn" ] && BAT_VOLT=$(cat "$vn" 2>/dev/null)
    case "$BAT_VOLT" in ''|*[!0-9]*) BAT_VOLT=0 ;; esac

    IS_CHARGING=0
    case "$BAT_STATUS" in Charging|Full) IS_CHARGING=1 ;; esac

    on=0
    screen_on && on=1

    uni=$(uniform_mode_cached)
    skip_scene=0
    [ -n "$uni" ] && [ "$(conf game_bypass false)" != "true" ] && skip_scene=1
    if [ "$skip_scene" = "1" ]; then
        if [ ! -f "$CONFDIR/.uni_logged" ]; then
            log "各场景档位一致（$(tc_mode_label "$uni")），已启用快速通道：跳过前台采样与游戏判定"
            : > "$CONFDIR/.uni_logged" 2>/dev/null
        fi
    else
        rm -f "$CONFDIR/.uni_logged" 2>/dev/null
        last_fg=$(cat "$CONFDIR/.fg_time" 2>/dev/null)
        last_fg=$(tc_int "$last_fg" 0)
        if [ "$on" = "1" ]; then
            if [ $((now - last_fg)) -ge "$FG_INTERVAL" ]; then
                fg_now=$(foreground_pkg)
                tc_atomic_write "$CONFDIR/.fg_pkg" "$fg_now"
                tc_atomic_write "$CONFDIR/.fg_time" "$now"
            fi
        else
            : > "$CONFDIR/.fg_pkg"
        fi
    fi

    if [ "$MTK_MODE" != "1" ] && [ "$IS_CHARGING" = "1" ] && [ "$on" = "1" ] \
       && [ "$(conf game_mode true)" = "true" ] && [ "$(conf game_bypass false)" = "true" ] && is_gaming; then
        printf '1' > "$CONFDIR/bypass_allow"
    else
        rm -f "$CONFDIR/bypass_allow" 2>/dev/null
    fi

    want_bypass=0
    trig=""
    if [ "$MTK_MODE" != "1" ] && [ "$IS_CHARGING" = "1" ]; then
        d=$(bypass_decide "$((BAT_TEMP / 10))")
        case "$d" in
            1:*) want_bypass=1; trig="${d#1:}" ;;
            1)   want_bypass=1 ;;
        esac
    fi

    if [ "$want_bypass" = "1" ]; then
        [ -n "$trig" ] && tc_atomic_write "$CONFDIR/bypass_trigger" "$trig"
        printf '1' > "$CONFDIR/bypass_active"
        apply_bypass || tick_failed=1
        if [ "$skip_scene" = "0" ] && [ "$(conf game_mode true)" = "true" ] && [ "$on" = "1" ] && is_gaming; then
            apply_fps "$(conf game_fps 0)" || tick_failed=1
        else
            apply_fps 0 || tick_failed=1
        fi
        [ "$tick_failed" = "0" ] || return 1
        update_status bypass || return 1
        write_status_json
        return $?
    fi

    if [ "$(cat "$CONFDIR/bypass_active" 2>/dev/null)" = "1" ]; then
        rm -f "$CONFDIR/bypass_active" "$CONFDIR/bypass_trigger" 2>/dev/null
        sl=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
        case "$sl" in
            ''|*[!0-9]*) log "旁路关闭：无原值可回写" ;;
            *) set_charge_current "$sl"; log "旁路关闭：充电电流恢复 $sl" ;;
        esac
    fi

    sh "$MODDIR/scripts/charge_power.sh" tick >/dev/null 2>&1 || tick_failed=1

    target="default"
    if [ "$IS_CHARGING" = "1" ] && [ "$MTK_MODE" != "1" ]; then
        if [ "$(conf charge_mode true)" = "true" ]; then
            target=$(conf charge_level unlimited)
            ts=$(conf time_start 0)
            te=$(conf time_end 0)
            tl=$(conf time_level level_1)
            ts=$(tc_int "$ts" 0)
            te=$(tc_int "$te" 0)
            [ "$ts" -gt 23 ] && ts=23
            [ "$te" -gt 23 ] && te=23
            hour=$(date +%H 2>/dev/null | sed 's/^0//')
            [ -z "$hour" ] && hour=0
            if [ "$ts" -ne "$te" ] && { [ "$ts" -ne 0 ] || [ "$te" -ne 0 ]; }; then
                if [ "$ts" -gt "$te" ]; then
                    if [ "$hour" -ge "$ts" ] || [ "$hour" -lt "$te" ]; then target="$tl"; fi
                else
                    if [ "$hour" -ge "$ts" ] && [ "$hour" -lt "$te" ]; then target="$tl"; fi
                fi
            fi
            if [ "$on" = "0" ]; then
                sl=$(conf sleep_level "")
                [ -n "$sl" ] && target="$sl"
            fi
        else
            target="default"
        fi
    else
        target=$(conf default_mode default)
    fi

    gaming=0
    if [ "$skip_scene" = "0" ] && [ "$(conf game_mode true)" = "true" ] && [ "$on" = "1" ] && is_gaming; then
        gaming=1
        target=$(conf game_level unlimited)
    fi

    if ! tc_valid_mode "$target"; then
        log "非法档位值 '$target'，沿用上一次有效档位"
        target=$(cat "$CONFDIR/current_mode" 2>/dev/null)
        tc_valid_mode "$target" || target="default"
    fi

    target=$(guard_apply "$target")

    if [ "$gaming" = "1" ]; then
        apply_fps "$(conf game_fps 0)" || tick_failed=1
    else
        apply_fps 0 || tick_failed=1
    fi

    case "$target" in
        default) apply_default || tick_failed=1 ;;
        unlimited) apply_conf_mode unlimited "$MODDIR/assets/thermal/t_blank" || tick_failed=1 ;;
        level_1|level_2|level_3|level_4|level_5)
            src=$(src_for_mode "$target")
            if [ -s "$src" ] && [ "$(wc -c < "$src" 2>/dev/null || printf '0')" -ge 512 ]; then
                apply_conf_mode "$target" "$src" || tick_failed=1
            else
                set_status_err "档位文件缺失或损坏：$(basename "$src")"
                tick_failed=1
                apply_default
            fi
            ;;
        *) apply_default || tick_failed=1 ;;
    esac

    [ "$tick_failed" = "0" ] || return 1
    heal_if_needed || return 1
    update_status "$(cat "$CONFDIR/current_mode" 2>/dev/null)" || return 1
    write_status_json
    return $?
}

check_core_files() {
    local ok=1
    [ "$(tc_md5 "$MODDIR/assets/thermal/t_blank")" = "$TC_MD5_BLANK" ] || ok=0
    [ "$(tc_md5 "$MODDIR/assets/thermal/t_bypass_0")" = "$TC_MD5_BYPASS_0" ] || ok=0
    [ "$(tc_md5 "$MODDIR/assets/thermal/t_bypass_1")" = "$TC_MD5_BYPASS_1" ] || ok=0
    [ "$(tc_md5 "$MODDIR/assets/thermal/t_map")" = "$TC_MD5_MAP" ] || ok=0
    [ "$ok" = "1" ] && printf '1' || printf '0'
}

ensure_core_files() {
    if [ "$(check_core_files)" != "1" ]; then
        set_status_err "核心温控文件损坏，请重装模块"
        return 1
    fi
    return 0
}

selfcheck() {
    local fail=0 boot maps t
    init_profile
    printf '================ 自检 ================\n'
    if ensure_core_files; then printf '[OK] 核心文件完整\n'; else printf '[X] 核心文件损坏\n'; fail=$((fail + 1)); fi
    boot=$(getprop sys.boot_completed 2>/dev/null)
    printf '· 开机完成标记: %s\n' "${boot:-0}"
    probe >/dev/null 2>&1
    if [ -n "$THERMAL_DAEMON" ]; then printf '[OK] 温控守护进程: %s\n' "$THERMAL_DAEMON"; else printf '[X] 未找到温控守护进程\n'; fail=$((fail + 1)); fi
    if daemon_running; then printf '[OK] 守护进程运行中\n'; else printf '[!] 守护进程未运行（开机初期正常）\n'; fi
    printf '· 温控配置目录: %s\n' "$THERMAL_PATH"
    if [ -d "$THERMAL_PATH" ] && [ -w "$THERMAL_PATH" ]; then printf '[OK] 配置目录可写\n'; else printf '[X] 配置目录不可写\n'; fail=$((fail + 1)); fi
    if backup_ready; then
        printf '[OK] 原厂备份: %s (%s 个文件)\n' "$(backup_source)" "$(ls -A "$(backup_source)" 2>/dev/null | wc -l)"
    else
        printf '[!] 尚无原厂备份（守卫会持续尝试）\n'
    fi
    refresh_thermal_list
    maps=$(grep -i 'thermal-' "$MODDIR/state/thermal_list" 2>/dev/null | grep -i '\-map' | grep -iv '\-region\-map' | wc -l)
    printf '· thermal-map 文件: %s 个\n' "${maps:-0}"
    [ "${maps:-0}" -gt 0 ] || { printf '[X] 未找到 thermal-*-map，机型可能不受支持\n'; fail=$((fail + 1)); }
    if [ "$MTK_MODE" = "1" ]; then
        printf '· 充电电流调节: 已禁用（天玑修复模式）\n'
    elif [ -n "$CHARGE_NODE" ]; then
        printf '[OK] 充电电流节点: %s\n' "$CHARGE_NODE"
        printf '· 充电电流原值: %s\n' "$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null || printf '未记录')"
    else
        printf '[!] 未找到可写充电电流节点（旁路功能受限）\n'
    fi
    printf '· 平台/机型: %s / %s\n' "${PLATFORM:-?}" "${MODEL:-?}"
    printf '· 当前档位: %s\n' "$(tc_mode_label "$(cat "$CONFDIR/current_mode" 2>/dev/null)")"
    t=$(cat /sys/class/power_supply/battery/temp 2>/dev/null)
    case "$t" in ''|*[!0-9]*) ;; *) printf '· 电池温度: %s.%s℃\n' "$((t / 10))" "$((t % 10))" ;; esac
    [ -f "$CONFDIR/status.json" ] && printf '· 状态: %s\n' "$(cat "$CONFDIR/status.json")"
    printf '· 机型档案: %s\n' "$(basename "$PROFILE_FILE")"
    [ -f "$CONFDIR/.lock_fail" ] && printf '[!] 自愈已停止（.lock_fail 存在）\n'
    [ -f "$CONFDIR/.lock_unsupported" ] && printf '[!] 配置锁定不可用\n'
    printf '======================================\n'
    [ "$fail" -eq 0 ] && printf '自检通过\n' || printf '自检发现 %s 项问题\n' "$fail"
    return "$fail"
}

init_profile
mkdir -p "$CONFDIR" 2>/dev/null

if ! ensure_core_files; then
    exit 1
fi

cleanup() {
    lock_release
    if [ "$(cat "$PIDFILE" 2>/dev/null)" = "$$" ]; then
        rm -f "$PIDFILE" 2>/dev/null
    fi
}

trap 'cleanup' EXIT
trap 'cleanup; exit 0' INT TERM HUP

case "$CMD" in
    probe)
        lock_acquire || { log "运行锁被占用，探测跳过"; exit 1; }
        if probe; then
            save_charge_orig
            factory_backup
            refresh_thermal_list
            lock_release
            exit 0
        fi
        set_status_err "未找到温控守护进程，模块无法工作"
        exit 1
        ;;
    apply|tick)
        lock_acquire || { set_status_err "等待运行锁超时，请稍后重试"; exit 1; }
        bootstrap || { set_status_err "运行时信息缺失，无法应用"; exit 1; }
        [ "$CMD" = "apply" ] && FORCE=1
        save_charge_orig
        factory_backup
        tick
        _tick_rc=$?
        lock_release
        exit "$_tick_rc"
        ;;
    status)
        cat "$CONFDIR/status.json" 2>/dev/null
        exit 0
        ;;
    selfcheck)
        lock_acquire || { log "运行锁被占用，自检跳过"; exit 1; }
        bootstrap >/dev/null 2>&1
        selfcheck
        _sc=$?
        lock_release
        exit $_sc
        ;;
    restore)
        lock_acquire || { set_status_err "等待运行锁超时，请稍后重试"; exit 1; }
        bootstrap || { lock_release; exit 1; }
        clear_bypass_state || { log "恢复失败：清除旁路状态失败"; lock_release; exit 1; }
        if [ -f "$MODDIR/scripts/charge_power.sh" ]; then
            sh "$MODDIR/scripts/charge_power.sh" off >/dev/null 2>&1 || { log "恢复失败：工具箱功率控制关闭失败"; lock_release; exit 1; }
        fi
        restore_factory strict || { log "恢复失败：温控配置恢复不完整"; lock_release; exit 1; }
        _orig=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
        case "$_orig" in
            ''|*[!0-9]*) [ -f "$CONFDIR/rt_charge_orig" ] && { log "恢复失败：原始充电电流快照无效"; lock_release; exit 1; } ;;
            *) set_charge_current "$_orig" strict || { log "恢复失败：原始充电电流写入或回读失败"; lock_release; exit 1; } ;;
        esac
        restart_daemon || { log "恢复失败：温控 daemon 重启失败"; lock_release; exit 1; }
        daemon_running || { log "恢复失败：温控 daemon 未运行"; lock_release; exit 1; }
        apply_fps 0 strict || { log "恢复失败：刷新率设置恢复失败"; lock_release; exit 1; }
        tc_atomic_write "$CONFDIR/current_mode" "default" || { log "恢复失败：状态写入失败"; lock_release; exit 1; }
        rm -f "$CONFDIR/.heal" "$CONFDIR/.lock_fail" "$CONFDIR/.default_sig" "$CONFDIR/.guard" "$CONFDIR/.uni_cache" "$CONFDIR/.uni_sig" "$CONFDIR/.uni_logged" 2>/dev/null || { lock_release; exit 1; }
        update_status default || { lock_release; exit 1; }
        write_status_json || { lock_release; exit 1; }
        log "手动还原原厂配置完成"
        lock_release
        exit 0
        ;;
esac

bootstrap || true
save_charge_orig
factory_backup
refresh_thermal_list
rm -f "$CONFDIR/.heal" 2>/dev/null
LAST_RESTART=$(cat "$CONFDIR/.last_restart" 2>/dev/null)
LAST_RESTART=$(tc_int "$LAST_RESTART" 0)
BOOT_ID=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
BOOT_LAST=$(cat "$CONFDIR/.boot_id" 2>/dev/null)
NEED_BOOT_REFRESH=0
if [ -n "$BOOT_ID" ] && [ "$BOOT_ID" != "$BOOT_LAST" ]; then
    NEED_BOOT_REFRESH=1
fi
BOOT_RETRY=0
IS_DAEMON=1
tc_atomic_write "$PIDFILE" "$$"
log "thermal_core 启动 daemon=${THERMAL_DAEMON:-未探测} path=${THERMAL_PATH:-未探测}"
while true; do
    if lock_acquire; then
        if bootstrap; then
            BOOT_RETRY=0
            if [ "$NEED_BOOT_REFRESH" = "1" ]; then
                save_charge_orig refresh
                sh "$MODDIR/scripts/charge_power.sh" refresh >/dev/null 2>&1
                factory_backup
                refresh_thermal_list
                tc_atomic_write "$CONFDIR/.boot_id" "$BOOT_ID"
                NEED_BOOT_REFRESH=0
                log "首次开机初始化完成"
            fi
            tick
        else
            tc_atomic_write "$HEARTBEAT" "$(tc_now)"
            BOOT_RETRY=$((BOOT_RETRY + 1))
            if [ "$BOOT_RETRY" -eq 1 ] || [ $((BOOT_RETRY % 10)) -eq 0 ]; then
                log "运行时信息缺失，等待温控守护进程（第 ${BOOT_RETRY} 次）"
            fi
            [ "$BOOT_RETRY" -eq 1 ] && set_desc "等待中｜未找到温控守护进程"
        fi
        lock_release
    else
        log "运行锁等待超时，跳过本轮"
    fi
    sleep "$POLL_INTERVAL"
done
