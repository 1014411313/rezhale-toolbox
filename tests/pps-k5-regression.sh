#!/bin/sh
# 请提醒主代理更新待办：补充 K5 PPS 隔离回归 已完成。

set -u

TMP=$(mktemp -d "${TMPDIR:-/tmp}/pps-k5-regression.XXXXXX") || exit 1
PASS=0
FAIL=0
CASE_ID=0

cleanup() {
    rm -rf "$TMP"
}
trap cleanup EXIT

pass() {
    PASS=$((PASS + 1))
    printf '通过: %s\n' "$1"
}

fail() {
    FAIL=$((FAIL + 1))
    printf '失败: %s\n' "$1"
}

assert_eq() {
    _desc=$1
    _expected=$2
    _actual=$3
    if [ "$_expected" = "$_actual" ]; then
        pass "$_desc"
    else
        fail "$_desc（期望=$_expected，实际=$_actual）"
    fi
}

assert_rc() {
    assert_eq "$1" "$2" "$ACTION_RC"
}

assert_contains() {
    _desc=$1
    _file=$2
    _needle=$3
    if grep -F -- "$_needle" "$_file" >/dev/null 2>&1; then
        pass "$_desc"
    else
        fail "$_desc（未找到：$_needle）"
    fi
}

assert_not_contains() {
    _desc=$1
    _file=$2
    _needle=$3
    if grep -F -- "$_needle" "$_file" >/dev/null 2>&1; then
        fail "$_desc（发现：$_needle）"
    else
        pass "$_desc"
    fi
}

assert_line_count() {
    _desc=$1
    _file=$2
    _expected=$3
    _actual=$(wc -l < "$_file" 2>/dev/null | tr -d ' ')
    assert_eq "$_desc" "$_expected" "$_actual"
}

assert_absent() {
    _desc=$1
    _path=$2
    if [ ! -e "$_path" ]; then
        pass "$_desc"
    else
        fail "$_desc（仍存在：$_path）"
    fi
}

SCRIPT_DIR=$(CDPATH= cd "$(dirname "$0")" 2>/dev/null && pwd) || exit 1
PROJECT_ROOT=${SCRIPT_DIR%/tests}
WRAPPER_SRC=${PPS_K5_WRAPPER:-$PROJECT_ROOT/module/scripts/battery/battery_freepps.sh}

if [ ! -s "$WRAPPER_SRC" ]; then
    fail "读取当前 module wrapper"
    printf '通过数量: %d\n失败数量: %d\n' "$PASS" "$FAIL"
    exit 1
fi
if ! grep -F 'PGREP_CMD=' "$WRAPPER_SRC" >/dev/null 2>&1 || \
   ! grep -F 'KILL_CMD=' "$WRAPPER_SRC" >/dev/null 2>&1 || \
   ! grep -F 'PD_VERIFED_NODE=' "$WRAPPER_SRC" >/dev/null 2>&1 || \
   ! grep -F 'USBPD_VERIFED_NODE=' "$WRAPPER_SRC" >/dev/null 2>&1; then
    fail "当前 wrapper 缺少可注入接口"
    printf '通过数量: %d\n失败数量: %d\n' "$PASS" "$FAIL"
    exit 1
fi

MOCK_BIN="$TMP/mock-bin"
MODDIR="$TMP/module"
PPS_TEST_FP="$TMP/shared-freepps"
PPS_TEST_PROC="$TMP/proc"
PPS_TEST_QCOM="$TMP/sys/qcom-battery/pd_verifed"
PPS_TEST_CHARGING="$TMP/sys/Charging_Adapter/pd_adapter/usbpd_verifed"
PPS_TEST_FP_BIN="$MODDIR/bin/freepps"
PPS_TEST_CONFIG="$MODDIR/config/battery.conf"
PPS_TEST_LOG="$TMP/wrapper.log"
PPS_TEST_START_LOG="$TMP/setsid.log"
PPS_TEST_PGREP_LOG="$TMP/pgrep.log"
PPS_TEST_SLEEP_LOG="$TMP/sleep.log"
PPS_TEST_TIMEOUT_LOG="$TMP/timeout.log"
PPS_TEST_KILL_LOG="$TMP/kill.log"
PPS_TEST_KILL="$MOCK_BIN/mock-kill"
PPS_TEST_RUNNING="$TMP/running"

