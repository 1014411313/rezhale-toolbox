#!/system/bin/sh
# engine/lib/battery.sh — 新模块的电池解容核心。
# 只读取 battery/baa 与 battery/config 的数据，不调用旧模块脚本。

# BAT_DIR 只用于定位模块内只读资源（baa/dtbo/配置模板）；用户状态在 BT_STATE（DATA，模块目录外）。
BAT_DIR="$MODDIR/battery"
BAT_STATE="$BT_STATE"
BAA_LABEL="u:object_r:batteryantiaging_cfg_file:s0"
COMMON_SRC="$BAT_DIR/baa/payload_BAA_config_common.json"
COMMON_TGT="/odm/etc/charger/BAA_config_common.json"
PSS_COMPONENT=com.miui.securitycenter/com.miui.powercenter.provider.PowerSaveService

[ "$XJ_READONLY" = "1" ] || mkdir -p "$BAT_STATE" 2>/dev/null

blog() { echo "$(date '+%F %T') [battery] $*" >> "$LOGDIR/battery.log" 2>/dev/null; }

# 支持的机型代号白名单；用白名单而非「取第一个非空属性」，
# 避免把 mivendor 这类非机型名当成 dev_code（本机 ro.product.vendor.device=mivendor）。
SUPPORTED_DEVS="annibale bixi byron dada haotian miro myron nezha onyx pandora popsicle pudding songyuan warsaw xuanyuan"

dev_code() {
  local _configured _found _unknown _v _p
  _configured=$(cfg_get dev_code "")
  _found=""
  _unknown=0
  for _p in ro.product.device ro.product.vendor.device ro.product.odm.device ro.product.name; do
    _v=$(getprop "$_p" 2>/dev/null)
    [ -n "$_v" ] || continue
    case " $SUPPORTED_DEVS " in
      *" $_v "*)
        if [ -n "$_found" ] && [ "$_found" != "$_v" ]; then
          printf '%s' unknown
          return 0
        fi
        _found=$_v ;;
      *)
        case "$_p" in ro.product.odm.device) _unknown=1 ;; esac ;;
    esac
  done
  if [ "$_unknown" = 1 ] || { [ -n "$_configured" ] && [ "$_configured" != "$_found" ]; }; then
    printf '%s' unknown
  else
    printf '%s' "${_found:-unknown}"
  fi
}

baa_src() {
  _d=$(dev_code)
  [ "$_d" != unknown ] || return 1
  _p="$BAT_DIR/baa/payload_BAA_config_$_d.json"
  [ -f "$_p" ] || return 1
  printf '%s' "$_p"
}

# 云端下发（cloud push）会在运行期改写下发 BAA 策略，覆盖模块的解容设置。
# cloud_guard=1（默认）→ 用禁云端下发的载荷 normal_nocloud；=0 → 用 normal。
baa_cloud_variant() {
  [ "$(cfg_get cloud_guard 1)" = "1" ] && printf '%s' normal_nocloud || printf '%s' normal
}

# 原厂 BAA 分加密（BAA_ENC:）与明文两种，挂载格式必须与原厂一致，
# 否则 batteryantiaging 解析不到策略（dada 原厂就是明文 JSON）。
baa_fmt_use() {
  _fmt=$(cfg_get baa_fmt auto)
  case "$_fmt" in
    enc|plain) printf '%s' "$_fmt"; return 0 ;;
  esac
  _t=$(baa_tgt 2>/dev/null) || { printf 'enc'; return 0; }
  [ -f "$_t" ] || { printf 'enc'; return 0; }
  case "$(head -c 8 "$_t" 2>/dev/null)" in
    BAA_ENC:) printf 'enc'; return 0 ;;
  esac
  if head -c 64 "$_t" 2>/dev/null | grep -q '{'; then printf 'plain'; else printf 'enc'; fi
}

# 选定载荷文件：优先机型专用的 <dev>.<变体>.json，其次通用 <变体>.json。
# 机型未识别（unknown）时不回退通用文件，避免把别的机型载荷挂到未知机型上。
# 明文变体缺失时回退加密载荷，不能因为少一个明文文件就整机不挂载。
baa_mode_file() {
  _m="$BAT_DIR/baa/modes"
  _d=$(dev_code)
  [ "$_d" != unknown ] || return 1
  _v=$(baa_cloud_variant)
  if [ "$(baa_fmt_use)" = "plain" ]; then
    if [ "$_d" != "unknown" ] && [ -s "$_m/$_d.${_v}_plain.json" ]; then
      printf '%s' "$_m/$_d.${_v}_plain.json"; return 0
    fi
    if [ -s "$_m/${_v}_plain.json" ]; then
      printf '%s' "$_m/${_v}_plain.json"; return 0
    fi
  fi
  _f="$_m/$_d.$_v.json"
  [ -s "$_f" ] && { printf '%s' "$_f"; return 0; }
  [ "$_d" = "unknown" ] && return 1
  _f="$_m/$_v.json"
  [ -s "$_f" ] && { printf '%s' "$_f"; return 0; }
  return 1
}

# 把选中的变体载荷复制成挂载源（baa_src），返回所选文件名；
# 变体缺失时返回 1，调用方沿用当前载荷（不改变已有行为）。
baa_refresh_src() {
  local _device
  _device=$(dev_code)
  [ "$_device" != unknown ] || { blog "BAA source skipped: device identity unknown"; return 1; }
  _tgt=$(baa_tgt) || { blog "BAA target missing: $_tgt"; return 2; }
  _f=$(baa_mode_file) || { blog "BAA 载荷变体缺失（$(dev_code)/$(baa_cloud_variant)），沿用现有载荷"; return 1; }
  _src=$(baa_src) || { blog "BAA source missing for device $(dev_code)"; return 1; }
  [ "$(dev_code)" = "$_device" ] && [ "$(baa_tgt)" = "$_tgt" ] && [ "$(baa_src)" = "$_src" ] || { blog "BAA source refresh skipped: device identity changed"; return 1; }
  _a=$(sha256sum "$_f" 2>/dev/null | awk '{print $1}')
  _b=$(sha256sum "$_src" 2>/dev/null | awk '{print $1}')
  if [ -z "$_a" ] || [ "$_a" != "$_b" ]; then
    cp -f "$_f" "$_src" 2>/dev/null || { blog "BAA 载荷复制失败: $_f"; return 1; }
    chmod 0644 "$_src" 2>/dev/null
    blog "BAA 载荷: $(basename "$_f") -> $_src（cloud_guard=$(cfg_get cloud_guard 1)）"
  fi
  printf '%s' "$(basename "$_f")"
}

baa_tgt() {
  local _d _found _count _dir
  _d=$(dev_code)
  _found=""
  _count=0
  if [ -n "$_d" ] && [ "$_d" != unknown ]; then
    for _dir in /odm/etc/charger /vendor/etc/charger /my_product/etc/charger \
                /system/etc/charger /system_ext/etc/charger /product/etc/charger; do
      [ -f "$_dir/BAA_config_$_d.json" ] || continue
      _found="$_dir/BAA_config_$_d.json"
      _count=$((_count + 1))
    done
  fi
  [ "$_count" -eq 1 ] || { printf '%s' "/odm/etc/charger/BAA_config_$_d.json"; return 1; }
  printf '%s' "$_found"
}

baa_state() {
  local _device _src _tgt
  _device=$(dev_code)
  [ "$_device" != unknown ] || { echo skipped; return 0; }
  _src=$(baa_src) || { echo skipped; return 0; }
  _tgt=$(baa_tgt) || { echo skipped; return 0; }
  [ "$(dev_code)" = "$_device" ] && [ "$(baa_src)" = "$_src" ] && [ "$(baa_tgt)" = "$_tgt" ] || { echo skipped; return 0; }
  # 目标为空（ROM 无有效 BAA 载荷）判 skipped：不重挂、不误报未生效。
  _ts=$(stat -c %s "$_tgt" 2>/dev/null)
  case "$_ts" in ''|*[!0-9]*) _ts=0 ;; esac
  if [ "$_ts" -le 8 ]; then echo skipped; return 0; fi
  _s=$(sha256sum "$_src" 2>/dev/null | awk '{print $1}')
  _t=$(sha256sum "$_tgt" 2>/dev/null | awk '{print $1}')
  _sl=$(stat -c '%C' "$_src" 2>/dev/null)
  _l=$(stat -c '%C' "$_tgt" 2>/dev/null)
  if [ -n "$_s" ] && [ "$_s" = "$_t" ] && [ -n "$_l" ] && \
     { [ "$_l" = "$_sl" ] || [ "$_l" = "$BAA_LABEL" ]; }; then
    echo active
  else
    echo inactive
  fi
}

# 公共配置独立挂载：失败只记日志，不阻塞机型载荷。
baa_common_mount() {
  [ -f "$COMMON_SRC" ] || return 0
  [ -f "$COMMON_TGT" ] || return 0
  _ss=$(stat -c %s "$COMMON_SRC" 2>/dev/null)
  case "$_ss" in ''|*[!0-9]*) _ss=0 ;; esac
  [ "$_ss" -le 8 ] && return 0
  _ts=$(stat -c %s "$COMMON_TGT" 2>/dev/null)
  case "$_ts" in ''|*[!0-9]*) _ts=0 ;; esac
  [ "$_ts" -le 8 ] && return 0
  grep -qF " $COMMON_TGT " /proc/mounts 2>/dev/null && umount "$COMMON_TGT" 2>/dev/null
  _label=$(stat -c '%C' "$COMMON_TGT" 2>/dev/null)
  [ -n "$_label" ] || _label="$BAA_LABEL"
  chcon "$_label" "$COMMON_SRC" 2>/dev/null
  chmod 0644 "$COMMON_SRC" 2>/dev/null
  if ! mount -o bind "$COMMON_SRC" "$COMMON_TGT" 2>/dev/null; then
    blog "BAA common mount failed"
    return 4
  fi
  _a=$(sha256sum "$COMMON_SRC" 2>/dev/null | awk '{print $1}')
  _b=$(sha256sum "$COMMON_TGT" 2>/dev/null | awk '{print $1}')
  if [ -z "$_a" ] || [ "$_a" != "$_b" ]; then
    umount "$COMMON_TGT" 2>/dev/null
    blog "BAA common verify failed, rolled back"
    return 3
  fi
  blog "BAA common mounted: $COMMON_TGT"
  return 0
}

