#!/system/bin/sh

TC_MD5_BLANK=de59942d3dffc090f0dae74dfc4d47ce
TC_MD5_BYPASS_0=006bb13431c52592192e710e46e76879
TC_MD5_BYPASS_1=959b4f8711503653abea8a019936ab2c
TC_MD5_MAP=43b4b914ef6b45119bbfe2030e4025a7

tc_uint() {
    case "$1" in
        ''|*[!0-9]*) return 1 ;;
    esac
    return 0
}

tc_int() {
    local v
    if tc_uint "$1"; then
        v="$1"
        while [ "${#v}" -gt 1 ] && [ "${v#0}" != "$v" ]; do
            v="${v#0}"
        done
        printf '%s' "$v"
    else
        printf '%s' "$2"
    fi
}

tc_now() {
    date +%s 2>/dev/null
}

tc_json_get() {
    [ -s "$1" ] || return 0
    awk -v k="$2" '
        {
            if (match($0, "\"" k "\"[ \t]*:[ \t]*")) {
                v = substr($0, RSTART + RLENGTH)
                sub(/[ \t]*[,]?[ \t]*$/, "", v)
                if (v ~ /^"/) { sub(/^"/, "", v); sub(/".*$/, "", v) }
                else { sub(/[ \t].*/, "", v) }
                print v
                exit
            }
        }' "$1" 2>/dev/null
}

tc_settings_get() {
    local v
    v=$(tc_json_get "${SETTINGS_FILE:-$CONFDIR/settings.json}" "$1")
    if [ -n "$v" ]; then
        printf '%s' "$v"
    else
        printf '%s' "$2"
    fi
}

tc_settings_valid() {
    awk '
        function valid_string(s, i, c, e) {
            if (substr(s,1,1)!="\"" || substr(s,length(s),1)!="\"") return 0
            for (i=2; i<length(s); i++) {
                c=substr(s,i,1)
                if (c=="\"") return 0
                if (c=="\\") {
                    i++; e=substr(s,i,1)
                    if (e=="u") {
                        if (i+4>=length(s) || substr(s,i+1,4) !~ /^[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f]$/) return 0
                        i+=4
                    } else if (e != "\"" && e != "\\" && e != "/" && e !~ /^[bfnrt]$/) return 0
                }
            }
            return 1
        }
        BEGIN {
            keys="schema enabled default_mode charge_mode charge_level sleep_level time_start time_end time_level game_mode game_level game_apps game_fps game_bypass bypass_temp_on bypass_temp_off bypass_level bypass_current hyperos4 power_on power_mode power_custom_w"
            split(keys, required, " ")
            for (i in required) seen_required[required[i]]=0
        }
        {
            line=$0
            sub(/^[ \t]+/, "", line)
            sub(/[ \t\r]+$/, "", line)
            if (NR==1) { if (line!="{") exit 1; next }
            if (closed) exit 1
            if (line=="}") { closed=1; next }
            if (line=="") exit 1
            comma=(line ~ /,$/)
            if (comma) sub(/,$/, "", line)
            if (NR>2 && !previous_comma) exit 1
            colon=index(line, ":")
            if (!colon) exit 1
            key=substr(line,1,colon-1); value=substr(line,colon+1)
            gsub(/^[ \t]+|[ \t]+$/, "", key)
            gsub(/^[ \t]+|[ \t]+$/, "", value)
            if (key !~ /^"[a-z0-9_]+"$/) exit 1
            sub(/^"/, "", key); sub(/"$/, "", key)
            if (!(key in seen_required) || seen[key]++) exit 1
            seen_required[key]=1
            if (key ~ /^(enabled|charge_mode|game_mode|game_bypass|hyperos4|power_on)$/) { if (value!="true" && value!="false") exit 1 }
            else if (key ~ /^(schema|time_start|time_end|game_fps|bypass_temp_on|bypass_temp_off|bypass_level|bypass_current|power_custom_w)$/) { if (value !~ /^-?(0|[1-9][0-9]*)$/) exit 1 }
            else if (!valid_string(value)) exit 1
            previous_comma=comma
        }
        END {
            if (!closed || previous_comma) exit 1
            for (key in seen_required) if (!seen_required[key]) exit 1
        }
    ' "$1" >/dev/null 2>&1
}

tc_profile_get() {
    local v=""
    [ -f "$PROFILE_FILE" ] && v=$(grep -E "^[[:space:]]*$1[[:space:]]*=" "$PROFILE_FILE" 2>/dev/null | tail -1 | sed 's/^[^=]*=//; s/[[:space:]]*$//')
    if [ -n "$v" ]; then
        printf '%s' "$v"
    else
        printf '%s' "$2"
    fi
}

tc_valid_mode() {
    case "$1" in
        default|unlimited|level_1|level_2|level_3|level_4|level_5) return 0 ;;
    esac
    return 1
}

