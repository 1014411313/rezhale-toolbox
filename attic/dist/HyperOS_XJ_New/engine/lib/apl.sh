#!/system/bin/sh
# engine/lib/apl.sh — 自适应功率爬坡器（APL）。被 xjdaemon / xjctl source 的库，不单独常驻。
# 算法整理自「电池解容工具箱」scripts/apl.sh：按 SOC 分段学习硬件真实上限，插枪先回上限，
# 给不上（塌陷/硬故障）就退让并锁定，稳定后小幅上探，学习档案只增不减。
# 本库只负责算目标电流，写 $STATE/apl_target_ma 供 power.sh 的 inf 档读取。
#
# 安全边界（永不越界）：
#   目标 ≤ min(DTBO div_max_curr, apl_max_ma, 20000)
#   温度线：有温控档位温度上限时以其为降档线，低于（上限 − 2℃）才恢复上探；
#           无档位线时按 DTBO ffc_temp_high-8 判断能否上探；温度降流由 power.sh 执行。
#   CV 段（vbat ≥ vterm-30mV）、未插枪、power_limit≠inf 一律让路（移除目标文件）

APL_LIB=1
APL_TGT="$STATE/apl_target_ma"
APL_STATE="$STATE/apl_state"
APL_WARMUP=90
APL_TEMP_HYST=2
APL_ADP_DEBOUNCE=3

# 档位→温度上限映射（单一来源，见 lib/apl_temp.sh）
[ -f "$DIR/lib/apl_temp.sh" ] && . "$DIR/lib/apl_temp.sh"

apl_num() {
  case "$1" in ''|*[!0-9]*) printf '%s' 0 ;; *) printf '%s' "$1" ;; esac
}

# /proc/device-tree 里的 big-endian u32 数组最大值（DTBO 参数）
apl_dt_u32_max() {
  local output size
  [ -e "$1" ] || { printf '%s' ""; return 0; }
  size=$(wc -c < "$1" 2>/dev/null)
  size=${size##* }
  case "$size" in ''|*[!0-9]*) printf '%s' ""; return 0 ;; esac
  [ "$size" -ge 4 ] && [ $((size % 4)) -eq 0 ] || { printf '%s' ""; return 0; }
  output=$(od -An -tu1 -v "$1" 2>/dev/null | awk '
    { for (i = 1; i <= NF; i++) a[++n] = $i }
    END {
      if (n < 4) { print ""; exit }
      max = 0
      for (i = 1; i + 3 <= n; i += 4) {
        v = a[i] * 16777216 + a[i+1] * 65536 + a[i+2] * 256 + a[i+3]
        if (v > max) max = v
      }
      print max
    }')
  printf '%s' "$output"
}

# 充电泵允许的电流顶（DTBO div_max_curr）
dt_curr_cap_ma() {
  apl_dt_u32_max /proc/device-tree/soc/mca_strategy_quick_charge/div_max_curr
}

# 驱动允许的快充温度上界；APL 的温度线跟随它，避免「自己限制自己」
ffc_temp_high_c() {
  _v=$(apl_dt_u32_max /proc/device-tree/soc/mca_strategy_buckchg_class/ffc_temp_high)
  case "$_v" in ''|*[!0-9]*) printf '%s' 55 ;; *) printf '%s' "$_v" ;; esac
}

apl_vterm_mv() {
  _v=$(apl_dt_u32_max /proc/device-tree/soc/mca_strategy_quick_charge/max_vbat)
  case "$_v" in ''|*[!0-9]*) printf '%s' 4570 ;; *) printf '%s' "$_v" ;; esac
}

# DTBO div_max_curr 按 mA；FCC 按 power_supply 标准以 µA 导出，仅作动态回退上限。
apl_ceiling_ma() {
  local ceiling dt_cap raw_cap battery_cap configured_cap
  ceiling=""
  dt_cap=$(dt_curr_cap_ma)
  case "$dt_cap" in ''|*[!0-9]*) dt_cap="" ;; esac
  [ -n "$dt_cap" ] && [ "$dt_cap" -ge 300 ] && [ "$dt_cap" -le 50000 ] && ceiling="$dt_cap"
  raw_cap=$(apl_rd /sys/class/power_supply/battery/constant_charge_current_max)
  case "$raw_cap" in ''|*[!0-9]*) raw_cap="" ;; esac
  if [ -n "$raw_cap" ] && [ "$raw_cap" -ge 100000 ] && [ "$raw_cap" -le 100000000 ]; then
    battery_cap=$((raw_cap / 1000))
    if [ "$battery_cap" -ge 300 ]; then
      [ -z "$ceiling" ] || [ "$battery_cap" -ge "$ceiling" ] || ceiling="$battery_cap"
      [ -n "$ceiling" ] || ceiling="$battery_cap"
    fi
  fi
  [ -n "$ceiling" ] || { printf '0'; return 0; }
  [ "$ceiling" -gt 20000 ] && ceiling=20000
  configured_cap=$(cfg_get apl_max_ma "")
  case "$configured_cap" in
    ''|*[!0-9]*) ;;
    *) [ "$configured_cap" -gt 0 ] && [ "$configured_cap" -lt "$ceiling" ] && ceiling="$configured_cap" ;;
  esac
  printf '%s' "$ceiling"
}

