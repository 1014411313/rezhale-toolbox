#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */*) MODDIR="${SELF%/*}" ;;
    *) MODDIR="." ;;
esac
[ -f "$MODDIR/lib/common.sh" ] || exit 0
. "$MODDIR/lib/common.sh"
[ -f "$MODDIR/lib/battery.sh" ] && . "$MODDIR/lib/battery.sh"
command -v bt_post_fs_data >/dev/null 2>&1 && bt_post_fs_data
exit 0
