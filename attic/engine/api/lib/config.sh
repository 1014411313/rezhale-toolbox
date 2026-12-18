#!/system/bin/sh
# engine/api/lib/config.sh — 壳配置读写（v4 schema，独立于旧 settings.json）。
# 文件：$DATA_DIR/config/app.json
# 约定：写入前逐键校验；任一非法即整体拒绝（fail-closed）；写临时文件后 mv 原子替换。

CFG="$CONFDIR/app.json"

cfg_defaults() {
  printf '%s\n' \
    '{' \
    '  "schema": 4,' \
    '  "power_mode": "inf",' \
    '  "thermal_mode": "default",' \
    '  "theme": "aurora",' \
    '  "accent": "#38BDF8",' \
    '  "glass": "1",' \
    '  "scale": "1.0",' \
    '  "bg": "default",' \
    '  "auto_refresh": "2000"' \
    '}'
}

cfg_init() {
  [ -s "$CFG" ] && return 0
  [ -d "$CONFDIR" ] || mkdir -p "$CONFDIR" 2>/dev/null || return 1
  cfg_defaults > "$CFG.tmp" 2>/dev/null || return 1
  mv -f "$CFG.tmp" "$CFG" 2>/dev/null || return 1
  chmod 600 "$CFG" 2>/dev/null
  return 0
}

cfg_get() {
  [ -s "$CFG" ] || return 1
  awk -v k="$1" '
    {
      line = $0
      if (line ~ ("\"" k "\"[ \t]*:")) {
        sub(/^[^:]*:[ \t]*/, "", line)
        sub(/,[ \t]*$/, "", line)
        gsub(/"/, "", line)
        gsub(/^[ \t]+|[ \t]+$/, "", line)
        print line
        exit
      }
    }' "$CFG"
}

# 单键校验；返回 0 表示合法。
cfg_valid() {
  case "$1" in
    power_mode)
      case "$2" in
        inf) return 0 ;;
        *) case "$2" in '' | *[!0-9]*) return 1 ;; esac
           [ "$2" -ge 5 ] && [ "$2" -le 120 ] || return 1
           return 0 ;;
      esac ;;
    thermal_mode)
      case "$2" in default | unlimited | level_1 | level_2 | level_3 | level_4 | level_5) return 0 ;; esac
      return 1 ;;
    theme)
      case "$2" in '' | *[!a-z0-9-]*) return 1 ;; esac
      [ "${#2}" -le 24 ] || return 1
      return 0 ;;
    accent)
      case "$2" in '#'????????) ;; *) return 1 ;; esac
      case "${2#\#}" in *[!0-9A-Fa-f]*) return 1 ;; esac
      return 0 ;;
    glass)
      case "$2" in 0 | 1 | 2) return 0 ;; esac
      return 1 ;;
    scale)
      awk -v v="$2" 'BEGIN { if (v !~ /^[0-9]+(\.[0-9]+)?$/) exit 1; if (v < 0.85 || v > 1.15) exit 1; exit 0 }'
      return $? ;;
    auto_refresh)
      case "$2" in '' | *[!0-9]*) return 1 ;; esac
      [ "$2" -ge 1000 ] && [ "$2" -le 10000 ] || return 1
      return 0 ;;
    bg)
      case "$2" in
        default) return 0 ;;
        color:#*) case "${2#color:}" in '#'????????) return 0 ;; esac; return 1 ;;
        image:/*) case "$2" in *..*) return 1 ;; esac
                  case "${2#image:}" in /?*) return 0 ;; esac
                  return 1 ;;
      esac
      return 1 ;;
    *) return 1 ;;
  esac
}

# 原子改写单键：保持其余键原值。
cfg_set() {
  _ck=$1; _cv=$2
  cfg_valid "$_ck" "$_cv" || return 1
  cfg_init || return 1
  _cv_esc=$(printf '%s' "$_cv" | sed 's/[&/]/\\&/g')
  awk -v k="$_ck" -v v="$_cv_esc" '
    {
      if ($0 ~ ("\"" k "\"[ \t]*:")) {
        match($0, /^[ \t]*/)
        indent = substr($0, 1, RLENGTH)
        sub(/,[ \t]*$/, "", $0)
        printf "%s\"%s\": \"%s\"", indent, k, v
        if (tails) printf ","
        printf "\n"
        next
      }
      print
    }' "$CFG" > "$CFG.tmp" 2>/dev/null || return 1
  # 结构自检：括号成对，避免半截文件覆盖配置。
  _open=$(tr -cd '{' < "$CFG.tmp" | wc -c)
  _close=$(tr -cd '}' < "$CFG.tmp" | wc -c)
  [ "$_open" = "$_close" ] && [ "$_open" -ge 1 ] || { rm -f "$CFG.tmp"; return 1; }
  mv -f "$CFG.tmp" "$CFG" 2>/dev/null || return 1
  chmod 600 "$CFG" 2>/dev/null
  return 0
}

# 输出整份配置（缺键补默认），供壳一次拉全。
cfg_dump() {
  cfg_init
  j_reset
  for _k in power_mode thermal_mode theme accent glass scale bg auto_refresh; do
    _v=$(cfg_get "$_k")
    [ -n "$_v" ] || continue
    j_add "$_k" "$(j_str "$_v")"
  done
  j_obj
}