# 必须在 PID1 mount namespace 执行；xjctl.sh 在 battery 命令入口会 re-exec 到 PID1。
baa_mount() {
  local _record="$BT_STATE/baa_target" _device _saved
  _device=$(dev_code)
  [ "$_device" != unknown ] || { blog "BAA mount skipped: device identity unknown"; return 1; }
  [ ! -e "$_record" ] || [ -f "$_record" ] || { blog "BAA mount skipped: ownership record path invalid"; return 1; }
  if [ -s "$_record" ]; then
    _saved=$(cat "$_record" 2>/dev/null)
    case "$_saved" in "$_device|"*) ;; *) blog "BAA mount skipped: recorded target belongs to another device"; return 1 ;; esac
  fi
  _tgt=$(baa_tgt) || { blog "BAA target missing: $_tgt"; return 2; }
  case "$_saved" in "$_device|"*)
    case "$_saved" in "$_device|$_tgt|"*) ;; *) blog "BAA mount skipped: recorded target changed"; return 1 ;; esac ;;
  esac
  _src=$(baa_src) || { blog "BAA source missing for device $(dev_code)"; return 1; }
  [ -f "$_tgt" ] || { blog "BAA target missing: $_tgt"; return 2; }
  baa_refresh_src >/dev/null 2>&1
  [ "$(dev_code)" = "$_device" ] && [ "$(baa_tgt)" = "$_tgt" ] && [ "$(baa_src)" = "$_src" ] || { blog "BAA mount skipped: device identity changed"; return 1; }
  baa_common_mount >/dev/null 2>&1
  _src=$(baa_src) || { blog "BAA source missing for device $(dev_code)"; return 1; }
  _tgt=$(baa_tgt) || { blog "BAA target missing: $_tgt"; return 2; }
  if [ ! -f "$_src" ]; then
    blog "BAA source missing: $_src"
    return 1
  fi
  if [ ! -f "$_tgt" ]; then
    blog "BAA target missing: $_tgt"
    return 2
  fi
  _ss=$(stat -c %s "$_src" 2>/dev/null)
  case "$_ss" in ''|*[!0-9]*) _ss=0 ;; esac
  if [ "$_ss" -le 8 ]; then
    blog "BAA source empty: $_src"
    return 1
  fi
  mkdir -p "$BT_STATE" 2>/dev/null || return 1
  printf '%s|%s|pending\n' "$_device" "$_tgt" > "$_record.tmp.$$" 2>/dev/null || return 1
  mv -f "$_record.tmp.$$" "$_record" 2>/dev/null || { rm -f "$_record.tmp.$$" 2>/dev/null; return 1; }
  grep -qF " $_tgt " /proc/mounts 2>/dev/null && umount "$_tgt" 2>/dev/null
  _label=$(stat -c '%C' "$_tgt" 2>/dev/null)
  [ -n "$_label" ] || _label="$BAA_LABEL"
  chcon "$_label" "$_src" 2>/dev/null
  chmod 0644 "$_src" 2>/dev/null
  if ! mount -o bind "$_src" "$_tgt" 2>/dev/null; then
    blog "BAA mount failed: $_tgt"
    return 4
  fi
  _a=$(sha256sum "$_src" 2>/dev/null | awk '{print $1}')
  _b=$(sha256sum "$_tgt" 2>/dev/null | awk '{print $1}')
  if [ -z "$_a" ] || [ "$_a" != "$_b" ]; then
    umount "$_tgt" 2>/dev/null
    blog "BAA verify failed, rolled back"
    return 3
  fi
  mkdir -p "$BT_STATE" 2>/dev/null || return 1
  printf '%s|%s|active\n' "$_device" "$_tgt" > "$_record.tmp.$$" 2>/dev/null || return 1
  mv -f "$_record.tmp.$$" "$_record" 2>/dev/null || { rm -f "$_record.tmp.$$" 2>/dev/null; return 1; }
  blog "BAA mounted: $_tgt"
  return 0
}

baa_umount() {
  local rc=0 target record device recorded
  record="$BT_STATE/baa_target"
  device=$(dev_code)
  if [ -s "$record" ]; then
    recorded=$(cat "$record" 2>/dev/null)
    case "$recorded" in *'|'*) local recorded_device=${recorded%%|*}; target=${recorded#*|}; target=${target%%|*} ;; *) blog "BAA target record invalid; unmount skipped"; return 1 ;; esac
    case " $SUPPORTED_DEVS " in *" $recorded_device "*) ;; *) blog "BAA target record device invalid; unmount skipped"; return 1 ;; esac
    case "$target" in /odm/etc/charger/BAA_config_"$recorded_device".json|/vendor/etc/charger/BAA_config_"$recorded_device".json|/my_product/etc/charger/BAA_config_"$recorded_device".json|/system/etc/charger/BAA_config_"$recorded_device".json|/system_ext/etc/charger/BAA_config_"$recorded_device".json|/product/etc/charger/BAA_config_"$recorded_device".json) ;; *) blog "BAA target record path invalid; unmount skipped"; return 1 ;; esac
    case "$recorded" in "$device|$target|"*) ;; *) blog "BAA target identity changed; using owned target only" ;; esac
  else
    [ "$device" != unknown ] || { blog "BAA target identity unknown; unmount skipped"; return 2; }
    target=$(baa_tgt) || rc=2
  fi
  if [ "$rc" = 0 ] && grep -qF " $target " /proc/mounts 2>/dev/null; then
    umount "$target" 2>/dev/null || rc=1
    grep -qF " $target " /proc/mounts 2>/dev/null && rc=1
  fi
  if grep -qF " $COMMON_TGT " /proc/mounts 2>/dev/null; then
    umount "$COMMON_TGT" 2>/dev/null || rc=1
    grep -qF " $COMMON_TGT " /proc/mounts 2>/dev/null && rc=1
  fi
  [ "$rc" -eq 0 ] || { blog "BAA unmount incomplete; retaining ownership record"; return "$rc"; }
  setprop ctl.restart batteryantiaging 2>/dev/null || { blog "BAA service restart failed; retaining ownership record"; return 1; }
  if [ -s "$record" ] && ! grep -qF " $target " /proc/mounts 2>/dev/null; then
    rm -f "$record" 2>/dev/null || return 1
  fi
  blog "BAA umounted: $target"
}

pss_state() {
  _d=$(dumpsys package com.miui.securitycenter 2>/dev/null) || return 1
  case "$_d" in *disabledComponents:*enabledComponents:*) ;; *) return 1 ;; esac
  _seg=$(echo "$_d" | sed -n '/disabledComponents:/,/enabledComponents:/p')
  case "$_seg" in
    *PowerSaveService*) echo disabled ;;
    *) echo enabled ;;
  esac
}

pss_disable() {
  local _state _pending="$BAT_STATE/pss_disable_pending"
  _state=$(pss_state) || { blog "PSS state unavailable; disable skipped"; return 1; }
  if [ -f "$BAT_STATE/pss_disabled_by_module" ]; then return 0; fi
  if [ -f "$_pending" ]; then
    case "$(cat "$_pending" 2>/dev/null)" in
      issued)
        case "$_state" in
          disabled) mv -f "$_pending" "$BAT_STATE/pss_disabled_by_module" 2>/dev/null || return 1; return 0 ;;
          enabled) rm -f "$_pending" 2>/dev/null || return 1 ;;
          *) return 1 ;;
        esac ;;
      *) rm -f "$_pending" 2>/dev/null || return 1 ;;
    esac
  fi
  [ "$_state" = "disabled" ] && return 0
  printf 'issued' > "$_pending" 2>/dev/null || return 1
  pm disable "$PSS_COMPONENT" >/dev/null 2>&1
  _state=$(pss_state) || {
    blog "PSS state unavailable after disable; pending ownership retained"
    return 1
  }
  if [ "$_state" = "disabled" ]; then
    mv -f "$_pending" "$BAT_STATE/pss_disabled_by_module" 2>/dev/null || return 1
    blog "PSS disabled"
    return 0
  fi
  rm -f "$_pending" 2>/dev/null
  blog "PSS disable failed"
  return 1
}

pss_enable() {
  local _state _pending="$BAT_STATE/pss_disable_pending"
  if [ ! -f "$BAT_STATE/pss_disabled_by_module" ]; then
    [ "$(cat "$_pending" 2>/dev/null)" = issued ] || return 0
    _state=$(pss_state) || { blog "PSS state unavailable; pending ownership retained"; return 1; }
    if [ "$_state" = enabled ]; then
      rm -f "$_pending" 2>/dev/null || return 1
      return 0
    fi
    mv -f "$_pending" "$BAT_STATE/pss_disabled_by_module" 2>/dev/null || return 1
  else
    _state=$(pss_state) || { blog "PSS state unavailable; restore skipped"; return 1; }
  fi
  if [ "$_state" != "enabled" ]; then
    pm enable "$PSS_COMPONENT" >/dev/null 2>&1 && [ "$(pss_state)" = "enabled" ] || {
      blog "PSS enable failed"
      return 1
    }
  fi
  rm -f "$BAT_STATE/pss_disabled_by_module" 2>/dev/null || return 1
  blog "PSS enabled"
}