apl_rd() {
  _v=$(cat "$1" 2>/dev/null)
  case "$_v" in ''|*[!0-9-]*) printf '%s' 0 ;; *) printf '%s' "$_v" ;; esac
}

# 只用协商电压档识别适配器；功率读数会随充电状态变化。
apl_adp_fp() {
  _v=$(apl_rd /sys/class/power_supply/usb/voltage_max)
  printf '%s' "$_v"
}

apl_prof_get() {
  [ -f "$_apl_prof" ] || { printf '%s' ""; return 0; }
  grep -a "^$1=" "$_apl_prof" 2>/dev/null | tail -n1 | cut -d= -f2
}

apl_prof_set() {
  {
    [ -f "$_apl_prof" ] && grep -av "^$1=" "$_apl_prof" 2>/dev/null
    printf '%s=%s\n' "$1" "$2"
  } > "$_apl_prof.tmp" 2>/dev/null && mv -f "$_apl_prof.tmp" "$_apl_prof" 2>/dev/null
}

# 所有 SOC 段的最大学习值：起步不被某一段低值污染
apl_prof_best() {
  [ -f "$_apl_prof" ] || { printf '%s' ""; return 0; }
  grep -a '^b[0-9]=' "$_apl_prof" 2>/dev/null | cut -d= -f2 | awk '
    { if ($1 + 0 > max) max = $1 + 0 }
    END { if (max > 0) print max }'
}

# 适配器变更判定（去抖）：新指纹需连续 APL_ADP_DEBOUNCE 拍稳定才认定换头，返回原因；
# 首次记录（档案无 adp）立即生效，避免插枪协商期指纹抖动把功率反复重置。
apl_adp_check() {
  _fp="$1"
  _old=$(apl_prof_get adp)
  case "$_old" in
    "${_fp}_"*)
      apl_prof_set adp "$_fp"
      apl_prof_set adpc ""
      apl_prof_set adpn 0
      return 0 ;;
  esac
  if [ -z "$_old" ]; then
    apl_prof_set adp "$_fp"
    apl_prof_set adpc ""
    apl_prof_set adpn 0
    return 0
  fi
  if [ "$_old" = "$_fp" ]; then
    [ -n "$(apl_prof_get adpc)" ] && { apl_prof_set adpc ""; apl_prof_set adpn 0; }
    return 0
  fi
  _cand=$(apl_prof_get adpc)
  if [ "$_cand" = "$_fp" ]; then
    _n=$(( $(apl_num "$(apl_prof_get adpn)") + 1 ))
  else
    _n=1
  fi
  if [ "$_n" -ge "$APL_ADP_DEBOUNCE" ]; then
    apl_prof_set adp "$_fp"
    apl_prof_set adpc ""
    apl_prof_set adpn 0
    printf '%s' "适配器变更"
    return 0
  fi
  apl_prof_set adpc "$_fp"
  apl_prof_set adpn "$_n"
}

# dmesg 增量里出现充电泵硬故障。游标按启动标识、事件时间和摘要保存；
# 只保留最近 300 行的索引，不复制或累积整份内核日志。
apl_boot_id() {
  cat "${APL_BOOT_ID_FILE:-/proc/sys/kernel/random/boot_id}" 2>/dev/null
}