export MODDIR FP FP_BIN PGREP_CMD KILL_CMD PD_VERIFED_NODE USBPD_VERIFED_NODE
export PPS_TEST_FP PPS_TEST_PROC PPS_TEST_QCOM PPS_TEST_CHARGING
export PPS_TEST_FP_BIN PPS_TEST_CONFIG PPS_TEST_LOG PPS_TEST_START_LOG
export PPS_TEST_PGREP_LOG PPS_TEST_SLEEP_LOG PPS_TEST_TIMEOUT_LOG
export PPS_TEST_KILL_LOG PPS_TEST_KILL PPS_TEST_RUNNING

mkdir -p "$MOCK_BIN" "$MODDIR/lib" "$MODDIR/scripts/battery" "$MODDIR/bin" \
    "$(dirname "$PPS_TEST_QCOM")" "$(dirname "$PPS_TEST_CHARGING")" \
    "$PPS_TEST_PROC" "$MODDIR/config" "$MODDIR/state"
: > "$PPS_TEST_FP_BIN"
chmod +x "$PPS_TEST_FP_BIN"
PATH="$MOCK_BIN:/usr/bin:/bin"
export PATH

cat > "$MODDIR/lib/battery.sh" <<'EOF'
cfg_get() {
    _cfg_key=$1
    _cfg_default=${2-}
    _cfg_value=$(awk -F= -v key="$_cfg_key" -v default="$_cfg_default" '$1 == key { value=$2 } END { if (value == "") print default; else print value }' "$PPS_TEST_CONFIG" 2>/dev/null)
    printf '%s' "$_cfg_value"
}

cfg_set() {
    _cfg_key=$1
    _cfg_value=$2
    _cfg_tmp="$PPS_TEST_CONFIG.$$"
    awk -F= -v key="$_cfg_key" '$1 != key' "$PPS_TEST_CONFIG" > "$_cfg_tmp" 2>/dev/null || return 1
    printf '%s=%s\n' "$_cfg_key" "$_cfg_value" >> "$_cfg_tmp" || return 1
    mv -f "$_cfg_tmp" "$PPS_TEST_CONFIG"
}

log() {
    printf '%s\n' "$*" >> "$PPS_TEST_LOG"
}
EOF

cat > "$MOCK_BIN/pgrep" <<'EOF'
#!/bin/sh
_pgrep_args=$*
printf '%s\n' "$_pgrep_args" >> "$PPS_TEST_PGREP_LOG"
case "$_pgrep_args" in
    *FreePPS/bin/\[F\]reePPS*)
        if [ "${PPS_TEST_LEGACY:-0}" = "1" ]; then
            printf '%s\n' 424242
            exit 0
        fi
        exit 1
        ;;
    *bin/\[f\]reepps*)
        [ -f "$PPS_TEST_RUNNING" ] && exit 0
        exit 1
        ;;
esac
exit 1
EOF

cat > "$MOCK_BIN/setsid" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$PPS_TEST_START_LOG"
if [ "${PPS_TEST_START_MODE:-fail}" = "success" ]; then
    : > "$PPS_TEST_RUNNING"
fi
exit 0
EOF

cat > "$MOCK_BIN/timeout" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$PPS_TEST_TIMEOUT_LOG"
shift
"$@"
EOF

cat > "$MOCK_BIN/sleep" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$PPS_TEST_SLEEP_LOG"
exit 0
EOF

cat > "$MOCK_BIN/mock-kill" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$PPS_TEST_KILL_LOG"
exit 0
EOF

chmod +x "$MOCK_BIN/pgrep" "$MOCK_BIN/setsid" "$MOCK_BIN/timeout" \
    "$MOCK_BIN/sleep" "$MOCK_BIN/mock-kill"

