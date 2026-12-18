#!/system/bin/sh
# engine/api/lib/json.sh — 极简 JSON 输出工具。
# 只生成 JSON，不解析嵌套结构：壳的协议里所有 data 都是平铺对象，够用且零依赖。
# 由 xjapi.sh source，不单独执行。

j_esc() {
  printf '%s' "${1:-}" | tr -d '\r' | awk 'BEGIN { ORS = "" } {
    gsub(/\\/, "\\\\") ; gsub(/"/, "\\\"") ; gsub(/\t/, "\\t")
    if (NR > 1) printf "\\n"
    printf "%s", $0
  }'
}

j_str() { printf '"%s"' "$(j_esc "${1:-}")"; }

# 数字：非法一律输出 null，避免把空串塞进 JSON 造成壳侧解析失败。
j_num() {
  case "${1:-}" in
    '' | *[!0-9.-]*) printf 'null' ;;
    *) printf '%s' "$1" ;;
  esac
}

j_bool() { if [ "${1:-0}" = 1 ]; then printf 'true'; else printf 'false'; fi; }

# 平铺对象累加器：j_reset / j_add key value(json片段) / j_obj
j_reset() { _j_body=""; }
j_add() { _j_body="$_j_body${_j_body:+,}$(j_str "$1"):$2"; }
j_obj() { printf '{%s}' "$_j_body"; }