apl_hard_fault() {
  _mark="$STATE/apl_dmesg_mark"
  _pending_mark="$STATE/apl_dmesg_mark.pending"
  rm -f "$_pending_mark" 2>/dev/null
  _dmesg=$(dmesg 2>/dev/null | tail -n 300 | tail -c 65536)
  [ -n "$_dmesg" ] || return 2
  _boot=$(apl_boot_id)
  [ -n "$_boot" ] || _boot=$(printf '%s\n' "$_dmesg" | head -n 1 | cksum 2>/dev/null | cut -d' ' -f1)
  [ -n "$_boot" ] || return 2

  _stored_boot=""; _stored_ts=""; _stored_hash=""; _stored_occ=0
  if [ -f "$_mark" ]; then
    IFS='|' read -r _stored_boot _stored_ts _stored_hash _stored_occ < "$_mark" 2>/dev/null
    case "$_stored_occ" in ''|*[!0-9]*) _stored_occ=0 ;; esac
  else
    _stored_boot="__missing__"
  fi
  _events=$(printf '%s\n' "$_dmesg" | grep -aE "open path fail|cp work abnormal|monitor charge abnormal" | while IFS= read -r _line; do
    _ts=$(printf '%s\n' "$_line" | sed -n 's/^\[\([^]]*\)\].*/\1/p')
    [ -n "$_ts" ] || _ts=0
    _hash=$(printf '%s' "$_line" | cksum 2>/dev/null | cut -d' ' -f1)
    printf '%s|%s\n' "$_ts" "$_hash"
  done)
  if [ -z "$_events" ]; then
    [ "$_stored_boot" = "$_boot" ] || printf '%s|0|0|0\n' "$_boot" > "$_pending_mark" 2>/dev/null
    return 1
  fi

  _current=$(printf '%s\n' "$_events" | tail -n 1)
  _current_ts=${_current%%|*}
  _current_hash=${_current#*|}
  _current_occ=$(printf '%s\n' "$_events" | awk -F'|' -v t="$_current_ts" -v h="$_current_hash" '$1 == t && $2 == h { n++ } END { print n + 0 }')
  printf '%s|%s|%s|%s\n' "$_boot" "$_current_ts" "$_current_hash" "$_current_occ" > "$_pending_mark".tmp 2>/dev/null && mv -f "$_pending_mark".tmp "$_pending_mark" 2>/dev/null || return 2

  [ "$_stored_boot" = "$_boot" ] || return 1
  [ -n "$_stored_ts" ] || return 1
  if awk -v a="$_current_ts" -v b="$_stored_ts" 'BEGIN { exit !(a > b) }' 2>/dev/null; then
    return 0
  fi
  if [ "$_current_ts" = "$_stored_ts" ] && [ "$_current_hash" != "$_stored_hash" ]; then
    return 0
  fi
  if [ "$_current_ts" = "$_stored_ts" ] && [ "$_current_hash" = "$_stored_hash" ] \
     && [ "$_current_occ" -gt "$_stored_occ" ] 2>/dev/null; then
    return 0
  fi
  return 1
}

apl_fault_mark_commit() {
  [ -f "$STATE/apl_dmesg_mark.pending" ] || return 0
  mv -f "$STATE/apl_dmesg_mark.pending" "$STATE/apl_dmesg_mark" 2>/dev/null
}

apl_fault_mark_discard() {
  rm -f "$STATE/apl_dmesg_mark.pending" "$STATE/apl_dmesg_mark.pending.tmp" 2>/dev/null
}

# 运行态：一行 12 个字段，read 读回（无 fork）
apl_state_load() {
  apl_prev_uon=0; apl_warm_start=0; apl_lock_until=0; apl_low_cnt=0
  apl_stable_cnt=0; apl_stab_ibat=0; apl_prev_ibat=0; apl_last_up=0; apl_thermal_prev=0; apl_last_tier=""; apl_last_seg=""; apl_lock_target_ma=0
  [ -f "$APL_STATE" ] || return 0
  IFS=' ' read -r apl_prev_uon apl_warm_start apl_lock_until apl_low_cnt \
                 _stored_stable_cnt apl_stab_ibat apl_prev_ibat apl_last_up apl_thermal_prev apl_last_tier apl_last_seg apl_lock_target_ma < "$APL_STATE" 2>/dev/null
  apl_stable_cnt=$_stored_stable_cnt
  case "$apl_prev_uon" in ''|*[!0-9]*) apl_prev_uon=0 ;; esac
  case "$apl_warm_start" in ''|*[!0-9]*) apl_warm_start=0 ;; esac
  case "$apl_lock_until" in ''|*[!0-9]*) apl_lock_until=0 ;; esac
  case "$apl_low_cnt" in ''|*[!0-9]*) apl_low_cnt=0 ;; esac
  case "$apl_stable_cnt" in ''|*[!0-9]*) apl_stable_cnt=0 ;; esac
  case "$apl_stab_ibat" in ''|*[!0-9]*) apl_stab_ibat=0 ;; esac
  case "$apl_prev_ibat" in ''|*[!0-9]*) apl_prev_ibat=0 ;; esac
  case "$apl_last_up" in ''|*[!0-9]*) apl_last_up=0 ;; esac
  case "$apl_thermal_prev" in ''|*[!0-9]*) apl_thermal_prev=0 ;; esac
  case "$apl_last_tier" in ''|default|unlimited|bypass|level_1|level_2|level_3|level_4|level_5) ;; *) apl_last_tier="" ;; esac
  case "$apl_last_seg" in ''|[0-9]) ;; *) apl_last_seg="" ;; esac
  case "$apl_lock_target_ma" in '') apl_lock_target_ma=0 ;; *[!0-9]*) apl_lock_target_ma=0; apl_last_seg="" ;; *)
    [ "${#apl_lock_target_ma}" -le 5 ] && [ "$apl_lock_target_ma" -le 20000 ] 2>/dev/null || apl_lock_target_ma=0 ;;
  esac
}