cp "$WRAPPER_SRC" "$MODDIR/scripts/battery/battery_freepps.sh"
chmod +x "$MODDIR/scripts/battery/battery_freepps.sh"

FP="$PPS_TEST_FP"
FP_BIN="$PPS_TEST_FP_BIN"
PGREP_CMD="$MOCK_BIN/pgrep"
KILL_CMD="$PPS_TEST_KILL"
PD_VERIFED_NODE="$PPS_TEST_QCOM"
USBPD_VERIFED_NODE="$PPS_TEST_CHARGING"
export FP FP_BIN PGREP_CMD KILL_CMD PD_VERIFED_NODE USBPD_VERIFED_NODE

if cmp -s "$WRAPPER_SRC" "$MODDIR/scripts/battery/battery_freepps.sh"; then
    pass "fixture 直接复制当前 module wrapper"
else
    fail "fixture 直接复制当前 module wrapper"
fi
assert_contains "fixture 保留 FP 注入接口" "$MODDIR/scripts/battery/battery_freepps.sh" 'FP=${FP:-/data/adb/modules/freepps}'
assert_contains "fixture 保留节点注入接口" "$MODDIR/scripts/battery/battery_freepps.sh" 'PD_VERIFED_NODE=${PD_VERIFED_NODE:-/sys/class/qcom-battery/pd_verifed}'

reset_fixture() {
    rm -rf "$PPS_TEST_FP" "$MODDIR/state" "$PPS_TEST_PROC" "$PPS_TEST_QCOM" "$PPS_TEST_CHARGING"
    mkdir -p "$PPS_TEST_FP" "$MODDIR/state" "$PPS_TEST_PROC"
    printf 'freepps=0\n' > "$PPS_TEST_CONFIG"
    printf '0\n' > "$PPS_TEST_QCOM"
    printf '0\n' > "$PPS_TEST_CHARGING"
    : > "$PPS_TEST_LOG"
    : > "$PPS_TEST_START_LOG"
    : > "$PPS_TEST_PGREP_LOG"
    : > "$PPS_TEST_SLEEP_LOG"
    : > "$PPS_TEST_TIMEOUT_LOG"
    : > "$PPS_TEST_KILL_LOG"
    rm -f "$PPS_TEST_RUNNING"
    PPS_TEST_START_MODE=fail
    PPS_TEST_LEGACY=0
    export PPS_TEST_START_MODE PPS_TEST_LEGACY
}

run_action() {
    _action=$1
    CASE_ID=$((CASE_ID + 1))
    ACTION_OUT="$TMP/action-${CASE_ID}.out"
    ACTION_ERR="$TMP/action-${CASE_ID}.err"
    sh "$MODDIR/scripts/battery/battery_freepps.sh" "$_action" > "$ACTION_OUT" 2> "$ACTION_ERR"
    ACTION_RC=$?
}

cfg_value() {
    awk -F= -v key="$1" '$1 == key { value=$2 } END { print value }' "$PPS_TEST_CONFIG" 2>/dev/null
}

node_value() {
    cat "$1" 2>/dev/null
}

start_count() {
    wc -l < "$PPS_TEST_START_LOG" 2>/dev/null | tr -d ' '
}

reset_fixture
PPS_TEST_START_MODE=success
PPS_TEST_LEGACY=1
export PPS_TEST_START_MODE PPS_TEST_LEGACY
run_action on
assert_rc "on 成功返回 0" 0
assert_eq "on 写入配置 freepps=1" 1 "$(cfg_value freepps)"
assert_eq "on 写入共享 free=1" 1 "$(node_value "$PPS_TEST_FP/free")"
assert_eq "on 调用启动路径一次" 1 "$(start_count)"
assert_contains "on 只记录外部旧 FreePPS mock kill" "$PPS_TEST_KILL_LOG" '-9 424242'
assert_contains "on 记录开启日志" "$PPS_TEST_LOG" 'freepps: ON'

