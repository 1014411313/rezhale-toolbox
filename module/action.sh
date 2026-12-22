#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */*) MODDIR="${SELF%/*}" ;;
    *) MODDIR="." ;;
esac
ACTIVE_DIR=/data/adb/modules/rezhaletoolbox
UPDATE_DIR=/data/adb/modules_update/rezhaletoolbox
LOCK_DIR=/data/local/tmp/rezhaletoolbox_uninstall.lock
RESULT_FILE=/data/local/tmp/rezhaletoolbox_uninstall.result
LOG_FILE=/data/local/tmp/rezhaletoolbox_uninstall.out

CONFIRMED_BY_UI=0
case "${1:-}" in
    --confirmed) CONFIRMED_BY_UI=1 ;;
esac

case "$MODDIR" in
    "$ACTIVE_DIR"|"$UPDATE_DIR") ;;
    *) printf '拒绝卸载非热炸了工具箱模块路径：%s\n' "$MODDIR" >&2; exit 1 ;;
esac

read_volkey() {
    local secs="${1:-15}" start now end ev
    command -v getevent >/dev/null 2>&1 || { printf 'noevent'; return 0; }
    start=$(date +%s)
    end=$((start + secs))
    while :; do
        ev=$(getevent -qlc 1 2>/dev/null) || ev=""
        case "$ev" in
            *KEY_VOLUMEUP*DOWN*) printf 'up'; return 0 ;;
            *KEY_VOLUMEDOWN*DOWN*) printf 'down'; return 0 ;;
        esac
        now=$(date +%s)
        [ "$now" -lt "$end" ] || break
        sleep 1
    done
    printf 'none'
}

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    LOCK_PID=$(cat "$LOCK_DIR/pid" 2>/dev/null)
    case "$LOCK_PID" in
        ''|*[!0-9]*)
            printf '已有卸载流程正在初始化或卸载锁状态无效\n' >&2
            exit 1
            ;;
        *)
            if kill -0 "$LOCK_PID" 2>/dev/null; then
                printf '已有卸载流程正在执行（pid=%s）\n' "$LOCK_PID" >&2
                exit 1
            fi
            ;;
    esac
    rm -rf "$LOCK_DIR" 2>/dev/null
    mkdir "$LOCK_DIR" 2>/dev/null || {
        printf '无法建立卸载并发锁\n' >&2
        exit 1
    }
fi
printf '%s\n' "$$" > "$LOCK_DIR/pid" 2>/dev/null || {
    rm -rf "$LOCK_DIR" 2>/dev/null
    printf '无法写入卸载并发锁\n' >&2
    exit 1
}
trap 'rm -rf "$LOCK_DIR" 2>/dev/null' EXIT
rm -f "$RESULT_FILE" 2>/dev/null

finish() {
    local status="$1" code="$2"
    printf '%s\n' "$status" > "$RESULT_FILE" 2>/dev/null
    exit "$code"
}

if [ "$CONFIRMED_BY_UI" != "1" ]; then
    printf '%s\n' '===== 热炸了工具箱卸载确认 ====='
    printf '%s\n' '  音量上键 (+) → 确认卸载并清理模块'
    printf '%s\n' '  音量下键 (-) → 取消，保留模块原状'
    printf '%s\n' '  15 秒内没有音量键操作将默认取消'
    VK=$(read_volkey 15)
    case "$VK" in
        up) printf '%s\n' '- 已确认：开始卸载' ;;
        down) printf '%s\n' '- 已取消，未改动模块'; exit 0 ;;
        noevent) printf '%s\n' '- 未检测到音量键事件接口，已取消，未改动模块'; exit 0 ;;
        *) printf '%s\n' '- 超时未收到音量键，已取消，未改动模块'; exit 0 ;;
    esac
fi

if [ -f "$ACTIVE_DIR/uninstall.sh" ]; then
    UNINSTALL_SCRIPT="$ACTIVE_DIR/uninstall.sh"
else
    UNINSTALL_SCRIPT="$MODDIR/uninstall.sh"
fi
[ -f "$UNINSTALL_SCRIPT" ] || {
    printf '缺少卸载脚本\n' >&2
    finish failure 1
}

if [ -f "${UNINSTALL_SCRIPT%/*}/lib/common.sh" ]; then
    REZHALE_UNINSTALL_CONFIRMED="$CONFIRMED_BY_UI" sh "$UNINSTALL_SCRIPT"
    RC=$?
else
    printf '检测到清理脚本已完成，正在重试 Root 管理器移除标记\n'
    RC=0
fi
if [ "$RC" -eq 3 ]; then
    printf '%s\n' '已取消卸载：模块和温控配置保持原状'
    finish failure 3
fi
if [ "$RC" -ne 0 ]; then
    printf '卸载清理失败，未标记 Root 管理器移除模块（退出码 %s）\n' "$RC" >&2
    finish failure "$RC"
fi

REMOVE_DIR=""
if [ -d "$ACTIVE_DIR" ]; then
    REMOVE_DIR="$ACTIVE_DIR"
elif [ -d "$UPDATE_DIR" ]; then
    REMOVE_DIR="$UPDATE_DIR"
fi
[ -n "$REMOVE_DIR" ] || {
    printf '卸载清理完成，但找不到可标记的模块目录\n' >&2
    finish failure 1
}
: > "$REMOVE_DIR/remove" 2>/dev/null || {
    printf '卸载清理已完成，但无法标记 Root 管理器移除模块\n' >&2
    finish failure 1
}
printf '===== 卸载完成，Root 管理器移除标记已写入 =====\n'
finish success 0
