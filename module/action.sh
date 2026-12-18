#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */*) MODDIR="${SELF%/*}" ;;
    *) MODDIR="." ;;
esac
[ -f "$MODDIR/lib/common.sh" ] || exit 1
. "$MODDIR/lib/common.sh"

LOG="$MODDIR/log/core.log"
mkdir -p "$MODDIR/log" 2>/dev/null

log() {
    tc_log "$LOG" "[action] $*"
}

PKG=com.rezhale.toolbox
ACTIVITY=com.hyperos.xj.MainActivity

log "action.sh 触发 | MODDIR=$MODDIR"

if command -v pm >/dev/null 2>&1; then
    if ! pm path "$PKG" >/dev/null 2>&1; then
        log "未安装 $PKG"
        printf '控制台未安装：%s\n' "$PKG"
        exit 1
    fi
fi

if ! command -v am >/dev/null 2>&1; then
    log "am 不可用"
    printf 'am 命令不可用，无法启动控制台\n'
    exit 1
fi

OUT=$(am start --user 0 -n "$PKG/$ACTIVITY" 2>&1)
case "$OUT" in
    ''|*Error*|*Exception*|*Failure*|*"does not exist"*|*"Unable to find"*)
        log "am start -n 失败: $(printf '%s' "$OUT" | tr '\n' ' ')"
        ;;
    *)
        log "am start -n 成功"
        exit 0
        ;;
esac

OUT=$(am start --user 0 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p "$PKG" 2>&1)
case "$OUT" in
    ''|*Error*|*Exception*|*Failure*|*"does not exist"*|*"Unable to find"*)
        log "am start -p 失败: $(printf '%s' "$OUT" | tr '\n' ' ')"
        ;;
    *)
        log "am start -p 成功"
        exit 0
        ;;
esac

OUT=$(am start-activity --user 0 -n "$PKG/$ACTIVITY" 2>&1)
case "$OUT" in
    ''|*Error*|*Exception*|*Failure*)
        log "am start-activity 失败: $(printf '%s' "$OUT" | tr '\n' ' ')"
        ;;
    *)
        log "am start-activity 成功"
        exit 0
        ;;
esac

if command -v monkey >/dev/null 2>&1; then
    OUT=$(monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 2>&1)
    case "$OUT" in
        *"No activities found"*|*"aborted"*|*Error*|*Exception*|*"not found"*)
            log "monkey 失败: $(printf '%s' "$OUT" | tr '\n' ' ')"
            ;;
        *)
            log "monkey 启动成功"
            exit 0
            ;;
    esac
else
    log "monkey 不可用，跳过"
fi

log "启动失败：$PKG 未安装或入口被禁用"
printf '无法启动 %s，请确认控制台 APK 已安装。日志：%s\n' "$PKG" "$LOG"
exit 1