# ---------- PSS 动态模式（参照 v3.12.9 common.sh pss_guard_tick） ----------
# 矛盾：解容要禁 PSS 防低电量锁容，但 PSS 禁用后「电池健康度」不显示。
# 解法：只在低电量禁用。SOC ≤ pss_low_soc 禁用；≥ pss_low_soc + pss_low_hyst 启用；
# 区间内保持不变（滞回，避免在阈值附近反复 pm enable/disable 抖动）。
# pss_low_soc=0 默认关闭，行为与旧版一致（始终禁用）。
# 轻量：用 pss_dynamic 状态文件记录上次动作，不调 dumpsys（pss_state 很贵）。
# 拆出 pss_guard_soc，供守护 tick 用已采样 SOC 调用，避免每拍重复读节点/配置。
pss_guard_soc() {
  local low=$1 hys=$2 soc=$3 pd high retry_at now
  case "$soc" in ''|*[!0-9]*) return 0 ;; esac
  [ "$soc" -le 100 ] || return 0
  [ "$low" -lt 100 ] || low=99
  high=$((low + hys))
  [ "$high" -le 100 ] || high=100
  [ "$high" -gt "$low" ] || high=$((low + 1))
  pd=$(cat "$BAT_STATE/pss_dynamic" 2>/dev/null)
  if [ "$soc" -le "$low" ]; then
    { [ "$pd" = "disabled" ] || [ "$pd" = "external_disabled" ]; } && return 0
    if [ "${XJ_CONFIG_CHANGED:-0}" != 1 ] && [ "${XJ_CONNECTION_CHANGED:-0}" != 1 ]; then
      retry_at=$(cat "$BAT_STATE/pss_retry_at" 2>/dev/null)
      case "$retry_at" in ''|*[!0-9]*) retry_at=0 ;; esac
      now=${XJ_NOW:-$(date +%s)}
      case "$now" in ''|*[!0-9]*) now=$retry_at ;; esac
      if [ "$now" -ge "$retry_at" ] && [ $((now - retry_at)) -lt "$BGU_PSS_RETRY_INTERVAL" ]; then return 0; fi
    fi
    pss_disable || { printf '%s' "${XJ_NOW:-$(date +%s)}" > "$BAT_STATE/pss_retry_at" 2>/dev/null; return 1; }
    rm -f "$BAT_STATE/pss_retry_at" 2>/dev/null
    if [ -f "$BAT_STATE/pss_disabled_by_module" ]; then
      pd=disabled
    else
      pd=external_disabled
    fi
    printf '%s' "$pd" > "$BAT_STATE/pss_dynamic" 2>/dev/null || return 1
    blog "pss_dynamic: SOC=${soc}% <= ${low}% → PSS $pd（防低电量锁容）"
  elif [ "$soc" -ge "$high" ]; then
    rm -f "$BAT_STATE/pss_retry_at" 2>/dev/null
    # 外部原本禁用的 PSS 不归本模块恢复。
    if [ ! -f "$BAT_STATE/pss_disabled_by_module" ]; then
      if [ -f "$BAT_STATE/pss_disable_pending" ]; then pss_enable || return 1; fi
      [ "$pd" = "enabled" ] && return 0
      _state=$(pss_state) || return 1
      if [ "$_state" = "disabled" ]; then
        printf 'external_disabled' > "$BAT_STATE/pss_dynamic" 2>/dev/null || return 1
        return 0
      fi
      printf 'enabled' > "$BAT_STATE/pss_dynamic" 2>/dev/null || return 1
      return 0
    fi
    [ "$pd" = "enabled" ] && return 0
    pss_enable || return 1
    printf 'enabled' > "$BAT_STATE/pss_dynamic" 2>/dev/null || return 1
    blog "pss_dynamic: SOC=${soc}% >= $((low + hys))% → PSS 启用（恢复电池健康度显示）"
  fi
  return 0
}

pss_guard_tick() {
  local low hys soc
  [ "$(cfg_get pss_disable 1)" = "1" ] || return 0
  low=$(cfg_get pss_low_soc 0)
  case "$low" in ''|*[!0-9]*) return 0 ;; esac
  [ "$low" -gt 0 ] 2>/dev/null || return 0
  hys=$(cfg_get pss_low_hyst 5)
  case "$hys" in ''|*[!0-9]*) hys=5 ;; esac
  soc=${BAT_CAP:-}
  case "$soc" in ''|*[!0-9]*) soc=$(cat "$(bgu_batt_dir)/capacity" 2>/dev/null) ;; esac
  pss_guard_soc "$low" "$hys" "$soc"
}

battery_boot() {
  local rc=0
  if [ "$(cfg_get unlock 1)" = "1" ]; then
    baa_mount >/dev/null 2>&1 || return $?
    [ "$(baa_state)" = "active" ] || { blog "BAA mount not active; FG unlock skipped"; return 1; }
    fg_hard_unlock >/dev/null 2>&1
  fi
  if [ "$(cfg_get unlock 1)" = "1" ] && [ "$(cfg_get pss_disable 1)" = "1" ]; then
    # pss_low_soc>0（动态模式）时开机不立即禁用：交给 pss_guard_tick 按当前电量决定。
    _pls=$(cfg_get pss_low_soc 0)
    case "$_pls" in ''|*[!0-9]*) _pls=0 ;; esac
    [ "$_pls" -gt 0 ] 2>/dev/null || pss_disable || rc=$?
  fi
  return "$rc"
}

battery_unlock_on() {
  [ "$(dev_code)" != unknown ] || { blog "BAA target identity unknown; unlock skipped"; return 1; }
  _target=$(baa_tgt) || { blog "BAA target missing: $_target"; return 2; }
  [ -f "$_target" ] || { blog "BAA target missing: $_target"; return 2; }
  baa_src >/dev/null || { blog "BAA source missing for device $(dev_code)"; return 1; }
  baa_mode_file >/dev/null || { blog "BAA payload variant missing for device $(dev_code)"; return 1; }
  cfg_set unlock 1 || return 1
  baa_mount || return $?
  [ "$(baa_state)" = "active" ] || { blog "BAA mount not active; FG unlock skipped"; return 1; }
  fg_hard_unlock >/dev/null 2>&1
  if [ "$(cfg_get pss_disable 1)" = "1" ]; then
    # 同 battery_boot：动态模式开启时交给 pss_guard_tick 按电量决定。
    _pls=$(cfg_get pss_low_soc 0)
    case "$_pls" in ''|*[!0-9]*) _pls=0 ;; esac
    [ "$_pls" -gt 0 ] 2>/dev/null || pss_disable || return $?
  fi
  setprop ctl.restart batteryantiaging 2>/dev/null
  blog "unlock ON"
}

battery_unlock_off() {
  local rc=0 step_rc
  cfg_set unlock 0 || return 1
  bgu_cfg_load
  bgu_fv_tick 1 "$(bgu_now)" || rc=$?
  baa_umount || { step_rc=$?; [ "$rc" -ne 0 ] || rc=$step_rc; }
  fg_hard_restore || { step_rc=$?; [ "$rc" -ne 0 ] || rc=$step_rc; }
  pss_enable || { step_rc=$?; [ "$rc" -ne 0 ] || rc=$step_rc; }
  [ "$rc" -eq 0 ] || return "$rc"
  blog "unlock OFF"
}

# ---------- 云控屏蔽：云端下发目录隔离 ----------
# 云端（云控）会把 BAA 配置写进下面两个目录，batteryantiaging 读到后覆盖模块策略。
# 命中即 mv 到隔离区（带「隔离文件名|原路径」映射），关闭开关时按映射归还。
CLOUD_DIRS="/data/vendor/batteryantiaging/cloud_config /mnt/vendor/persist/charger/batteryantiaging/cloud_config"
# 云端还会直接改这些运行期策略文件（不在 cloud_config 目录内），一并隔离；系统会重建默认值，
# 等效于把云控下发数据清掉重新初始化。
CLOUD_FILE_GLOBS="/data/vendor/batteryantiaging/BAA_strategy*.csv /data/vendor/batteryantiaging/BAA_config*.json /mnt/vendor/persist/charger/batteryantiaging/BAA_strategy*.csv /mnt/vendor/persist/charger/batteryantiaging/BAA_config*.json"
CLOUD_QDIR="$BAT_STATE/cloud_quarantine"
CLOUD_STATE="$BAT_STATE/cloud_guard.state"
CLOUD_KEEP_DAYS=7
CLOUD_PURGE_TS="$BAT_STATE/cloud_purge.ts"
CLOUD_PURGE_INTERVAL=1800
# Joyose 云控数据（游戏/性能规则）与电池云控分开：定期清空应用数据，让系统重建默认。
JOYOSE_PKG="com.xiaomi.joyose"
JOYOSE_DATA_DIR="${JOYOSE_DATA_DIR:-/data/user/0/$JOYOSE_PKG}"
JOYOSE_CLEAR_TS="$BAT_STATE/joyose_clear.ts"
JOYOSE_CLEAR_INTERVAL=1800