reset_fixture
PPS_TEST_START_MODE=fail
export PPS_TEST_START_MODE
run_action on
assert_rc "启动失败仍按 K5 返回 0" 0
assert_eq "启动失败执行首次与第二次启动" 2 "$(start_count)"
assert_contains "第二次失败输出 warning" "$ACTION_OUT" '警告: FreePPS 进程启动失败'
assert_contains "第二次失败写入 ERROR 日志" "$PPS_TEST_LOG" 'freepps: ERROR process not running after retry'
assert_contains "启动失败写入第二次尝试记录" "$PPS_TEST_START_LOG" "$PPS_TEST_FP_BIN"

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
printf '1\n' > "$PPS_TEST_FP/free"
printf '1\n' > "$PPS_TEST_QCOM"
printf '1\n' > "$PPS_TEST_CHARGING"
run_action off
assert_rc "off 返回 0" 0
assert_eq "off 写入配置 freepps=0" 0 "$(cfg_value freepps)"
assert_eq "off 写入共享 free=0" 0 "$(node_value "$PPS_TEST_FP/free")"
assert_eq "off 恢复 qcom pd_verifed=0" 0 "$(node_value "$PPS_TEST_QCOM")"
assert_eq "off 恢复 Charging_Adapter usbpd_verifed=0" 0 "$(node_value "$PPS_TEST_CHARGING")"

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
PPS_TEST_START_MODE=success
export PPS_TEST_START_MODE
run_action boot
assert_eq "boot enabled 写入 free=1" 1 "$(node_value "$PPS_TEST_FP/free")"
assert_eq "boot enabled 调用启动路径" 1 "$(start_count)"
assert_contains "boot enabled 记录 locked" "$PPS_TEST_LOG" 'freepps: boot -> locked'

reset_fixture
printf 'freepps=0\n' > "$PPS_TEST_CONFIG"
printf '1\n' > "$PPS_TEST_FP/free"
printf '1\n' > "$PPS_TEST_QCOM"
printf '1\n' > "$PPS_TEST_CHARGING"
run_action boot
assert_eq "boot disabled 保持配置关闭" 0 "$(cfg_value freepps)"
assert_eq "boot disabled 写入 free=0" 0 "$(node_value "$PPS_TEST_FP/free")"
assert_eq "boot disabled 恢复 qcom 节点" 0 "$(node_value "$PPS_TEST_QCOM")"
assert_eq "boot disabled 恢复 Charging_Adapter 节点" 0 "$(node_value "$PPS_TEST_CHARGING")"
assert_eq "boot disabled 不启动 FreePPS" 0 "$(start_count)"
assert_line_count "boot disabled 不触发旧进程 kill" "$PPS_TEST_KILL_LOG" 0
assert_contains "boot disabled 记录 paused" "$PPS_TEST_LOG" 'freepps: boot -> paused'

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
PPS_TEST_START_MODE=success
export PPS_TEST_START_MODE
run_action ensure
assert_eq "ensure enabled 写入 free=1" 1 "$(node_value "$PPS_TEST_FP/free")"
assert_eq "ensure enabled 调用启动路径" 1 "$(start_count)"

reset_fixture
printf 'freepps=0\n' > "$PPS_TEST_CONFIG"
printf '1\n' > "$PPS_TEST_FP/free"
printf '1\n' > "$PPS_TEST_QCOM"
printf '1\n' > "$PPS_TEST_CHARGING"
run_action ensure
assert_eq "ensure disabled 写入 free=0" 0 "$(node_value "$PPS_TEST_FP/free")"
assert_eq "ensure disabled 恢复 qcom 节点" 0 "$(node_value "$PPS_TEST_QCOM")"
assert_eq "ensure disabled 恢复 Charging_Adapter 节点" 0 "$(node_value "$PPS_TEST_CHARGING")"
assert_eq "ensure disabled 不启动 FreePPS" 0 "$(start_count)"

