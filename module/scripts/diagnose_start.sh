#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */scripts/*) MODDIR="${SELF%/scripts/*}" ;;
    */*) MODDIR="${SELF%/*}" ;;
    *) MODDIR="." ;;
esac
TMPDIR=/data/local/tmp
PREFIX=rezhale_toolbox_diag
OUT="$TMPDIR/$PREFIX.out"
CODE="$TMPDIR/$PREFIX.code"
PID="$TMPDIR/$PREFIX.pid"
LOCK="$TMPDIR/$PREFIX.lock"
SCRIPT=$MODDIR/scripts/diagnose.sh

if [ ! -f "$SCRIPT" ]; then
    printf 'diagnose.sh 缺失: %s\n' "$SCRIPT" > "$OUT"
    printf '127' > "$CODE"
    exit 1
fi

if [ -d "$LOCK" ]; then
    old=$(cat "$LOCK/pid" 2>/dev/null)
    case "$old" in
        ''|*[!0-9]*) old=0 ;;
    esac
    if [ "$old" -gt 1 ] && kill -0 "$old" 2>/dev/null; then
        exit 0
    fi
    rm -rf "$LOCK" 2>/dev/null
fi

mkdir "$LOCK" 2>/dev/null || exit 0
printf '%s' "$$" > "$LOCK/pid" 2>/dev/null
rm -f "$OUT" "$CODE" "$PID" 2>/dev/null

if command -v setsid >/dev/null 2>&1; then
    ( setsid sh "$SCRIPT" > "$OUT" 2>&1; printf '%s' "$?" > "$CODE"; rm -rf "$LOCK" ) </dev/null >/dev/null 2>&1 &
elif command -v nohup >/dev/null 2>&1; then
    ( nohup sh "$SCRIPT" > "$OUT" 2>&1; printf '%s' "$?" > "$CODE"; rm -rf "$LOCK" ) </dev/null >/dev/null 2>&1 &
else
    ( sh "$SCRIPT" > "$OUT" 2>&1; printf '%s' "$?" > "$CODE"; rm -rf "$LOCK" ) </dev/null >/dev/null 2>&1 &
fi

printf '%s' "$!" > "$PID" 2>/dev/null
exit 0
