#!/system/bin/sh
# engine/lib/env.sh — 引擎公共环境：路径、日志、配置读写、JSON 片段。
# 本文件只被 source，不单独执行；root 授权只在 xjctl / xjdaemon 入口发生一次。

MODDIR="/data/adb/modules/rezhale_toolbox"
[ -d "$MODDIR" ] || MODDIR="$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)"

# 用户可变数据根放在模块目录外：Magisk 升级会整体删除模块目录，数据在内会丢（bug-045）。
DATA_DIR="/data/adb/rezhale_toolbox"
CONFDIR="$DATA_DIR/config"
CACHE="$DATA_DIR/cache"
STATE="$DATA_DIR/state"
LOGDIR="$DATA_DIR/log"
BT_CONF="$DATA_DIR/battery/settings.conf"
BT_STATE="$DATA_DIR/battery/state"

# 只读开关：XJ_READONLY=1 时本文件与各 lib 不做任何落盘（selfcheck 只读自检用）。
# 未设该变量时行为与原来完全一致。
[ "$XJ_READONLY" = "1" ] || mkdir -p "$CONFDIR" "$CACHE" "$STATE" "$LOGDIR" "$BT_STATE" 2>/dev/null

log() { echo "$(date '+%F %T') [engine] $*" >> "$LOGDIR/engine.log" 2>/dev/null; }

mod_version() {
  grep -m1 '^version=' "$MODDIR/module.prop" 2>/dev/null | cut -d= -f2 | tr -d '\r'
}

config_process_starttime() (
  local pid=$1 stat_line rest
  [ -r "/proc/$pid/stat" ] || return 1
  IFS= read -r stat_line < "/proc/$pid/stat" || return 1
  case "$stat_line" in *") "*) rest=${stat_line##*) } ;; *) return 1 ;; esac
  local IFS=' '
  set -- $rest
  [ "$#" -ge 20 ] || return 1
  printf '%s' "${20}"
)