cloud_count() {
  _n=0
  for _d in $CLOUD_DIRS; do
    [ -d "$_d" ] || continue
    for _f in "$_d"/*; do [ -f "$_f" ] && _n=$((_n + 1)); done
  done
  for _g in $CLOUD_FILE_GLOBS; do
    for _f in $_g; do [ -f "$_f" ] && _n=$((_n + 1)); done
  done
  echo "$_n"
}

cloud_blocked_total() {
  _v=$(grep '^blocked_total=' "$CLOUD_STATE" 2>/dev/null | tail -n1 | cut -d= -f2)
  case "$_v" in ''|*[!0-9]*) echo 0 ;; *) echo "$_v" ;; esac
}

cloud_state_write() {
  mkdir -p "$BAT_STATE" 2>/dev/null
  {
    echo "last_check=$(date '+%F %T')"
    echo "last_result=$1"
    echo "blocked_total=$2"
  } > "$CLOUD_STATE.tmp.$$" 2>/dev/null && mv -f "$CLOUD_STATE.tmp.$$" "$CLOUD_STATE" 2>/dev/null
  rm -f "$CLOUD_STATE.tmp.$$" 2>/dev/null
}

cloud_quarantine_one() {
  local _f="$1" _ts _b _dst _k
  _ts=$(date '+%Y%m%d_%H%M%S')
  _b=$(basename "$_f")
  # 隔离文件名内嵌自增序号，同一秒内多个文件不重名（旧版仅秒级时间戳会互相覆盖）。
  _dst="$CLOUD_QDIR/${_ts}__${_b}"
  _k=1
  while [ -e "$_dst" ]; do _dst="$CLOUD_QDIR/${_ts}__${_k}__${_b}"; _k=$((_k + 1)); done
  if mv "$_f" "$_dst" 2>/dev/null; then
    :
  elif cp -af "$_f" "$_dst" 2>/dev/null && rm -f "$_f" 2>/dev/null; then
    :
  else
    blog "云控隔离失败: $_f"
    return 1
  fi
  if ! printf '%s|%s\n' "$(basename "$_dst")" "$_f" >> "$CLOUD_QDIR/_sources.log" 2>/dev/null; then
    blog "云控隔离映射写入失败，归还时按文件名回退: $_f"
  fi
  blog "云控隔离: $_f -> $_dst"
  return 0
}

cloud_quarantine() {
  local _n=0 _d _f _g
  mkdir -p "$CLOUD_QDIR" 2>/dev/null || { blog "云控隔离失败: 隔离区不可创建"; echo 0; return 0; }
  for _d in $CLOUD_DIRS; do
    [ -d "$_d" ] || continue
    for _f in "$_d"/*; do
      if [ ! -f "$_f" ]; then
        [ -e "$_f" ] && blog "云控隔离跳过非普通文件: $_f"
        continue
      fi
      cloud_quarantine_one "$_f" && _n=$((_n + 1))
    done
  done
  for _g in $CLOUD_FILE_GLOBS; do
    for _f in $_g; do
      [ -f "$_f" ] || continue
      cloud_quarantine_one "$_f" && _n=$((_n + 1))
    done
  done
  echo "$_n"
}

# 以目标目录内的临时副本和硬链接原子占位，防止并发新配置被覆盖。
cloud_restore_one() {
  local src="$1" dst="$2" tmp
  if [ -e "$dst" ]; then
    cmp -s "$src" "$dst" || return 1
    rm -f "$src" 2>/dev/null || return 1
    return 0
  fi
  tmp="${dst}.restore.$$"
  [ ! -e "$tmp" ] || return 1
  cp -p "$src" "$tmp" 2>/dev/null || { rm -f "$tmp" 2>/dev/null; return 1; }
  if ! ln "$tmp" "$dst" 2>/dev/null; then
    rm -f "$tmp" 2>/dev/null
    return 1
  fi
  if ! rm -f "$tmp" 2>/dev/null; then
    return 1
  fi
  if ! rm -f "$src" 2>/dev/null; then
    return 1
  fi
}

# 关闭云控屏蔽时归还隔离区文件（按 _sources.log 精确回原路径，回不去则放回云端目录）。
cloud_restore() {
  [ -d "$CLOUD_QDIR" ] || { echo 0; return 0; }
  local _n=0 _failed=0
  for _f in "$CLOUD_QDIR"/*; do
    [ -f "$_f" ] || continue
    _b=$(basename "$_f")
    [ "$_b" = "_sources.log" ] && continue
    _src=$(grep -F "$_b|" "$CLOUD_QDIR/_sources.log" 2>/dev/null | tail -n1 | cut -d'|' -f2-)
    # 去掉 `<ts>__` 或 `<ts>__<n>__` 前缀还原原文件名
    _orig=$_b
    case "$_orig" in
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]_[0-9][0-9][0-9][0-9][0-9][0-9]__*) _orig=${_orig#*__} ;;
    esac
    case "$_orig" in
      [0-9]*__*) _orig=${_orig#*__} ;;
    esac
    if [ -n "$_src" ] && [ -d "$(dirname "$_src")" ]; then
      if [ -e "$_src" ]; then
        if cmp -s "$_f" "$_src" && rm -f "$_f" 2>/dev/null; then
          _n=$((_n + 1)); continue
        fi
        _failed=1; blog "云控归还目标冲突，保留隔离文件: $_src"; continue
      fi
      cloud_restore_one "$_f" "$_src" && { _n=$((_n + 1)); continue; }
    fi
    _restored=0
    _conflict=0
    for _d in $CLOUD_DIRS; do
      [ -d "$_d" ] || continue
      if [ -e "$_d/$_orig" ]; then _conflict=1; continue; fi
      if cloud_restore_one "$_f" "$_d/$_orig"; then
        _n=$((_n + 1)); _restored=1; break
      fi
    done
    if [ "$_restored" != "1" ]; then
      _failed=1
      if [ "$_conflict" = "1" ]; then
        blog "云控归还目标冲突，保留隔离文件: $_orig"
      else
        blog "云控归还失败: $_f"
      fi
    fi
  done
  blog "云控归还: $_n 个"
  echo "$_n"
  [ "$_failed" = "0" ]
}

# 隔离区只保留最近 CLOUD_KEEP_DAYS 天；每 CLOUD_PURGE_INTERVAL 秒最多清理一次，清完重建 _sources.log。
cloud_purge_quarantine() {
  [ -d "$CLOUD_QDIR" ] || return 0
  _now=$(date +%s 2>/dev/null)
  case "$_now" in ''|*[!0-9]*) return 0 ;; esac
  _last=$(cat "$CLOUD_PURGE_TS" 2>/dev/null)
  case "$_last" in ''|*[!0-9]*) _last=0 ;; esac
  [ $((_now - _last)) -ge "$CLOUD_PURGE_INTERVAL" ] || return 0
  _cut=$(date -d "@$((_now - CLOUD_KEEP_DAYS * 86400))" '+%Y%m%d_%H%M%S' 2>/dev/null)
  case "$_cut" in ''|*[!0-9_]*) printf '%s' "$_now" > "$CLOUD_PURGE_TS" 2>/dev/null; return 0 ;; esac
  _log="$CLOUD_QDIR/_sources.log"
  for _f in "$CLOUD_QDIR"/*; do
    [ -f "$_f" ] || continue
    _b=$(basename "$_f")
    [ "$_b" = "_sources.log" ] && continue
    case "$_b" in
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]_[0-9][0-9][0-9][0-9][0-9][0-9]__*) _ts=${_b%%__*} ;;
      *) continue ;;
    esac
    [ "$_ts" \< "$_cut" ] || continue
    rm -f "$_f" 2>/dev/null && blog "云控隔离区清理过期: $_b"
  done
  if [ -f "$_log" ]; then
    _tmp="$_log.tmp.$$"
    : > "$_tmp" 2>/dev/null
    while IFS='|' read -r _k _p; do
      [ -n "$_k" ] || continue
      [ -f "$CLOUD_QDIR/$_k" ] && printf '%s|%s\n' "$_k" "$_p" >> "$_tmp"
    done < "$_log"
    mv -f "$_tmp" "$_log" 2>/dev/null || rm -f "$_tmp" 2>/dev/null
  fi
  printf '%s' "$_now" > "$CLOUD_PURGE_TS" 2>/dev/null
}

# 独立开关开启时：冻结 Joyose 云控联网，并每 JOYOSE_CLEAR_INTERVAL 秒清空应用数据。
joyose_shield() {
  [ "$(cfg_get joyose_clean 1)" = "1" ] || return 0
  [ "$(getprop persist.sys.sc_allow_conn 2>/dev/null)" = "0" ] && return 0
  if setprop persist.sys.sc_allow_conn 0 2>/dev/null; then
    blog "Joyose 云控已屏蔽（persist.sys.sc_allow_conn=0）"
  else
    blog "Joyose 云控屏蔽设置失败"
  fi
}

# 每 JOYOSE_CLEAR_INTERVAL 秒一次；pm clear 会重置游戏调优与云控规则，不可恢复。
joyose_purge() {
  [ "$(cfg_get joyose_clean 1)" = "1" ] || return 0
  [ -d "$JOYOSE_DATA_DIR" ] || return 0
  _now=$(date +%s 2>/dev/null)
  case "$_now" in ''|*[!0-9]*) return 0 ;; esac
  _last=$(cat "$JOYOSE_CLEAR_TS" 2>/dev/null)
  case "$_last" in ''|*[!0-9]*) _last=0 ;; esac
  [ $((_now - _last)) -ge "$JOYOSE_CLEAR_INTERVAL" ] || return 0
  if pm clear "$JOYOSE_PKG" >/dev/null 2>&1; then
    blog "Joyose 数据已清除（重置云控规则）"
  else
    blog "Joyose 数据清除失败"
  fi
  printf '%s' "$_now" > "$JOYOSE_CLEAR_TS" 2>/dev/null
}

# 主循环巡检触点：cloud_guard=1 才隔离，=0 只更新状态（归还由 xjctl cloud off 触发）。
cloud_tick() {
  cloud_purge_quarantine
  joyose_shield
  joyose_purge
  if [ "$(cfg_get cloud_guard 1)" != "1" ]; then
    cloud_state_write off "$(cloud_blocked_total)"
    return 0
  fi
  _tot=$(cloud_count)
  if [ "$_tot" = "0" ]; then
    cloud_state_write clean "$(cloud_blocked_total)"
    return 0
  fi
  _m=$(cloud_quarantine)
  _bt=$(( $(cloud_blocked_total) + _m ))
  cloud_state_write blocked "$_bt"
  blog "云控巡检: 命中 $_tot 隔离 $_m 累计 $_bt"
}

cloud_status() {
  echo "cloud_guard=$(cfg_get cloud_guard 1)"
  echo "载荷=$(basename "$(baa_src)") 变体=$(baa_cloud_variant)"
  echo "云端目录待检=$(cloud_count) 隔离区=$(ls -1 "$CLOUD_QDIR" 2>/dev/null | grep -vc '^_sources.log$')"
  grep -E '^last_|^blocked_total=' "$CLOUD_STATE" 2>/dev/null
}

# ---------- 充满定时断充 ----------
# 充满（100% 且涓流低于阈值连续 3 次）后按 charge_cutoff(HH:MM) 计时，到点写断充节点；
# 拔插或电量降到安全线自动恢复。断充节点只接受 input_suspend / charge_control_limit，
# 且只验证恢复方向（写 0），不在充电中写停充值做破坏性探测。
CHG_CUTOFF_STATE="$BT_STATE/chg_cutoff.state"
CHG_CUTOFF_NODE="$BT_STATE/chg_cutoff.node"
CHG_CUTOFF_LOWCNT="$BT_STATE/chg_cutoff.lowcnt"
CHG_CUTOFF_SAFE_SOC=30
CHG_CUTOFF_USB="${CHG_CUTOFF_USB:-/sys/class/power_supply/usb}"
CHG_CUTOFF_INTERFACE="${CHG_CUTOFF_INTERFACE:-/sys/class/xm_power/charger/xm_charge_interface}"

chg_cutoff_node_for_device() {
  return 1
}

chg_cutoff_node_allowed() {
  local selected
  selected=$(chg_cutoff_node_for_device) || selected=""
  [ "$1" = "$selected" ] && [ -n "$selected" ]
}

chg_cutoff_usb_state() {
  local present online
  present=$(cat "$CHG_CUTOFF_USB/present" 2>/dev/null)
  online=$(cat "$CHG_CUTOFF_USB/online" 2>/dev/null)
  case "$present:$online" in
    1:*|*:1) printf connected ;;
    0:0) printf disconnected ;;
    *) printf unknown ;;
  esac
}

chg_cutoff_secs() {
  local t h m h10 m10 s
  t=$1
  case "$t" in *:*) ;; *) return 1 ;; esac
  h=${t%%:*}; m=${t##*:}
  case "$h" in ''|*[!0-9]*) return 1 ;; esac
  case "$m" in ''|*[!0-9]*) return 1 ;; esac
  h10=$h; while [ "$h10" != "${h10#0}" ]; do h10=${h10#0}; done; [ -n "$h10" ] || h10=0
  m10=$m; while [ "$m10" != "${m10#0}" ]; do m10=${m10#0}; done; [ -n "$m10" ] || m10=0
  [ "$h10" -le 8 ] && [ "$m10" -le 59 ] || return 1
  s=$((h10 * 3600 + m10 * 60))
  [ "$s" -ge 60 ] && [ "$s" -le 28800 ] || return 1
  echo "$s"
}

chg_cutoff_probe() {
  local node original uevent
  node=$(chg_cutoff_node_for_device) || return 1
  [ -f "$node" ] && [ -r "$node" ] && [ -w "$node" ] || return 1
  uevent=$(cat "${node%/*}/uevent" 2>/dev/null)
  case "$uevent" in *DRIVER=mca_charge_interface*OF_COMPATIBLE_0=mca,charge_interface*) ;; *) return 1 ;; esac
  original=$(cat "$node" 2>/dev/null)
  case "$original" in 0) ;; *) return 1 ;; esac
  printf '%s|%s' "$node" "$original"
}

chg_cutoff_write() {
  local node=$1 value=$2
  [ -e "$node" ] || return 1
  printf '%s\n' "$value" > "$node" 2>/dev/null || return 1
  [ "$(cat "$node" 2>/dev/null)" = "$value" ]
}

chg_cutoff_set() {
  local act spec node original current
  act=$1
  spec=$(cat "$CHG_CUTOFF_NODE" 2>/dev/null)
  if [ -z "$spec" ]; then
    [ "$act" = 1 ] || return 0
    spec=$(chg_cutoff_probe) || return 1
    printf '%s\n' "$spec" > "$CHG_CUTOFF_NODE.tmp" 2>/dev/null || return 1
    mv -f "$CHG_CUTOFF_NODE.tmp" "$CHG_CUTOFF_NODE" 2>/dev/null || return 1
  fi
  node=${spec%%|*}; original=${spec#*|}
  chg_cutoff_node_allowed "$node" "$act" || return 1
  [ "$original" = 0 ] || return 1
  if [ "$act" = 1 ]; then
    if chg_cutoff_write "$node" 1; then return 0; fi
    if chg_cutoff_write "$node" "$original"; then
      rm -f "$CHG_CUTOFF_NODE" 2>/dev/null
    fi
    return 1
  fi
  current=$(cat "$node" 2>/dev/null)
  [ "$current" = "$original" ] || chg_cutoff_write "$node" "$original" || return 1
  rm -f "$CHG_CUTOFF_NODE" 2>/dev/null || return 1
  return 0
}

chg_cutoff_tick() {
  local cf secs now soc st phase ft ct low cnt cur ma usb
  [ "$XJ_READONLY" = "1" ] && return 0
  cf=$BGU_CFG_CUTOFF
  if [ -z "$cf" ]; then
    if [ -f "$CHG_CUTOFF_NODE" ]; then
      chg_cutoff_set 0 >/dev/null 2>&1 || { blog "断充: 恢复节点失败，保留状态等待重试"; return 1; }
    elif [ "$(cut -d'|' -f1 "$CHG_CUTOFF_STATE" 2>/dev/null)" = cutoff ]; then
      blog "断充: 缺少原值记录，保留状态等待处理"
      return 1
    fi
    rm -f "$CHG_CUTOFF_STATE" "$CHG_CUTOFF_LOWCNT" 2>/dev/null
    return 0
  fi
  secs=$(chg_cutoff_secs "$cf") || return 0
  now=$(bgu_now)
  soc=$(cat "${BAT:-/sys/class/power_supply/battery}/capacity" 2>/dev/null)
  case "$soc" in ''|*[!0-9]*) soc=-1 ;; esac
  st=$(cat "${BAT:-/sys/class/power_supply/battery}/status" 2>/dev/null)
  phase=""; ft=0; ct=0
  if [ -f "$CHG_CUTOFF_STATE" ]; then
    IFS='|' read -r phase ft ct < "$CHG_CUTOFF_STATE"
  fi
  case "$phase" in
    cutoff)
      [ -s "$CHG_CUTOFF_NODE" ] || { blog "断充: 缺少原值记录，保留状态等待处理"; return 1; }
      if [ "$soc" -ge 0 ] && [ "$soc" -le "$CHG_CUTOFF_SAFE_SOC" ]; then
        chg_cutoff_set 0 >/dev/null 2>&1 || { blog "断充: 低电恢复失败，保留状态等待重试"; return 1; }
        printf 'idle|0|0' > "$CHG_CUTOFF_STATE" 2>/dev/null
        rm -f "$CHG_CUTOFF_LOWCNT" 2>/dev/null
        blog "断充: 电量 ${soc}% ≤ ${CHG_CUTOFF_SAFE_SOC}% 安全恢复充电"
        return 0
      fi
      case "$st" in
        Charging|Full) chg_cutoff_set 1 >/dev/null 2>&1 || blog "断充: 停充写入失败，下轮重试" ;;
        *)
          usb=$(chg_cutoff_usb_state)
          [ "$usb" = disconnected ] || return 0
          chg_cutoff_set 0 >/dev/null 2>&1 || { blog "断充: 拔线恢复失败，保留状态等待重试"; return 1; }
          printf 'idle|0|0' > "$CHG_CUTOFF_STATE" 2>/dev/null
          rm -f "$CHG_CUTOFF_LOWCNT" 2>/dev/null
          blog "断充: USB 已拔出，已恢复充电节点"
          ;;
      esac
      return 0 ;;
    timing)
      case "$st" in Charging|Full) ;; *)
        usb=$(chg_cutoff_usb_state)
        [ "$usb" = disconnected ] || return 0
        printf 'idle|0|0' > "$CHG_CUTOFF_STATE" 2>/dev/null
        rm -f "$CHG_CUTOFF_LOWCNT" 2>/dev/null
        return 0 ;;
      esac
      [ "$soc" -eq 100 ] || { printf 'idle|0|0' > "$CHG_CUTOFF_STATE" 2>/dev/null; return 0; }
      if [ $((now - ft)) -ge "$secs" ]; then
        if chg_cutoff_set 1 >/dev/null 2>&1; then
          printf 'cutoff|%s|%s' "$ft" "$now" > "$CHG_CUTOFF_STATE" 2>/dev/null
          blog "断充: 充满后计时到点，已断开充电（拔插恢复）"
        else
          blog "断充: 写节点失败，下轮重试"
        fi
      fi
      return 0 ;;
  esac
  case "$st" in Charging|Full) ;; *) return 0 ;; esac
  [ "$soc" -eq 100 ] || { rm -f "$CHG_CUTOFF_LOWCNT" 2>/dev/null; return 0; }
  low=$BGU_CFG_CUTOFF_MA
  cur=$(cat "${BAT:-/sys/class/power_supply/battery}/current_now" 2>/dev/null)
  case "$cur" in ''|*[!0-9-]*) ma=-1 ;; *) cur=${cur#-}; ma=$((cur / 1000)) ;; esac
  if [ "$ma" -ge 0 ] && [ "$ma" -le "$low" ]; then
    cnt=$(cat "$CHG_CUTOFF_LOWCNT" 2>/dev/null)
    case "$cnt" in ''|*[!0-9]*) cnt=0 ;; esac
    cnt=$((cnt + 1))
    printf '%s' "$cnt" > "$CHG_CUTOFF_LOWCNT" 2>/dev/null
    [ "$cnt" -ge 3 ] && printf 'timing|%s|0' "$now" > "$CHG_CUTOFF_STATE" 2>/dev/null
  else
    printf '0' > "$CHG_CUTOFF_LOWCNT" 2>/dev/null
  fi
}

# ---------- 健康度修复 ----------
# 恢复 smart_fv 快照、重启 batteryantiaging、清手机管家缓存；不碰 BAA 与 PSS。
battery_health_fix() {
  local fvd=0
  fvd=$(cat "$BGU_FV_DEFAULT" 2>/dev/null)
  case "$fvd" in ''|0|*[!0-9]*) fvd=0 ;; esac
  if [ "$fvd" != "0" ] && [ -f "$BGU_SMART_FV" ]; then
    chmod 666 "$BGU_SMART_FV" 2>/dev/null
    printf '%s' "$fvd" > "$BGU_SMART_FV" 2>/dev/null || return 1
    [ "$(cat "$BGU_SMART_FV" 2>/dev/null)" = "$fvd" ] || return 1
  fi
  setprop ctl.restart batteryantiaging 2>/dev/null
  if [ -d /data/user/0/com.miui.securitycenter/cache ]; then
    rm -rf /data/user/0/com.miui.securitycenter/cache/* 2>/dev/null
    am force-stop com.miui.securitycenter >/dev/null 2>&1
  fi
  blog "健康度修复: smart_fv=$fvd，antiaging 已重启，管家缓存已清"
  return 0
}

# ---------- fg 硬解容（仅运行时识别出唯一有效 FG 节点时）----------
FG_HARD_STATE="$BT_STATE/fg_hard_node"
FG_HARD_NODES="/sys/class/qcom-battery/thermal_fcc_ua /sys/class/xm_power/fg_master/thermal_fcc_ua /sys/devices/virtual/xm_power/fg_master/thermal_fcc_ua"

fg_hard_node_for_device() { return 1; }

fg_hard_node_allowed() {
  case "$1" in
    /sys/class/qcom-battery/thermal_fcc_ua|/sys/class/xm_power/fg_master/thermal_fcc_ua|/sys/devices/virtual/xm_power/fg_master/thermal_fcc_ua) return 0 ;;
    *) return 1 ;;
  esac
}

fg_hard_unlock() {
  local n found original tmp allowed
  [ "$(baa_state)" = active ] || { blog "fg 硬解容跳过：BAA 未确认挂载"; return 1; }
  allowed=$(fg_hard_node_for_device) || { blog "fg 硬解容跳过：机型节点支持未确认"; return 1; }
  fg_hard_node_allowed "$allowed" || { blog "fg 硬解容跳过：节点不在白名单"; return 1; }
  [ -s "$FG_HARD_STATE" ] && return 0
  found=""
  for n in $FG_HARD_NODES; do
    [ "$n" = "$allowed" ] || continue
    [ -e "$n" ] || continue
    [ -f "$n" ] && [ -r "$n" ] && [ -w "$n" ] || { blog "fg 硬解容跳过：节点能力未知 $n"; return 1; }
    original=$(cat "$n" 2>/dev/null)
    case "$original" in ''|*[!0-9]*) blog "fg 硬解容跳过：节点值未知 $n"; return 1 ;; esac
    [ "$original" -gt 0 ] 2>/dev/null || { blog "fg 硬解容跳过：节点不在限容态 $n"; return 1; }
    [ -z "$found" ] || { blog "fg 硬解容跳过：多个候选节点，所有权不明确"; return 1; }
    found=$n
  done
  [ -n "$found" ] || return 1
  fg_hard_node_allowed "$found" || return 1
  mkdir -p "$BT_STATE" 2>/dev/null || return 1
  tmp="$FG_HARD_STATE.tmp.$$"
  printf '%s|%s|pending\n' "$found" "$original" > "$tmp" 2>/dev/null || return 1
  mv -f "$tmp" "$FG_HARD_STATE" 2>/dev/null || { rm -f "$tmp" 2>/dev/null; return 1; }
  chmod 0664 "$found" 2>/dev/null
  if bgu_write_node "$found" 0; then
    tmp="$FG_HARD_STATE.tmp.$$"
    printf '%s|%s|active\n' "$found" "$original" > "$tmp" 2>/dev/null &&
      mv -f "$tmp" "$FG_HARD_STATE" 2>/dev/null || { rm -f "$tmp" 2>/dev/null; return 1; }
    blog "fg 硬解容: $found $original→0"
    return 0
  fi
  blog "fg 硬解容写入/回读失败，保留恢复记录: $found"
  return 1
}

fg_hard_restore() {
  local record node original phase current
  [ -s "$FG_HARD_STATE" ] || return 0
  record=$(cat "$FG_HARD_STATE" 2>/dev/null)
  node=${record%%|*}
  record=${record#*|}
  original=${record%%|*}
  phase=${record#*|}
  fg_hard_node_allowed "$node" || { blog "fg 硬解容恢复失败：记录路径无效"; return 1; }
  case "$original" in ''|*[!0-9]*) blog "fg 硬解容恢复失败：原值无效"; return 1 ;; esac
  [ -e "$node" ] && [ -f "$node" ] && [ -r "$node" ] || { blog "fg 硬解容恢复失败：节点不可读 $node"; return 1; }
  current=$(cat "$node" 2>/dev/null)
  if [ "$current" != "$original" ]; then
    chmod 0664 "$node" 2>/dev/null
    bgu_write_node "$node" "$original" || { blog "fg 硬解容恢复失败，保留重试记录: $node"; return 1; }
  fi
  [ "$(cat "$node" 2>/dev/null)" = "$original" ] || { blog "fg 硬解容恢复回读不符，保留重试记录: $node"; return 1; }
  rm -f "$FG_HARD_STATE" 2>/dev/null || return 1
  blog "fg 硬解容已恢复: $node=$original ($phase)"
  return 0
}

# ---------- 模块描述同步（低频，管理器卡片显示实时状态）----------
update_module_desc() {
  local full rated health unlock desc tmp _lease _until
  [ -f "$MODDIR/module.prop" ] || return 0
  # App 不在前台时不写盘：管理器卡片在下次打开 App 或手动操作时再同步。
  _lease="${XJ_VISIBLE_LEASE:-/storage/emulated/0/Android/data/com.hyperos.xj/files/visible.until}"
  _until=$(cat "$_lease" 2>/dev/null)
  case "$_until" in ''|*[!0-9]*) return 0 ;; esac
  [ "$_until" -ge "$(date +%s)" ] || return 0
  full=$(cat "${BAT:-/sys/class/power_supply/battery}/charge_full" 2>/dev/null)
  case "$full" in ''|*[!0-9]*) full="" ;; esac
  rated=$(cat "${BAT:-/sys/class/power_supply/battery}/charge_full_design" 2>/dev/null)
  case "$rated" in ''|*[!0-9]*) rated="" ;; esac
  health=""
  if [ -n "$full" ] && [ -n "$rated" ] && [ "$rated" -gt 0 ]; then
    health=$((full * 100 / rated))
  fi
  unlock=$(cfg_get unlock 1)
  desc="热炸了工具箱 ｜ 解容:$([ "$unlock" = "1" ] && echo 开 || echo 关)"
  [ -n "$full" ] && desc="$desc ｜ 满充 $((full / 1000))mAh"
  [ -n "$health" ] && desc="$desc ｜ 健康 ${health}%"
  tmp="$MODDIR/module.prop.tmp.$$"
  awk -v d="$desc" 'BEGIN{done=0} /^description=/{print "description=" d; done=1; next} {print} END{if(!done) print "description=" d}' \
    "$MODDIR/module.prop" > "$tmp" 2>/dev/null && mv -f "$tmp" "$MODDIR/module.prop" 2>/dev/null || rm -f "$tmp" 2>/dev/null
}

# ---------- 守护 tick：低频调度、低电保护与拔线恢复 ----------
# 由主循环每拍调用；采样值全部通过环境变量传入，避免重复读节点：
#   BAT_TEMP / BAT_VOLT / BAT_CAP / IS_CHARGING
#   XJ_NOW（单调秒）/ XJ_CONFIG_CHANGED(0/1) / XJ_CONNECTION_CHANGED(0/1)
# 配置只在首次与 XJ_CONFIG_CHANGED=1 时解析，其余拍用缓存。
BGU_LOW_FILE="$BAT_STATE/low_batt"
BGU_FV_DEFAULT="$BAT_STATE/fv_default"
BGU_FV_HOLD="$BAT_STATE/fv_hold"
BGU_FV_PENDING="$BAT_STATE/fv_restore_pending"
BGU_FV_CHECK="$BAT_STATE/fv_check_at"
BGU_CYCLE_REAL="$BAT_STATE/cycle_real"
BGU_SMART_FV="${BGU_SMART_FV:-/sys/class/xm_power/charger/smart_charge/smart_fv}"
BGU_FV_DOWN="${BGU_FV_DOWN:-/sys/class/qcom-battery/fv_down}"
BGU_QMAX_NODE="${BGU_QMAX_NODE:-/sys/class/xm_power/fg_master/qmax_cyclecount}"
BGU_CYCLE_REAL_FALLBACK="${BGU_CYCLE_REAL_FALLBACK:-/sys/class/xm_power/fg_master/cyclecount}"
BGU_CYCLE_NODES="${BGU_CYCLE_NODES:-/sys/class/xm_power/fg_master/cyclecount /sys/class/power_supply/battery/cycle_count}"
BGU_BAA_INTERVAL="${BGU_BAA_INTERVAL:-300}"
BGU_CLOUD_INTERVAL="${BGU_CLOUD_INTERVAL:-60}"
BGU_FV_INTERVAL="${BGU_FV_INTERVAL:-300}"
BGU_PSS_RETRY_INTERVAL="${BGU_PSS_RETRY_INTERVAL:-60}"
# 关机电压合法区间与 App 页面约定一致（2800~3500mV），越界按未配置处理。
BGU_TERM_MIN="${BGU_TERM_MIN:-2800}"
BGU_TERM_MAX="${BGU_TERM_MAX:-3500}"

BGU_INIT=0
BGU_CFG_LOADED=0
BGU_LAST_CHG=""
BGU_UNLOCK_PREV=""
BGU_LAST_BAA=-1
BGU_CLOUD_MODE=""
BGU_LAST_CLOUD=-1

bgu_batt_dir() { printf '%s' "${BGU_BATT_DIR:-${BAT:-/sys/class/power_supply/battery}}"; }

bgu_now() {
  local n=${XJ_NOW:-}
  case "$n" in ''|*[!0-9]*) n=$(cut -d. -f1 /proc/uptime 2>/dev/null) ;; esac
  case "$n" in ''|*[!0-9]*) n=$(date +%s 2>/dev/null) ;; esac
  printf '%s' "${n:-0}"
}

# 取整数配置；空/非数字/越界一律回退默认值。
bgu_int_or() {
  local v=$1 d=$2 lo=$3 hi=$4
  case "$v" in ''|*[!0-9]*) v=$d ;; esac
  if [ "$v" -lt "$lo" ] || [ "$v" -gt "$hi" ]; then v=$d; fi
  printf '%s' "$v"
}

bgu_cfg_load() {
  BGU_CFG_CYCLE=$(cfg_get cycle_fake "")
  BGU_CFG_TERM_V=$(cfg_get term_v "")
  case "$BGU_CFG_TERM_V" in
    ''|*[!0-9]*) BGU_CFG_TERM_V="" ;;
    *)
      if [ "$BGU_CFG_TERM_V" -lt "$BGU_TERM_MIN" ] || [ "$BGU_CFG_TERM_V" -gt "$BGU_TERM_MAX" ]; then
        blog "term_v=${BGU_CFG_TERM_V}mV 超出 ${BGU_TERM_MIN}~${BGU_TERM_MAX}mV，按未配置处理"
        BGU_CFG_TERM_V=""
      fi ;;
  esac
  BGU_CFG_UNLOCK=$(cfg_get unlock 1)
  [ "$BGU_CFG_UNLOCK" = "1" ] || BGU_CFG_UNLOCK=0
  BGU_CFG_PSS_DISABLE=$(cfg_get pss_disable 1)
  [ "$BGU_CFG_PSS_DISABLE" = "1" ] || BGU_CFG_PSS_DISABLE=0
  BGU_CFG_PSS_LOW=$(bgu_int_or "$(cfg_get pss_low_soc 0)" 0 0 100)
  BGU_CFG_PSS_HYST=$(bgu_int_or "$(cfg_get pss_low_hyst 5)" 5 0 100)
  BGU_CFG_CLOUD=$(cfg_get cloud_guard 1)
  [ "$BGU_CFG_CLOUD" = "1" ] || BGU_CFG_CLOUD=0
  BGU_CFG_CUTOFF=$(cfg_get charge_cutoff "")
  BGU_CFG_CUTOFF_MA=$(bgu_int_or "$(cfg_get charge_cutoff_ma 50)" 50 0 10000)
  BGU_CFG_SHUT_SOC=$(bgu_int_or "$(cfg_get shutdown_check_soc 20)" 20 0 100)
  BGU_CFG_SHUT_EXIT=$(bgu_int_or "$(cfg_get shutdown_exit_soc 25)" 25 0 100)
  # 进入阈值和回升阈值都必须可达；SOC≤低阈值进入，SOC≥回升阈值退出。
  [ "$BGU_CFG_SHUT_SOC" -lt 100 ] || BGU_CFG_SHUT_SOC=99
  if [ "$BGU_CFG_SHUT_EXIT" -le "$BGU_CFG_SHUT_SOC" ]; then
    BGU_CFG_SHUT_EXIT=$((BGU_CFG_SHUT_SOC + 5))
  fi
  [ "$BGU_CFG_SHUT_EXIT" -le 100 ] || BGU_CFG_SHUT_EXIT=100
  BGU_CFG_SHUT_INT=$(bgu_int_or "$(cfg_get shutdown_check_interval 2)" 2 1 60)
  BGU_CFG_LOADED=1
}

bgu_cycle_tick() {
  local cf cr n
  [ "$XJ_READONLY" = "1" ] && return 0
  cf=$BGU_CFG_CYCLE
  [ -n "$cf" ] || return 0
  # 首次伪装前锁存真实值，卸载时 battery_restore 靠它写回。
  if [ ! -f "$BGU_CYCLE_REAL" ]; then
    cr=$(cat "$BGU_QMAX_NODE" 2>/dev/null)
    case "$cr" in ''|*[!0-9]*) cr=$(cat "$BGU_CYCLE_REAL_FALLBACK" 2>/dev/null) ;; esac
    case "$cr" in
      ''|*[!0-9]*) ;;
      *)
        if [ "$cr" != "$cf" ]; then
          mkdir -p "$BAT_STATE" 2>/dev/null
          printf '%s' "$cr" > "$BGU_CYCLE_REAL" 2>/dev/null
        fi ;;
    esac
  fi
  for n in $BGU_CYCLE_NODES; do
    [ -f "$n" ] && [ -w "$n" ] || continue
    [ "$(cat "$n" 2>/dev/null)" = "$cf" ] || { chmod 0666 "$n" 2>/dev/null; printf '%s\n' "$cf" > "$n" 2>/dev/null; }
  done
}

bgu_pss_tick() {
  local soc
  if [ "$BGU_CFG_UNLOCK" != "1" ]; then
    if [ -f "$BAT_STATE/pss_disabled_by_module" ]; then pss_enable || return 1; fi
    rm -f "$BAT_STATE/pss_dynamic" 2>/dev/null || return 1
    return 0
  fi
  [ "$BGU_CFG_PSS_DISABLE" = "1" ] || return 0
  # 静态模式（pss_low_soc=0）由 battery_boot / 开关一次性处理，不在每拍动作。
  [ "$BGU_CFG_PSS_LOW" -gt 0 ] 2>/dev/null || return 0
  soc=${BAT_CAP:-}
  case "$soc" in ''|*[!0-9]*) return 0 ;; esac
  pss_guard_soc "$BGU_CFG_PSS_LOW" "$BGU_CFG_PSS_HYST" "$soc"
}

bgu_write_node() {
  local p=$1 v=$2
  [ -e "$p" ] || return 1
  chmod 0664 "$p" 2>/dev/null
  printf '%s\n' "$v" > "$p" 2>/dev/null || return 1
  [ "$(cat "$p" 2>/dev/null)" = "$v" ]
}

bgu_fv_tick() {
  local force=$1 now=$2 last ok n cur pending held def changed restore_only
  restore_only=0
  if [ "$BGU_CFG_UNLOCK" != "1" ]; then
    pending=0; [ -f "$BGU_FV_PENDING" ] && pending=1
    held=0; [ -f "$BGU_FV_HOLD" ] && held=1
    [ "$pending" = 1 ] || [ "$held" = 1 ] || return 0
    force=1
    restore_only=1
  fi
  if [ "${IS_CHARGING:-0}" = "1" ] && [ "$restore_only" != 1 ]; then
    # 已压过 0 且未到低频复查点：不读不写，避免每拍访问节点。
    if [ "$force" != "1" ] && [ -f "$BGU_FV_HOLD" ]; then
      last=$(cat "$BGU_FV_CHECK" 2>/dev/null)
      case "$last" in ''|*[!0-9]*) last=-1 ;; esac
      [ "$((now - last))" -lt "$BGU_FV_INTERVAL" ] && return 0
    fi
    ok=1
    for n in "$BGU_SMART_FV" "$BGU_FV_DOWN"; do
      [ -e "$n" ] || continue
      cur=$(cat "$n" 2>/dev/null)
      if [ "$n" = "$BGU_SMART_FV" ]; then
        def=$(cat "$BGU_FV_DEFAULT" 2>/dev/null)
        case "$def" in ''|0|*[!0-9]*)
          case "$cur" in ''|0|*[!0-9]*) ok=0; continue ;; esac
          if ! { printf '%s' "$cur" > "$BGU_FV_DEFAULT.tmp" 2>/dev/null &&
                 mv -f "$BGU_FV_DEFAULT.tmp" "$BGU_FV_DEFAULT" 2>/dev/null; }; then
            ok=0
            continue
          fi ;;
        esac
      fi
      [ "$cur" = "0" ] && continue
      bgu_write_node "$n" 0 || ok=0
    done
    if [ "$ok" = "1" ]; then
      printf '1' > "$BGU_FV_HOLD" 2>/dev/null
      printf '%s' "$now" > "$BGU_FV_CHECK" 2>/dev/null
      rm -f "$BGU_FV_PENDING" 2>/dev/null
    else
      printf '1' > "$BGU_FV_PENDING" 2>/dev/null
      return 1
    fi
    return 0
  fi

  # 非充电：只有存在待恢复标记、有快照且到低频复查点，或连接/配置变化时才碰节点。
  pending=0; [ -f "$BGU_FV_PENDING" ] && pending=1
  held=0; [ -f "$BGU_FV_HOLD" ] && held=1
  if [ "$force" != "1" ] && [ "$pending" = 0 ] && [ "$held" = 0 ]; then
    [ -f "$BGU_FV_DEFAULT" ] || return 0
    last=$(cat "$BGU_FV_CHECK" 2>/dev/null)
    case "$last" in ''|*[!0-9]*) last=-1 ;; esac
    [ "$((now - last))" -lt "$BGU_FV_INTERVAL" ] && return 0
  fi
  def=$(cat "$BGU_FV_DEFAULT" 2>/dev/null)
  case "$def" in
    ''|0|*[!0-9]*)
      if [ "$pending" = "1" ] || [ "$held" = "1" ]; then
        if [ "$(cat "$BGU_FV_PENDING" 2>/dev/null)" != "logged" ]; then
          printf '1' > "$BGU_FV_PENDING" 2>/dev/null
          blog "smart_fv 恢复缺少有效原值快照"
          printf 'logged' > "$BGU_FV_PENDING" 2>/dev/null
        fi
        return 1
      fi
      return 0 ;;
  esac
  ok=1; changed=0
  if [ ! -e "$BGU_SMART_FV" ]; then
    [ -f "$BGU_FV_PENDING" ] || printf '1' > "$BGU_FV_PENDING" 2>/dev/null
    [ "$pending" = "1" ] || blog "smart_fv 恢复失败，节点不可用（目标 $def）"
    return 1
  fi
  cur=$(cat "$BGU_SMART_FV" 2>/dev/null)
  if [ "$cur" != "$def" ]; then
    changed=1
    bgu_write_node "$BGU_SMART_FV" "$def" || ok=0
  fi
  if [ "$ok" = "1" ]; then
    rm -f "$BGU_FV_HOLD" "$BGU_FV_PENDING" 2>/dev/null
    printf '%s' "$now" > "$BGU_FV_CHECK" 2>/dev/null
    [ "$changed" = "1" ] && blog "smart_fv 已恢复原值 $def"
  else
    # 失败只记一次，后续每拍安静重试，避免日志刷屏。
    [ -f "$BGU_FV_PENDING" ] || blog "smart_fv 恢复失败，稍后重试（目标 $def）"
    printf '1' > "$BGU_FV_PENDING" 2>/dev/null
    return 1
  fi
  return 0
}

bgu_baa_tick() {
  local force=$1 now=$2
  if [ "$BGU_CFG_UNLOCK" != "1" ]; then
    BGU_UNLOCK_PREV=0
    return 0
  fi
  # 开机、配置变更、重新开启解容时立即巡检一次。
  [ "$BGU_UNLOCK_PREV" = "1" ] || force=1
  if [ "$force" != "1" ] && [ "$BGU_LAST_BAA" != -1 ] && [ "$((now - BGU_LAST_BAA))" -lt "$BGU_BAA_INTERVAL" ]; then
    BGU_UNLOCK_PREV=1
    return 0
  fi
  BGU_UNLOCK_PREV=1
  BGU_LAST_BAA=$now
  case "$(baa_state)" in
    active|skipped) return 0 ;;
  esac
  blog "BAA inactive detected, remounting"
  baa_mount >/dev/null 2>&1 || return $?
  setprop ctl.restart batteryantiaging 2>/dev/null
  if [ "$(baa_state)" = "active" ]; then
    blog "BAA remounted OK"
  else
    blog "BAA remount failed（仍 inactive，可能缺 PID1 namespace）"
  fi
}

bgu_cloud_tick() {
  local now=$1
  if [ "$BGU_CFG_CLOUD" = "1" ]; then
    if [ "$BGU_CLOUD_MODE" != "1" ] || [ "$BGU_LAST_CLOUD" = -1 ] || [ "$((now - BGU_LAST_CLOUD))" -ge "$BGU_CLOUD_INTERVAL" ]; then
      cloud_tick
      BGU_LAST_CLOUD=$now
    fi
    BGU_CLOUD_MODE=1
  else
    # 关闭时只在「从开到关」写一次 off，之后不再反复调用。
    if [ "$BGU_CLOUD_MODE" != "0" ]; then
      cloud_tick
      BGU_LAST_CLOUD=$now
    fi
    BGU_CLOUD_MODE=0
  fi
}

bgu_volt_uv() {
  local v
  v=$(cat "$(bgu_batt_dir)/voltage_now" 2>/dev/null)
  case "$v" in ''|*[!0-9]*) v=${BAT_VOLT:-} ;; esac
  printf '%s' "$v"
}

bgu_volt_ok() {
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  # 0 与超出手机电池合理范围（1~10V）的读数都视为无效，不据此关机。
  [ "$1" -ge 1000000 ] && [ "$1" -le 10000000 ] || return 1
  return 0
}

bgu_low_set() {
  local soc=$1
  [ -f "$BGU_LOW_FILE" ] && return 0
  mkdir -p "$BAT_STATE" 2>/dev/null
  printf '1' > "$BGU_LOW_FILE" 2>/dev/null
  blog "低电监测进入：SOC=${soc:-未知}% ≤ ${BGU_CFG_SHUT_SOC}%，每 ${BGU_CFG_SHUT_INT}s 检查电压（阈值 ${BGU_CFG_TERM_V}mV）"
}

bgu_low_clear() {
  [ -f "$BGU_LOW_FILE" ] || return 0
  rm -f "$BGU_LOW_FILE" 2>/dev/null
  blog "低电监测退出"
}

bgu_shutdown_check() {
  local mode=$1 uv mv
  if [ "$mode" = "active" ]; then
    uv=$(bgu_volt_uv)
  else
    uv=${BAT_VOLT:-}
  fi
  bgu_volt_ok "$uv" || return 0
  mv=$((uv / 1000))
  [ "$mv" -le "$BGU_CFG_TERM_V" ] || return 0
  log "电压 ${mv}mV ≤ 关机阈值 ${BGU_CFG_TERM_V}mV，执行关机"
  reboot -p 2>/dev/null || svc power shutdown 2>/dev/null
}

bgu_low_tick() {
  local soc low
  if [ -z "$BGU_CFG_TERM_V" ]; then
    bgu_low_clear
    return 0
  fi
  if [ "${IS_CHARGING:-0}" = "1" ]; then
    bgu_low_clear
    return 0
  fi
  soc=${BAT_CAP:-}
  low=0
  case "$soc" in
    ''|*[!0-9]*) low=1 ;;
    *)
      if [ "$soc" -gt 100 ]; then
        low=1
      elif [ -f "$BGU_LOW_FILE" ]; then
        [ "$soc" -ge "$BGU_CFG_SHUT_EXIT" ] || low=1
      else
        [ "$soc" -le "$BGU_CFG_SHUT_SOC" ] && low=1
      fi ;;
  esac
  if [ "$low" = "1" ]; then
    bgu_low_set "$soc"
    bgu_shutdown_check active
  else
    bgu_low_clear
  fi
}

battery_guard_tick() {
  local cfg conn chg now force rc tick_rc
  [ "$XJ_READONLY" = "1" ] && return 0
  cfg=${XJ_CONFIG_CHANGED:-0}
  conn=${XJ_CONNECTION_CHANGED:-0}
  chg=${IS_CHARGING:-0}
  now=$(bgu_now)
  force=0
  if [ "$BGU_CFG_LOADED" != "1" ] || [ "$cfg" = "1" ]; then
    bgu_cfg_load
    force=1
  fi
  if [ "$BGU_INIT" != "1" ] || [ "$conn" = "1" ] || [ "$BGU_LAST_CHG" != "$chg" ]; then
    force=1
  fi
  rc=0
  bgu_cycle_tick
  bgu_pss_tick || rc=$?
  bgu_fv_tick "$force" "$now" || { tick_rc=$?; [ "$rc" -ne 0 ] || rc=$tick_rc; }
  bgu_baa_tick "$force" "$now"
  bgu_cloud_tick "$now"
  chg_cutoff_tick
  bgu_low_tick
  BGU_LAST_CHG=$chg
  BGU_INIT=1
  return "$rc"
}

# 低电时主循环应使用的 sleep 秒数；正常返回空，由主循环沿用原间隔。
battery_poll_interval() {
  local tv interval
  [ -f "$BGU_LOW_FILE" ] || return 0
  tv=$(cfg_get term_v "")
  case "$tv" in ''|*[!0-9]*) return 0 ;; esac
  [ "$tv" -ge "$BGU_TERM_MIN" ] && [ "$tv" -le "$BGU_TERM_MAX" ] || return 0
  interval=$(cfg_get shutdown_check_interval 2)
  case "$interval" in ''|*[!0-9]*) interval=2 ;; esac
  [ "$interval" -ge 1 ] && [ "$interval" -le 60 ] || interval=2
  printf '%s' "$interval"
}

# ---------- 卸载/关闭时的节点还原 ----------
# uninstall.sh 在 baa_umount 之后调用：BAA 已交回原厂，这里把 smart_fv 与
# 循环计数写回模块接管前的值，否则模块删除后节点停在 0 / 伪装值。
battery_suspend() {
  local rc=0 tick_rc unlock
  bgu_cfg_load
  unlock=$BGU_CFG_UNLOCK
  BGU_CFG_UNLOCK=0
  bgu_fv_tick 1 "$(bgu_now)" || rc=$?
  BGU_CFG_UNLOCK=$unlock
  fg_hard_restore || { tick_rc=$?; [ "$rc" -ne 0 ] || rc=$tick_rc; }
  pss_enable || { tick_rc=$?; [ "$rc" -ne 0 ] || rc=$tick_rc; }
  if [ "$rc" -eq 0 ]; then
    rm -f "$BAT_STATE/pss_dynamic" 2>/dev/null || rc=$?
  fi
  [ "$rc" -eq 0 ] || return "$rc"
  blog "battery ownership suspended"
}

battery_restore() {
  local rc=0 def real n restore_rc
  fg_hard_restore || { restore_rc=$?; rc=$restore_rc; }
  if [ -f "$CHG_CUTOFF_NODE" ]; then
    if chg_cutoff_set 0; then
      rm -f "$CHG_CUTOFF_STATE" "$CHG_CUTOFF_LOWCNT" 2>/dev/null
    else
      blog "restore: 断充节点恢复失败，保留状态重试"
      rc=1
    fi
  elif [ "$(cut -d'|' -f1 "$CHG_CUTOFF_STATE" 2>/dev/null)" = cutoff ]; then
    blog "restore: 断充缺少原值记录，保留状态"
    rc=1
  fi
  def=$(cat "$BGU_FV_DEFAULT" 2>/dev/null)
  case "$def" in
    ''|0|*[!0-9]*)
      if [ -f "$BGU_FV_HOLD" ] || [ -f "$BGU_FV_PENDING" ]; then
        blog "restore: smart_fv 原值快照无效"
        rc=1
      fi ;;
    *)
      if ! bgu_write_node "$BGU_SMART_FV" "$def"; then
        blog "restore: smart_fv 写入失败（wanted $def）"
        rc=1
      else
        blog "restore: smart_fv -> $def"
      fi ;;
  esac
  real=$(cat "$BGU_QMAX_NODE" 2>/dev/null)
  case "$real" in ''|*[!0-9]*) real=$(cat "$BGU_CYCLE_REAL" 2>/dev/null) ;; esac
  case "$real" in
    ''|*[!0-9]*)
      [ -f "$BGU_CYCLE_REAL" ] && { blog "restore: 无真实循环值，循环还原失败"; rc=1; } ;;
    *)
      for n in $BGU_CYCLE_NODES; do
        [ -e "$n" ] || continue
        [ "$(cat "$n" 2>/dev/null)" = "$real" ] && continue
        if bgu_write_node "$n" "$real"; then
          blog "restore: $n -> $real"
        else
          blog "restore: $n 写入失败（wanted $real）"
          rc=1
        fi
      done ;;
  esac
  return "$rc"
}