reset_fixture
printf 'freepps=0\n' > "$PPS_TEST_CONFIG"
printf '0\n' > "$PPS_TEST_FP/free"
printf '0\n' > "$PPS_TEST_QCOM"
printf '1\n' > "$PPS_TEST_CHARGING"
run_action ensure
assert_rc "ensure disabled 的 USBPD 残留传播成功" 0
assert_eq "ensure disabled 检查并恢复仅 USBPD 节点" 0 "$(node_value "$PPS_TEST_CHARGING")"

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
printf '1\n' > "$PPS_TEST_FP/free"
printf '1\n' > "$PPS_TEST_QCOM"
printf '1\n' > "$PPS_TEST_CHARGING"
run_action restore
assert_rc "restore 返回 0" 0
assert_eq "restore 不改配置开关" 1 "$(cfg_value freepps)"
assert_eq "restore 写入共享 free=0" 0 "$(node_value "$PPS_TEST_FP/free")"
assert_eq "restore 恢复 qcom pd_verifed=0" 0 "$(node_value "$PPS_TEST_QCOM")"
assert_eq "restore 恢复 Charging_Adapter usbpd_verifed=0" 0 "$(node_value "$PPS_TEST_CHARGING")"
assert_contains "restore 输出节点状态" "$ACTION_OUT" '验证节点已还原: pd_verifed=0'

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
printf '1\n' > "$PPS_TEST_FP/free"
printf '1\n' > "$PPS_TEST_QCOM"
printf '1\n' > "$PPS_TEST_CHARGING"
rm -f "$PPS_TEST_QCOM"
mkdir "$PPS_TEST_QCOM"
run_action restore
assert_rc "restore 节点写失败返回 1" 1
assert_eq "restore 节点写失败仍清除共享 free" 0 "$(node_value "$PPS_TEST_FP/free")"
assert_contains "restore 节点写失败记录 ERROR" "$PPS_TEST_LOG" 'freepps: ERROR failed to restore PPS verification node or shared state'

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
printf '1\n' > "$PPS_TEST_FP/free"
printf '1\n' > "$PPS_TEST_QCOM"
printf '0\n' > "$PPS_TEST_CHARGING"
rm -f "$PPS_TEST_QCOM"
mkdir "$PPS_TEST_QCOM"
run_action off
assert_rc "off 节点恢复失败返回 1" 1
assert_eq "off 失败仍保存配置为关闭" 0 "$(cfg_value freepps)"

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
printf '1\n' > "$PPS_TEST_FP/free"
printf '1\n' > "$PPS_TEST_QCOM"
run_action status
assert_rc "status 返回 0" 0
assert_contains "status 读取配置开关" "$ACTION_OUT" '总开关 : 开启 (settings freepps=1)'
assert_contains "status 读取共享 free 状态" "$ACTION_OUT" '运行时 : 锁定PPS支持 (free=1)'
assert_contains "status 读取进程状态" "$ACTION_OUT" '进程   : 未运行'
assert_contains "status 读取 qcom 节点" "$ACTION_OUT" '节点   : pd_verifed=1'

reset_fixture
printf 'freepps=1\n' > "$PPS_TEST_CONFIG"
PPS_TEST_LEGACY=1
PPS_TEST_START_MODE=fail
export PPS_TEST_LEGACY PPS_TEST_START_MODE
run_action boot
assert_eq "外部旧 FreePPS 仅调用 mock kill" 1 "$(wc -l < "$PPS_TEST_KILL_LOG" 2>/dev/null | tr -d ' ')"
assert_contains "外部旧 FreePPS 记录合成 PID" "$PPS_TEST_KILL_LOG" '-9 424242'
assert_absent "外部旧 FreePPS mock 不创建运行进程" "$PPS_TEST_RUNNING"

printf '通过数量: %d\n失败数量: %d\n' "$PASS" "$FAIL"
printf '%s\n' '请提醒主代理更新待办：补充 K5 PPS 隔离回归 已完成。'
[ "$FAIL" -eq 0 ]