config_lock_owner_alive() {
  local owner=$1 owner_pid owner_rest owner_boot owner_start current_boot current_start
  owner_pid=${owner%%:*}
  case "$owner_pid" in ''|*[!0-9]*) return 1 ;; esac
  owner_rest=${owner#*:}
  owner_boot=${owner_rest%%:*}
  owner_rest=${owner_rest#*:}
  owner_start=${owner_rest%%:*}
  if [ "$owner_boot" != unknown ] && [ -r /proc/sys/kernel/random/boot_id ]; then
    current_boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
    [ "$current_boot" = "$owner_boot" ] || return 1
  fi
  if [ "$owner_start" != unknown ]; then
    current_start=$(config_process_starttime "$owner_pid")
    if [ -n "$current_start" ]; then
      [ "$current_start" = "$owner_start" ]
      return $?
    fi
  fi
  kill -0 "$owner_pid" 2>/dev/null
}

config_lock_acquire() {
  local attempt=0 lock="$STATE/config.write.lock" owner owner_pid owner_rest owner_boot owner_start lock_time now stale start boot
  mkdir -p "$STATE" 2>/dev/null || return 1
  start=$(config_process_starttime "$$") || start=unknown
  boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null) || boot=unknown
  [ -n "$boot" ] || boot=unknown
  while [ "$attempt" -lt 600 ]; do
    if mkdir "$lock" 2>/dev/null; then
      XJ_CONFIG_LOCK_TOKEN="$$:$boot:$start:$attempt:$(date +%s)"
      if printf '%s\n' "$XJ_CONFIG_LOCK_TOKEN" > "$lock/owner" \
        && [ "$(cat "$lock/owner" 2>/dev/null)" = "$XJ_CONFIG_LOCK_TOKEN" ]; then
        return 0
      fi
      rm -f "$lock/owner" 2>/dev/null
      rmdir "$lock" 2>/dev/null
      return 1
    fi
    stale=0
    if [ -d "$lock" ]; then
      owner=$(cat "$lock/owner" 2>/dev/null)
      owner_pid=${owner%%:*}
      case "$owner_pid" in
        ''|*[!0-9]*)
          lock_time=$(stat -c '%Y' "$lock" 2>/dev/null)
          now=$(date +%s)
          case "$lock_time:$now" in
            *[!0-9:]*) ;;
            *) [ "$((now - lock_time))" -ge 30 ] && stale=1 ;;
          esac ;;
        *)
          owner_rest=${owner#*:}
          owner_boot=${owner_rest%%:*}
          owner_rest=${owner_rest#*:}
          owner_start=${owner_rest%%:*}
          if [ "$owner_boot" != unknown ] && [ "$boot" != unknown ] && [ "$owner_boot" != "$boot" ]; then
            stale=1
          elif [ "$owner_start" != unknown ]; then
            current_start=$(config_process_starttime "$owner_pid")
            if [ -n "$current_start" ]; then
              [ "$current_start" = "$owner_start" ] || stale=1
            else
              kill -0 "$owner_pid" 2>/dev/null || stale=1
            fi
          else
            kill -0 "$owner_pid" 2>/dev/null || stale=1
          fi ;;
      esac
      if [ "$stale" = 1 ] && mkdir "$lock/reap" 2>/dev/null; then
        if [ "$(cat "$lock/owner" 2>/dev/null)" = "$owner" \
          ] && ! config_lock_owner_alive "$owner"; then
          _xj_stale="$lock.stale.$$.$attempt"
          if [ ! -e "$_xj_stale" ] && mv "$lock" "$_xj_stale" 2>/dev/null; then
            rmdir "$_xj_stale/reap" 2>/dev/null
            rm -f "$_xj_stale/owner" 2>/dev/null
            rmdir "$_xj_stale" 2>/dev/null
          fi
        else
          rmdir "$lock/reap" 2>/dev/null
        fi
      fi
    fi
    sleep 0.1
    attempt=$((attempt + 1))
  done
  return 1
}

config_lock_release() {
  local lock="$STATE/config.write.lock" token=$1 attempt=0 release
  [ "$(cat "$lock/owner" 2>/dev/null)" = "$token" ] || return 1
  while [ "$attempt" -lt 100 ]; do
    release="$lock.release.$$.$attempt"
    if [ ! -e "$release" ]; then break; fi
    attempt=$((attempt + 1))
  done
  [ "$attempt" -lt 100 ] || return 1
  mv "$lock" "$release" 2>/dev/null || return 1
  [ "$(cat "$release/owner" 2>/dev/null)" = "$token" ] || return 1
  rm -f "$release/owner" 2>/dev/null && rmdir "$release" 2>/dev/null
}

config_temp_create() {
  local prefix=$1 attempt=0 candidate
  while [ "$attempt" -lt 100 ]; do
    candidate="$prefix.tmp.$$.$attempt"
    if mkdir "$candidate" 2>/dev/null; then
      XJ_CONFIG_TMP_DIR=$candidate
      return 0
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

config_temp_cleanup() {
  rm -f "$1/new" 2>/dev/null && rmdir "$1" 2>/dev/null
}

config_publish() {
  local source=$1 target=$2 mode
  [ -f "$source" ] && [ ! -d "$target" ] || return 1
  if [ -e "$target" ] || [ -L "$target" ]; then
    mode=$(stat -c '%a' "$target" 2>/dev/null) || return 1
    [ -n "$mode" ] && chmod "$mode" "$source" 2>/dev/null || return 1
  fi
  mv -f "$source" "$target" 2>/dev/null
}

config_validate_json_update() {
  XJ_JSON_KEY=$3 XJ_JSON_VALUE=$4 awk '
    BEGIN {
      key=ENVIRON["XJ_JSON_KEY"]; want=ENVIRON["XJ_JSON_VALUE"]
      output=ARGV[ARGC-1]; ARGV[ARGC-1]=""
      found=0; bad=0
    }
    {
      expected=$0
      if (match($0, /^[[:space:]]*"[^"]+"[[:space:]]*:[[:space:]]*/)) {
        head=substr($0, RSTART, RLENGTH)
        name=head; sub(/^[[:space:]]*"/, "", name); sub(/".*/, "", name)
        if (name == key) {
          prefix=substr($0, 1, RSTART + RLENGTH - 1)
          rest=substr($0, RSTART + RLENGTH)
          comma=(rest ~ /,[[:space:]]*$/) ? "," : ""
          expected=prefix want comma
          found++
        }
      }
      if ((getline actual < output) != 1 || actual != expected) bad=1
    }
    END {
      if ((getline actual < output) > 0 || found == 0 || bad) exit 1
    }
  ' "$1" "$2" 2>/dev/null
}

config_validate_cfg_new() {
  XJ_CFG_KEY=$2 XJ_CFG_VALUE=$3 awk '
    BEGIN { prefix=ENVIRON["XJ_CFG_KEY"] "="; want=ENVIRON["XJ_CFG_VALUE"]; found=0; bad=0 }
    index($0, prefix) == 1 { found++; if ($0 != prefix want) bad=1; next }
    { bad=1 }
    END { if (found != 1 || bad) exit 1 }
  ' "$1" 2>/dev/null
}

config_validate_cfg_update() {
  XJ_CFG_KEY=$3 XJ_CFG_VALUE=$4 awk '
    BEGIN {
      prefix=ENVIRON["XJ_CFG_KEY"] "="; want=ENVIRON["XJ_CFG_VALUE"]
      output=ARGV[ARGC-1]; ARGV[ARGC-1]=""
      found=0; bad=0
    }
    {
      expected=$0
      if (index($0, prefix) == 1) { expected=prefix want; found++ }
      if ((getline actual < output) != 1 || actual != expected) bad=1
    }
    END {
      extra=(getline actual < output)
      if (found == 0) {
        if (extra != 1 || actual != prefix want || (getline actual < output) > 0) bad=1
      } else if (extra > 0) bad=1
      if (bad) exit 1
    }
  ' "$1" "$2" 2>/dev/null
}

# ---------- 首次 seed：配置从模块内模板复制（settings.conf 模板含机型 dev_code） ----------
seed_settings() {
  local result=0 token tmp
  [ "$XJ_READONLY" = "1" ] && return 0
  config_lock_acquire || return 1
  token=$XJ_CONFIG_LOCK_TOKEN
  mkdir -p "$CONFDIR" 2>/dev/null || result=1
  if [ "$result" = 0 ] && [ ! -s "$CONFDIR/settings.json" ]; then
    config_temp_create "$CONFDIR/.settings.json" || result=1
    if [ "$result" = 0 ]; then
      tmp=$XJ_CONFIG_TMP_DIR
      if [ -f "$MODDIR/default_settings.json" ]; then
        cp -p "$MODDIR/default_settings.json" "$tmp/new" 2>/dev/null || result=1
      else
        printf '{}\n' > "$tmp/new" || result=1
      fi
      [ -s "$tmp/new" ] || result=1
      if [ "$result" = 0 ]; then config_publish "$tmp/new" "$CONFDIR/settings.json" || result=1; fi
      config_temp_cleanup "$tmp" || result=1
    fi
  fi
  config_lock_release "$token" || result=1
  return "$result"
}

seed_bt_conf() {
  local result=0 token tmp
  [ "$XJ_READONLY" = "1" ] && return 0
  config_lock_acquire || return 1
  token=$XJ_CONFIG_LOCK_TOKEN
  if [ ! -s "$BT_CONF" ] && [ -f "$MODDIR/battery/config/settings.conf" ]; then
    mkdir -p "$(dirname "$BT_CONF")" 2>/dev/null || result=1
    if [ "$result" = 0 ]; then
      config_temp_create "$BT_CONF" || result=1
      if [ "$result" = 0 ]; then
        tmp=$XJ_CONFIG_TMP_DIR
        cp -p "$MODDIR/battery/config/settings.conf" "$tmp/new" 2>/dev/null || result=1
        [ -s "$tmp/new" ] || result=1
        if [ "$result" = 0 ]; then config_publish "$tmp/new" "$BT_CONF" || result=1; fi
        config_temp_cleanup "$tmp" || result=1
      fi
    fi
  fi
  config_lock_release "$token" || result=1
  return "$result"
}
seed_settings
seed_bt_conf

runtime_config_refresh() {
  local sig
  sig=$(stat -c '%y:%s:%i' "$CONFDIR/settings.json" "$BT_CONF" "$STATE/config.changed" 2>/dev/null)
  XJ_CONFIG_CHANGED=0
  [ "$sig" != "${XJ_CONFIG_SIGNATURE:-}" ] || return 0
  XJ_CONFIG_SIGNATURE=$sig
  XJ_JSON_CACHE=$(awk '
    /^[[:space:]]*"[A-Za-z_][A-Za-z0-9_]*"[[:space:]]*:/ {
      line=$0; sub(/^[[:space:]]*"/, "", line)
      key=line; sub(/".*/, "", key)
      sub(/^[^"]*"[[:space:]]*:[[:space:]]*/, "", line)
      if (line ~ /^\{/ || line ~ /^\[/) next
      sub(/[[:space:]]*,?[[:space:]]*$/, "", line)
      if (line ~ /^"/) { sub(/^"/, "", line); sub(/".*$/, "", line) }
      print key "=" line
    }' "$CONFDIR/settings.json" 2>/dev/null)
  XJ_BT_CACHE=$(cat "$BT_CONF" 2>/dev/null)
  XJ_CONFIG_CACHED=1
  XJ_CONFIG_CHANGED=1
}

runtime_config_value() {
  local line key=$1 fallback=$2 value= found=0
  while IFS= read -r line; do
    case "$line" in "$key="*) value=${line#*=}; found=1 ;; esac
  done <<EOF
$3
EOF
  if [ "$found" = 1 ] && [ -n "$value" ]; then printf '%s' "$value"; else printf '%s' "$fallback"; fi
}

config_changed() {
  [ "$XJ_READONLY" = 1 ] || touch "$STATE/config.changed" 2>/dev/null
}

json_get() {
  if [ "${XJ_CONFIG_CACHED:-0}" = 1 ]; then
    runtime_config_value "$1" "${2:-}" "$XJ_JSON_CACHE"
    return
  fi
  _f="$CONFDIR/settings.json"; _k="$1"; _d="${2:-}"
  seed_settings || return 1
  [ -s "$_f" ] || { printf '%s' "$_d"; return 0; }
  _v=$(awk -v k="\"$_k\"" '
    {
      if (match($0, k "[ \t]*:[ \t]*")) {
        v = substr($0, RSTART + RLENGTH)
        sub(/[ \t]*,?[ \t]*$/, "", v)
        if (v ~ /^"/) { sub(/^"/, "", v); sub(/".*$/, "", v) }
        else { sub(/[ \t].*/, "", v) }
        print v; exit
      }
    }' "$_f" 2>/dev/null)
  [ -n "$_v" ] && printf '%s' "$_v" || printf '%s' "$_d"
}

json_set() {
  local _f="$CONFDIR/settings.json" _k="$1" _v="$2" _t="${3:-str}" _jv _esc token tmp result=0
  seed_settings || return 1
  case "$_t" in
    num) _jv="$_v" ;;
    bool) case "$_v" in true|1|on|yes) _jv=true ;; *) _jv=false ;; esac ;;
    *) _esc=$(printf '%s' "$_v" | sed 's/\\/\\\\/g; s/"/\\"/g') || return 1; _jv="\"$_esc\"" ;;
  esac
  config_lock_acquire || return 1
  token=$XJ_CONFIG_LOCK_TOKEN
  if [ -d "$_f" ] || ! config_temp_create "$_f"; then
    config_lock_release "$token" >/dev/null 2>&1
    return 1
  fi
  tmp=$XJ_CONFIG_TMP_DIR
  if ! XJ_JSON_KEY="$_k" XJ_JSON_VALUE="$_jv" awk '
    {
      line = $0
      if (match(line, /^[[:space:]]*"[^"]+"[[:space:]]*:[[:space:]]*/)) {
        key = substr(line, RSTART, RLENGTH)
        sub(/^[[:space:]]*"/, "", key)
        sub(/"[[:space:]]*:[[:space:]]*$/, "", key)
        if (key == ENVIRON["XJ_JSON_KEY"]) {
          prefix = substr(line, 1, RSTART + RLENGTH - 1)
          rest = substr(line, RSTART + RLENGTH)
          comma = (rest ~ /,[[:space:]]*$/) ? "," : ""
          line = prefix ENVIRON["XJ_JSON_VALUE"] comma
        }
      }
      print line
    }
  ' "$_f" > "$tmp/new" 2>/dev/null; then
    result=1
  elif ! config_validate_json_update "$_f" "$tmp/new" "$_k" "$_jv"; then
    result=1
  elif ! config_publish "$tmp/new" "$_f"; then
    result=1
  elif ! config_changed; then
    result=1
  fi
  config_temp_cleanup "$tmp" || result=1
  config_lock_release "$token" || result=1
  return "$result"
}

# ---------- settings.conf（电池/解容配置，KEY=value） ----------
cfg_get() {
  if [ "${XJ_CONFIG_CACHED:-0}" = 1 ]; then
    runtime_config_value "$1" "${2:-}" "$XJ_BT_CACHE"
    return
  fi
  _k="$1"; _d="${2:-}"
  [ -s "$BT_CONF" ] || { printf '%s' "$_d"; return 0; }
  _v=$(grep -aE "^${_k}=" "$BT_CONF" 2>/dev/null | tail -n1 | cut -d= -f2-)
  [ -n "$_v" ] && printf '%s' "$_v" || printf '%s' "$_d"
}

cfg_set() {
  local _k="$1" _v="$2" token tmp result=0
  mkdir -p "$(dirname "$BT_CONF")" 2>/dev/null || return 1
  config_lock_acquire || return 1
  token=$XJ_CONFIG_LOCK_TOKEN
  if [ -d "$BT_CONF" ] || ! config_temp_create "$BT_CONF"; then
    config_lock_release "$token" >/dev/null 2>&1
    return 1
  fi
  tmp=$XJ_CONFIG_TMP_DIR
  if [ -f "$BT_CONF" ]; then
    if ! XJ_CFG_KEY="$_k" XJ_CFG_VALUE="$_v" awk '
      BEGIN { prefix=ENVIRON["XJ_CFG_KEY"] "="; value=ENVIRON["XJ_CFG_VALUE"]; found=0 }
      index($0, prefix) == 1 { print prefix value; found=1; next }
      { print }
      END { if (!found) print prefix value }
    ' "$BT_CONF" > "$tmp/new" 2>/dev/null; then
      result=1
    fi
  elif ! printf '%s=%s\n' "$_k" "$_v" > "$tmp/new"; then
    result=1
  fi
  if [ "$result" = 0 ] && [ -f "$BT_CONF" ]; then
    if ! config_validate_cfg_update "$BT_CONF" "$tmp/new" "$_k" "$_v"; then result=1; fi
  elif [ "$result" = 0 ] && ! config_validate_cfg_new "$tmp/new" "$_k" "$_v"; then
    result=1
  fi
  if [ "$result" = 0 ] && ! config_publish "$tmp/new" "$BT_CONF"; then result=1; fi
  if [ "$result" = 0 ] && ! config_changed; then result=1; fi
  config_temp_cleanup "$tmp" || result=1
  config_lock_release "$token" || result=1
  return "$result"
}

# ---------- 功率档（inf/fast/mid/slow，或 5~119 的自定义瓦数） ----------
norm_power() {
  case "$1" in
    inf|fast|mid|slow) printf '%s' "$1" ;;
    ''|*[!0-9]*) printf inf ;;
    *)
      _n=$1
      if [ "$_n" -ge 120 ]; then printf inf; else
        [ "$_n" -lt 5 ] && _n=5
        printf '%s' "$_n"
      fi ;;
  esac
}
power_tier() { norm_power "$(cfg_get power_limit inf)"; }
power_rank() {
  case "$1" in
    inf) echo 999 ;; fast) echo 40 ;; mid) echo 25 ;; slow) echo 10 ;;
    ''|*[!0-9]*) echo 999 ;; *) echo "$1" ;;
  esac
}

# ---------- JSON 片段（status 输出统一组装） ----------
js_line() { printf '%s\t%s\t%s\n' "$1" "$2" "$3"; }

js_emit() {
  # 无参数时 awk 从 stdin 读：只读 status 不落 frag 文件，片段走管道直接组装
  awk -F'\t' '
    {
      if (NR > 1) printf ","
      v = $2
      if ($3 != "num") { gsub(/\\/, "\\\\", v); gsub(/"/, "\\\"", v); v = "\"" v "\"" }
      printf "\"%s\":%s", $1, v
    }
    END { printf "\n" }
  ' ${1:+"$1"} | sed 's/^/{/; s/$/}/'
}