apl_state_save() {
  printf '%s %s %s %s %s %s %s %s %s %s %s %s\n' "$apl_prev_uon" "$apl_warm_start" "$apl_lock_until" \
    "$apl_low_cnt" "$apl_stable_cnt" "$apl_stab_ibat" "$apl_prev_ibat" "$apl_last_up" "$apl_thermal_prev" "${apl_last_tier:--}" "${apl_last_seg:--}" "$apl_lock_target_ma" \
    > "$APL_STATE.tmp" 2>/dev/null && mv -f "$APL_STATE.tmp" "$APL_STATE" 2>/dev/null
}

apl_tgt_write() {
  printf '%s' "$1" > "$APL_TGT.tmp" 2>/dev/null && mv -f "$APL_TGT.tmp" "$APL_TGT" 2>/dev/null
}

# 每拍调用一次；tick 间隔由 xjdaemon 的 POLL_INTERVAL 决定。
apl_tick() {
  APL_ADP_RESET=0
  apl_state_load
  if [ "$(cfg_get apl_enable 0)" != "1" ]; then
    rm -f "$APL_TGT" "$STATE/apl_urgent" 2>/dev/null
    return 0
  fi

  if [ "${USB_CONNECTED:-}" = 0 ] || [ "${IS_CHARGING:-0}" != 1 ]; then
    if [ "$(date +%s)" -lt "$apl_lock_until" ] && [ -f "$APL_TGT" ]; then
      _apl_saved_target=$(cat "$APL_TGT" 2>/dev/null)
      case "$_apl_saved_target" in ''|*[!0-9]*) ;; *) apl_lock_target_ma="$_apl_saved_target" ;; esac
    fi
    rm -f "$APL_TGT" "$STATE/apl_urgent" 2>/dev/null
    apl_prev_uon=0
    apl_state_save
    return 0
  fi

  _apl_dev=$(cfg_get dev_code "")
  [ -n "$_apl_dev" ] || _apl_dev=$(getprop ro.product.device 2>/dev/null)
  [ -n "$_apl_dev" ] || _apl_dev=unknown
  _apl_prof="$STATE/apl_profile.$_apl_dev.kv"
  _apl_now=$(date +%s)

  _apl_soc=$(apl_num "${BAT_CAP:-0}")
  _apl_mv=$(( $(apl_num "${BAT_VOLT:-0}") / 1000 ))
  # 电压读不到时用 4V 估算，避免后续「功率/电压」除零
  [ "$_apl_mv" -lt 1 ] && _apl_mv=4
  # current_now 充电时为负值：apl_num 不接受负号（会返回 0），先把符号去掉再送进去，
  # 否则 _apl_pw 恒为 0W，插枪 40s 后必被判成「功率塌陷」而降档锁 60s。
  _apl_ma=$(( $(apl_num "${BAT_CUR#-}") / 1000 ))
  _apl_pw=$(( _apl_mv * _apl_ma / 1000 ))
  _apl_tb=$(( $(apl_num "${BAT_TEMP:-0}") / 10 ))
  _apl_uon=$(apl_rd /sys/class/power_supply/usb/online)
  _apl_vterm=$(apl_vterm_mv)
  _apl_cap=$(apl_ceiling_ma)
  case "$_apl_cap" in ''|*[!0-9]*) _apl_cap=0 ;; esac
  if [ "$_apl_cap" -lt 300 ]; then
    rm -f "$APL_TGT" "$STATE/apl_urgent" 2>/dev/null
    return 1
  fi
  # 温度线：有档位温度上限 → 以其为降档线，低于（上限 − 滞回）才恢复上探；
  # 无档位线（unlimited/default/bypass）→ 退回 DTBO ffc_temp_high（上探 -8，降档 -3）。
  _apl_mode=$(cat "$CONFDIR/current_mode" 2>/dev/null)
  case "$apl_last_tier" in
    '') apl_thermal_prev=0; apl_last_tier=$_apl_mode ;;
    *)
      if [ "$apl_last_tier" != "$_apl_mode" ]; then
        apl_thermal_prev=0
        apl_last_tier=$_apl_mode
      fi ;;
  esac
  _apl_lt=""
  [ "$(json_get charge_gov true)" != false ] && _apl_lt=$(apl_level_temp_c "$_apl_mode")
  if [ -n "$_apl_lt" ]; then
    # 回落到上限-2℃ 以下才回升（死区由 APL_TEMP_HYST 定义）
    _apl_tup=$(( _apl_lt - APL_TEMP_HYST ))
  else
    _apl_fh=$(ffc_temp_high_c)
    _apl_tup=$(( _apl_fh - 8 )); [ "$_apl_tup" -lt 40 ] && _apl_tup=40
  fi
  # ---- 学习档案：适配器变更（去抖）/ 超过 7 天 → 作废重学 ----
  _apl_fp=$(apl_adp_fp)
  _apl_seen=$(apl_num "$(apl_prof_get seen)")
  _apl_why=$(apl_adp_check "$_apl_fp")
  APL_ADP_RESET=0
  [ "$_apl_why" = "适配器变更" ] && APL_ADP_RESET=1
  export APL_ADP_RESET
  [ "$_apl_seen" -gt 0 ] && [ $(( _apl_now - _apl_seen )) -gt 604800 ] && \
    _apl_why="${_apl_why:+$_apl_why;}档案>7天"
  if [ -n "$_apl_why" ]; then
    : > "$_apl_prof" 2>/dev/null
    apl_prof_set adp "$_apl_fp"
    apl_prof_set seen "$_apl_now"
    blog "APL 档案重置: $_apl_why"
    if [ "$_apl_now" -lt "$apl_lock_until" ]; then
      _apl_why=""
    fi
  elif [ "$_apl_seen" = "0" ] || [ $(( _apl_now - _apl_seen )) -gt 600 ]; then
    apl_prof_set seen "$_apl_now"
  fi
  case "$_apl_why" in *变更*|*">7天"*)
    apl_stable_cnt=0; apl_stab_ibat=0; apl_prev_ibat=0 ;;
  esac

  # ---- 让路：不写目标，power.sh 读不到文件时退回原有 inf 行为 ----
  _apl_let=""
  [ "$(cfg_get power_limit inf)" != "inf" ] && _apl_let="power_limit≠inf"
  [ "$_apl_uon" != "1" ] && _apl_let="未插枪"
  case "$IS_CHARGING" in 1) ;; *) [ -z "$_apl_let" ] && _apl_let="status=$BAT_STATUS" ;; esac
  [ "$_apl_mv" -ge $(( _apl_vterm - 30 )) ] && _apl_let="CV段($_apl_mv/$_apl_vterm)"
  # 高电量时驱动进入恒压/涓流，电流自然回落；不当作功率塌陷降档。
  _apl_cvsoc=$(apl_num "$(cfg_get apl_cv_soc 95)")
  [ "$_apl_cvsoc" -ge 50 ] || _apl_cvsoc=95
  [ -z "$_apl_let" ] && [ "$_apl_soc" -ge "$_apl_cvsoc" ] && _apl_let="高电量($_apl_soc%)"
  if [ -n "$_apl_let" ]; then
    rm -f "$APL_TGT" "$STATE/apl_urgent" 2>/dev/null
    apl_prev_uon="$_apl_uon"
    apl_state_save
    return 0
  fi

  # ---- 起始目标：当前 SOC 段优先，缺失时回退到低 SOC 邻段或保守下限 ----
  _apl_seg=$(( _apl_soc / 10 ))
  [ "$_apl_seg" -gt 9 ] && _apl_seg=9
  _apl_soc_seg=$_apl_seg
  _apl_best=$(apl_num "$(apl_prof_get "b$_apl_seg")")
  _apl_floor=$(( _apl_cap * 75 / 100 ))
  while [ "$_apl_best" -eq 0 ] && [ "$_apl_seg" -gt 0 ]; do
    _apl_seg=$(( _apl_seg - 1 ))
    _apl_best=$(apl_num "$(apl_prof_get "b$_apl_seg")")
  done
  _apl_tgt=$_apl_floor
  [ "$_apl_best" -gt "$_apl_floor" ] && [ "$_apl_best" -le "$_apl_cap" ] && _apl_tgt="$_apl_best"
  [ "$_apl_tgt" -lt "$_apl_floor" ] && _apl_tgt="$_apl_floor"
  _apl_prev=$(cat "$APL_TGT" 2>/dev/null)
  case "$_apl_prev" in ''|*[!0-9]*) _apl_prev="" ;; esac
  _apl_reselect=0
  if [ -n "$_apl_prev" ] && [ "$_apl_prev" -ge 300 ]; then
    if [ "$apl_last_seg" = "$_apl_soc_seg" ]; then
      _apl_tgt="$_apl_prev"
    else
      _apl_reselect=1
      blog "APL SOC 段来源未知或切换 ${apl_last_seg:-?}→${_apl_soc_seg}：重新采用当前段目标 ${_apl_tgt}mA"
    fi
  fi
  [ -n "$_apl_why" ] && _apl_tgt="$_apl_cap"
  [ "$_apl_tgt" -gt "$_apl_cap" ] && _apl_tgt="$_apl_cap"

  # ---- 插枪边沿：热身期先回上限，给不上会自动退让 ----
  if [ "$_apl_uon" = "1" ] && [ "$apl_prev_uon" != "1" ]; then
    apl_warm_start=$_apl_now
    _apl_tgt=$_apl_cap
    apl_low_cnt=0; apl_stable_cnt=0; apl_last_up=$_apl_now
    blog "APL 插枪：热身 ${APL_WARMUP}s，目标先置 ${_apl_cap}mA"
  fi
  if [ "$_apl_now" -lt "$apl_lock_until" ] && [ "$apl_lock_target_ma" -ge 300 ] && [ "$_apl_tgt" -gt "$apl_lock_target_ma" ]; then
    _apl_tgt="$apl_lock_target_ma"
  elif [ "$_apl_now" -lt "$apl_lock_until" ] && [ "$apl_lock_target_ma" -lt 300 ] && [ -n "$_apl_prev" ] && [ "$_apl_prev" -ge 300 ]; then
    apl_lock_target_ma="$_apl_prev"
    [ "$apl_lock_target_ma" -le "$_apl_cap" ] || apl_lock_target_ma="$_apl_cap"
    [ "$_apl_tgt" -le "$apl_lock_target_ma" ] || _apl_tgt="$apl_lock_target_ma"
  fi

  if [ "$_apl_now" -lt "$apl_lock_until" ] && [ -n "$_apl_prev" ] && [ "$_apl_prev" -ge 300 ] && [ "$_apl_tgt" -gt "$_apl_prev" ]; then
    _apl_tgt=$_apl_prev
  fi

  # ---- A 档：硬故障 ----
  _apl_hard_fault=0
  apl_hard_fault
  _apl_fault_rc=$?
  if [ "$_apl_fault_rc" = "0" ]; then
    _apl_hard_fault=1
    _apl_new=$(( _apl_ma * 80 / 100 ))
    _apl_fl=$(( _apl_cap * 50 / 100 ))
    [ "$_apl_tgt" -gt "$_apl_fl" ] && [ "$_apl_new" -lt "$_apl_fl" ] && _apl_new="$_apl_fl"
    [ "$_apl_new" -gt "$_apl_tgt" ] && _apl_new="$_apl_tgt"
    _apl_tgt="$_apl_new"
    blog "APL 硬故障：降 ${_apl_tgt}mA，至少锁 30s"
    # 硬故障要立刻退让：写 state/apl_urgent，power.sh 下次写电流节点时绕过 60 秒全局限流，
    #   否则「立即退让」会被拖到最多 60 秒后才生效，波浪图会持续一整轮。该标志是一次性的。
    [ "$apl_lock_until" -ge $(( _apl_now + 30 )) ] || apl_lock_until=$(( _apl_now + 30 ))
    apl_low_cnt=0; apl_stable_cnt=0; apl_last_up=$_apl_now
  fi

  # ---- B 档：功率塌陷（插枪热身期内不判塌陷，给驱动/协议协商完整爬升窗口）----
  _apl_grace=0
  [ "$apl_warm_start" -gt 0 ] && [ $(( _apl_now - apl_warm_start )) -lt "$APL_WARMUP" ] && _apl_grace=1
  _apl_eval_tgt=$_apl_tgt
  _apl_power_cap=$(apl_num "$(cat "$BT_STATE/power_target_ma" 2>/dev/null)")
  [ "$_apl_power_cap" -lt 300 ] || [ "$_apl_power_cap" -ge "$_apl_eval_tgt" ] || _apl_eval_tgt=$_apl_power_cap
  [ "$_apl_eval_tgt" -gt "$_apl_cap" ] && _apl_eval_tgt=$_apl_cap
  _apl_want=$(( _apl_eval_tgt * _apl_mv / 1000 ))
  if [ "$_apl_grace" = "0" ] && [ "$_apl_want" -gt 0 ] && [ "$_apl_pw" -lt $(( _apl_want * 55 / 100 )) ]; then
    apl_low_cnt=$(( apl_low_cnt + 1 ))
  else
    apl_low_cnt=0
  fi
  if [ "$apl_low_cnt" -ge 2 ]; then
    _apl_new=$(( _apl_ma * 105 / 100 ))
    _apl_fl=$(( _apl_cap * 50 / 100 ))
    [ "$_apl_new" -lt "$_apl_fl" ] && _apl_new="$_apl_fl"
    [ "$_apl_new" -gt "$_apl_cap" ] && _apl_new="$_apl_cap"
    if [ "$_apl_new" -lt "$_apl_tgt" ]; then
      _apl_tgt="$_apl_new"
      blog "APL 塌陷($(( _apl_pw / 1000 ))W < 目标$(( _apl_want / 1000 ))W)：降 ${_apl_tgt}mA，锁 60s"
      [ "$apl_lock_until" -ge $(( _apl_now + 60 )) ] || apl_lock_until=$(( _apl_now + 60 ))
      apl_stable_cnt=0; apl_last_up=$_apl_now
    fi
    apl_low_cnt=0
  fi

  _apl_locked=0
  [ "$_apl_now" -lt "$apl_lock_until" ] && _apl_locked=1

  apl_thermal_prev=0

  # 上探温度门限：有档位线时到上限为止；无档位线（无限制/系统默认）退回 DTBO 阈值
  _apl_up_ok=0
  if [ -n "$_apl_lt" ]; then
    [ "${BAT_TEMP:-0}" -le $((_apl_tup * 10)) ] && _apl_up_ok=1
  else
    [ "$_apl_tb" -lt "$_apl_tup" ] && _apl_up_ok=1
  fi
  if [ "$_apl_reselect" = "1" ] && [ -n "$_apl_prev" ] && [ "$_apl_tgt" -gt "$_apl_prev" ] \
     && { [ "$_apl_up_ok" != "1" ] || [ "$(cat "$BT_STATE/power_thermal_active" 2>/dev/null)" = "1" ]; }; then
    _apl_tgt="$_apl_prev"
  fi
  # ---- 稳定计数：实际功率达到目标的 88% ----
  if [ "$(cat "$BT_STATE/power_thermal_active" 2>/dev/null)" = "1" ]; then
    apl_stable_cnt=0
  elif [ "$_apl_want" -gt 0 ] && [ "$_apl_pw" -ge $(( _apl_want * 88 / 100 )) ]; then
    apl_stable_cnt=$(( apl_stable_cnt + 1 ))
  else
    apl_stable_cnt=0
  fi

  # ---- 上探：热身 +8%，稳定 ≥6 拍 +6%，否则 ≥9 拍 +3% ----
  if [ "$_apl_locked" = "0" ] && [ "$apl_thermal_prev" -eq 0 ] && [ "$_apl_up_ok" = "1" ] && [ "$_apl_tgt" -lt "$_apl_cap" ]; then
    _apl_step=0; _apl_need=0
    if [ "$apl_warm_start" -gt 0 ] && [ $(( _apl_now - apl_warm_start )) -lt "$APL_WARMUP" ]; then
      _apl_step=$(( _apl_tgt * 8 / 100 )); _apl_need=3
    elif [ "$apl_stable_cnt" -ge 9 ]; then
      _apl_step=$(( _apl_tgt * 3 / 100 )); _apl_need=9
    elif [ "$apl_stable_cnt" -ge 6 ]; then
      _apl_step=$(( _apl_tgt * 6 / 100 )); _apl_need=6
    fi
    [ "$_apl_step" -lt 200 ] && _apl_step=200
    if [ "$_apl_need" -gt 0 ] && [ "$apl_stable_cnt" -ge "$_apl_need" ]; then
      _apl_new=$(( _apl_tgt + _apl_step ))
      [ "$_apl_new" -gt "$_apl_cap" ] && _apl_new="$_apl_cap"
      if [ "$_apl_new" -gt "$_apl_tgt" ]; then
        _apl_tgt="$_apl_new"
        blog "APL 上探 +${_apl_step} → ${_apl_tgt}mA / 上限 ${_apl_cap}mA"
        apl_last_up=$_apl_now; apl_stable_cnt=0
      fi
    fi
  fi

  # ---- 学习落盘：实际电流连续 3 拍波动 <±5% 且 >2000mA，按 SOC 段记现实值，只增不减 ----
  _apl_ibl=$(( _apl_ma * 95 / 100 ))
  _apl_ibh=$(( _apl_ma * 105 / 100 ))
  if [ "$(cat "$BT_STATE/power_thermal_active" 2>/dev/null)" = "1" ]; then
    apl_stab_ibat=0
  elif [ "$apl_prev_ibat" -ge "$_apl_ibl" ] && [ "$apl_prev_ibat" -le "$_apl_ibh" ] && [ "$_apl_ma" -gt 2000 ]; then
    apl_stab_ibat=$(( apl_stab_ibat + 1 ))
  else
    apl_stab_ibat=0
  fi
  if [ "$(cat "$BT_STATE/power_thermal_active" 2>/dev/null)" != "1" ] && [ "$apl_stab_ibat" -ge 3 ] && [ "$_apl_ma" -gt 2000 ]; then
    _apl_seg=$(( _apl_soc / 10 ))
    [ "$_apl_seg" -gt 9 ] && _apl_seg=9
    _apl_real=$_apl_ma
    [ "$_apl_real" -gt "$_apl_cap" ] && _apl_real="$_apl_cap"
    _apl_old=$(apl_num "$(apl_prof_get "b$_apl_seg")")
    if [ "$_apl_old" -eq 0 ]; then
      apl_prof_set "b$_apl_seg" "$_apl_real"
    elif [ "$_apl_real" -gt "$_apl_old" ]; then
      apl_prof_set "b$_apl_seg" $(( (_apl_old * 3 + _apl_real * 7) / 10 ))
    fi
  fi

  # ---- 落盘 ----
  _apl_fl=$(( _apl_cap * 50 / 100 ))
  [ -n "$_apl_prev" ] && [ "$_apl_prev" -ge 300 ] && [ "$_apl_prev" -lt "$_apl_fl" ] && _apl_fl="$_apl_prev"
  [ "$_apl_locked" = "1" ] && _apl_fl="$_apl_tgt"
  [ "$_apl_hard_fault" = "1" ] && [ "$_apl_tgt" -lt "$_apl_fl" ] && _apl_fl="$_apl_tgt"
  # 有档位温度线时允许降到 5W（~1250mA），否则温度保护降不下去
  [ -n "$_apl_lt" ] && _apl_fl=300
  [ "$_apl_tgt" -lt "$_apl_fl" ] && _apl_tgt="$_apl_fl"
  [ "$_apl_tgt" -gt "$_apl_cap" ] && _apl_tgt="$_apl_cap"
  if [ "$_apl_now" -lt "$apl_lock_until" ]; then
    [ "$apl_lock_target_ma" -ge 300 ] || apl_lock_target_ma="$_apl_tgt"
    [ "$_apl_tgt" -ge "$apl_lock_target_ma" ] || apl_lock_target_ma="$_apl_tgt"
    [ "$apl_lock_target_ma" -le "$_apl_cap" ] || apl_lock_target_ma="$_apl_cap"
  else
    apl_lock_target_ma=0
  fi
  if [ -z "$_apl_lt" ] && { [ -z "$_apl_prev" ] || [ "$_apl_prev" -lt 300 ] || [ "$_apl_prev" -gt "$_apl_cap" ]; } \
     && { [ "$_apl_now" -ge "$apl_lock_until" ] || [ "$apl_lock_target_ma" -lt 300 ]; }; then
    [ "$_apl_tgt" -lt 2000 ] && _apl_tgt=2000
  fi
  [ "$_apl_tgt" -gt "$_apl_cap" ] && _apl_tgt="$_apl_cap"
  [ "$_apl_tgt" -lt 300 ] && _apl_tgt=300
  if [ "$_apl_now" -lt "$apl_lock_until" ]; then
    [ "$apl_lock_target_ma" -ge 300 ] || apl_lock_target_ma="$_apl_tgt"
    [ "$apl_lock_target_ma" -le "$_apl_cap" ] || apl_lock_target_ma="$_apl_cap"
  else
    apl_lock_target_ma=0
  fi
  if ! apl_tgt_write "$_apl_tgt"; then
    rm -f "$APL_TGT.tmp" "$STATE/apl_urgent" 2>/dev/null
    apl_fault_mark_discard
    return 1
  fi
  if [ "$_apl_hard_fault" = "1" ]; then
    printf '1' > "$STATE/apl_urgent.tmp" 2>/dev/null && mv -f "$STATE/apl_urgent.tmp" "$STATE/apl_urgent" 2>/dev/null || {
      rm -f "$STATE/apl_urgent.tmp" 2>/dev/null
      apl_fault_mark_discard
      return 1
    }
  fi
  apl_prev_uon="$_apl_uon"
  apl_prev_ibat="$_apl_ma"
  apl_last_seg="$_apl_soc_seg"
  if ! apl_state_save; then
    apl_fault_mark_discard
    return 1
  fi
  apl_fault_mark_commit || return 1
}

# 状态输出（xjctl 用）
apl_status() {
  _d=$(cfg_get dev_code "")
  [ -n "$_d" ] || _d=unknown
  echo "apl_enable=$(cfg_get apl_enable 0)"
  echo "目标=$(cat "$APL_TGT" 2>/dev/null) mA 上限=$(apl_ceiling_ma) mA"
  echo "档案=$STATE/apl_profile.$_d.kv"
  [ -f "$STATE/apl_profile.$_d.kv" ] && cat "$STATE/apl_profile.$_d.kv"
}