tc_mode_label() {
    case "$1" in
        default)   printf '系统默认' ;;
        unlimited) printf '无限制' ;;
        level_1)   printf '一档' ;;
        level_2)   printf '二档' ;;
        level_3)   printf '三档' ;;
        level_4)   printf '四档' ;;
        level_5)   printf '五档' ;;
        bypass)    printf '旁路供电' ;;
        off)       printf '已关闭' ;;
        disabled)  printf '已禁用' ;;
        *)         if [ -n "$1" ]; then printf '%s' "$1"; else printf '系统默认'; fi ;;
    esac
}

tc_md5() {
    md5sum "$1" 2>/dev/null | cut -d' ' -f1
}

tc_json_escape() {
    printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

tc_is_payload() {
    local f="$1" mod="$2" h p
    h=$(tc_md5 "$f")
    [ -n "$h" ] || return 1
    case "$h" in
        "$TC_MD5_BLANK"|"$TC_MD5_BYPASS_0"|"$TC_MD5_BYPASS_1"|"$TC_MD5_MAP") return 0 ;;
    esac
    for p in "$mod"/assets/thermal/*/thermal-scene.conf "$mod"/assets/thermal/t_blank "$mod"/assets/thermal/t_bypass_0 "$mod"/assets/thermal/t_bypass_1 "$mod"/assets/thermal/t_map; do
        [ -f "$p" ] || continue
        [ "$h" = "$(tc_md5 "$p")" ] && return 0
    done
    return 1
}

tc_backup_valid() {
    [ -f "$1/.done" ] || return 1
    [ -n "$(ls -A "$1" 2>/dev/null | grep -v '^\.done$')" ] || return 1
    return 0
}

tc_copy_tree() {
    [ -d "$1" ] || return 1
    mkdir -p "$2" 2>/dev/null
    cp -a "$1/." "$2/" 2>/dev/null
}

tc_log() {
    local lf="$1" sz
    shift
    [ -n "$lf" ] || return 0
    case "$lf" in
        */*) mkdir -p "${lf%/*}" 2>/dev/null ;;
    esac
    printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$lf" 2>/dev/null
    sz=$(wc -c < "$lf" 2>/dev/null || printf '0')
    if tc_uint "$sz" && [ "$sz" -gt 262144 ]; then
        tail -n 400 "$lf" > "$lf.tmp" 2>/dev/null && mv -f "$lf.tmp" "$lf" 2>/dev/null
    fi
}

tc_set_desc() {
    local prop="$1" desc="$2" cur tmp lock i=0
    [ -f "$prop" ] && [ -w "$prop" ] || return 1
    cur=$(grep '^description=' "$prop" 2>/dev/null | sed 's/^description=//')
    [ "$cur" = "$desc" ] && return 0
    lock="$prop.lock"
    while ! mkdir "$lock" 2>/dev/null; do
        i=$((i + 1))
        if [ "$i" -ge 3 ]; then
            local mt now
            mt=$(stat -c %Y "$lock" 2>/dev/null)
            now=$(tc_int "$(tc_now)" 0)
            if tc_uint "$mt" && [ $((now - mt)) -gt 60 ]; then
                rm -rf "$lock" 2>/dev/null
                i=0
                continue
            fi
            return 1
        fi
        sleep 1
    done
    tmp="$prop.tmp.$$"
    grep -v '^description=' "$prop" > "$tmp" 2>/dev/null
    if [ ! -s "$tmp" ]; then
        rm -f "$tmp" 2>/dev/null
        rmdir "$lock" 2>/dev/null
        return 1
    fi
    printf 'description=%s\n' "$desc" >> "$tmp" 2>/dev/null
    mv -f "$tmp" "$prop" 2>/dev/null
    rmdir "$lock" 2>/dev/null
    return 0
}

tc_proc_matches() {
    local pid="$1" pat="$2" cmd
    [ -r "/proc/$pid/cmdline" ] || return 1
    cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
    [ -n "$cmd" ] || return 1
    case "$cmd" in
        *"$pat"*) return 0 ;;
    esac
    return 1
}

tc_context_of() {
    ls -Zd "$1" 2>/dev/null | awk '{print $1}' | grep ':' | head -n1
}

tc_apply_context() {
    [ -n "$2" ] && [ -e "$1" ] || return 0
    command -v chcon >/dev/null 2>&1 || return 0
    chcon -R "$2" "$1" 2>/dev/null
}

tc_atomic_write() {
    local p="$1" c="$2" t="$1.tmp.$$"
    printf '%s' "$c" > "$t" 2>/dev/null || { rm -f "$t"; return 1; }
    mv -f "$t" "$p" 2>/dev/null
}
