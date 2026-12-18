#!/usr/bin/env python3
import ast
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "dist/HyperOS_XJ_New"
PACKAGE_SH = (ROOT / "scripts/package_module.sh").read_text(encoding="utf-8")
PACKAGE_PS1 = (ROOT / "scripts/package_module.ps1").read_text(encoding="utf-8")
CUSTOMIZE = (MODULE / "customize.sh").read_text(encoding="utf-8")
SERVICE = (MODULE / "service.sh").read_text(encoding="utf-8")
UNINSTALL = (MODULE / "uninstall.sh").read_text(encoding="utf-8")
RESULTS = []
RESTORED = ('背屏叠加/时钟', 'BAA挂载与PSS', 'smart_fv与循环计数', '充电节点', '禁用引擎', '温控默认', '公版PPS验证节点')


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run_shell(path, env, prefix=""):
    result = subprocess.run(["sh", "-c", prefix + '\n. "$0"', str(path)],
                            env={**os.environ, **env}, capture_output=True, text=True, timeout=15)
    return result


def write(path, text, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def function(text, name):
    start = text.index(name + "() {")
    end = text.index("\n}\n", start) + 3
    return text[start:end]


LEGACY_BATTERY = '\n'.join(function((ROOT / 'engine/lib/battery.sh').read_text(encoding='utf-8'), name)
                           for name in ('baa_umount', 'chg_cutoff_set', 'fg_hard_restore'))
PATCH_EXPRESSIONS = ('${recorded%%|*}', '${recorded#*|}', '${target%%|*}', '${spec%%|*}',
                     '${spec#*|}', '${record%%|*}', '${record#*|}')


def escaped_legacy(text):
    for expression in PATCH_EXPRESSIONS:
        text = text.replace(expression, expression.replace('|', '\\|'))
    return text


def tuple_value(variable):
    match = re.search(rf"^{variable} = (\((?:[^()]|\n)*?\))", PACKAGE_SH, re.M)
    require(match is not None, f"缺少打包清单 {variable}")
    return ast.literal_eval(match.group(1))


def rewritten(text, root):
    for original in ('/data/adb', '/data/local/tmp', '/storage/emulated/0', '/sdcard', '/proc'):
        text = text.replace(original, str(root / original.lstrip('/')))
    return text


def events(root):
    path = root / 'events'
    return path.read_text().splitlines() if path.exists() else []


PREFIX = '''
ui_print() { :; }
pm() { return 1; }
dumpsys() { :; }
getprop() { printf '1\\n'; }
sleep() { :; }
kill() { echo "unexpected-kill" >> "$EVENTS"; return 99; }
set_perm_recursive() {
    find "$1" -type d -exec chmod "$4" {} + || return 1
    find "$1" -type f -exec chmod "$5" {} + || return 1
}
set_perm() { chmod "$4" "$1"; }
'''


def installer_fixture(root, kind='legacy', failure='', results=True):
    module = root / 'new-module'
    old_id = 'HyperOS_XJ' if kind.endswith('-id') or kind == 'legacy-data' else 'rezhale_toolbox'
    old = root / 'data/adb/HyperOS_XJ' if kind == 'legacy-data' else root / 'data/adb/modules' / old_id
    data = root / 'data/adb/rezhale_toolbox'
    for namespace in ('self', '1'):
        write(root / 'proc' / namespace / 'mountinfo', '1 0 0:1 / / rw - tmpfs tmpfs rw\n')
    module.mkdir()
    write(module / 'module.prop', 'id=rezhale_toolbox\nversion=3.1.94\nversionCode=404\n')
    write(module / 'default_settings.json', '{}\n')
    for name in ('config/settings.json', 'state/old-state', 'log/old.log', 'battery/settings.conf', 'backup/old-backup'):
        write(data / name, 'OLD\n')
    write(root / 'sdcard/Download/user-file', 'KEEP\n')
    write(root / 'app-private/user-file', 'KEEP\n')
    write(module / 'core/config/battery.conf', 'unlock=1\ncycle_fake=\n')
    write(module / 'core/init.sh', 'echo new-init >> "$EVENTS"\nexit ' + ('9' if failure == 'init' else '0') + '\n')
    for name in ('core/service.sh', 'core/stop.sh', 'core/scripts/thermal_core.sh', 'core/scripts/battery/battery_baa.sh', 'core/bin/freepps', 'engine/boot.sh'):
        write(module / name, 'exit 0\n')
    if kind != 'fresh':
        write(old / 'module.prop', 'id=' + old_id + '\n')
        restore = ''
        if kind.startswith('legacy'):
            restore += 'grep -Fq ' + shlex.quote('recorded_device=${recorded%%\\|*}') + ' ' + shlex.quote(str(old / 'engine/lib/battery.sh')) + ' || exit 11\n'
        restore += 'echo old-engine >> "$EVENTS"\n'
        if results:
            restore += 'mkdir -p ' + shlex.quote(str(data / 'state')) + '\n'
            restore += 'cat > ' + shlex.quote(str(data / 'state/uninstall.restore.results')) + " <<'RESULT'\n"
            restore += ''.join(item + ('|1\n' if failure == 'bad-result' and item == 'BAA挂载与PSS' else '|0\n') for item in RESTORED) + 'RESULT\n'
        else:
            write(data / 'state/uninstall.restore.results', ''.join(item + '|0\n' for item in RESTORED))
        restore += 'exit ' + ('7' if failure == 'old-engine' else '0') + '\n'
        write(old / 'engine/xjdaemon.sh', restore)
        write(old / 'engine/boot.sh', 'exit 0\n')
        if kind.startswith('legacy'):
            write(old / 'engine/lib/battery.sh', LEGACY_BATTERY)
        write(old / 'battery/config/settings.conf', 'unlock=1\nrear_bg=image:/tmp/user.gif\nrear_font_scale=1.2\n')
        if kind.startswith(('k5', 'core')):
            backend = 'core' if kind.startswith('core') else 'k5'
            write(old / backend / 'stop.sh', 'echo old-k5 >> "$EVENTS"\nexit ' + ('8' if failure == 'old-k5' else '0') + '\n')
            write(old / backend / 'config/settings.json', '{"saved":true}\n')
            write(old / backend / 'config/battery.conf', 'unlock=0\ncycle_fake=\n')
            write(old / backend / 'config/rt_charge_orig', '6200000\n')
            write(old / backend / 'state/snapshot', 'saved\n')
            write(old / backend / 'backup/thermal-config/original', 'saved\n')
    script = module / 'customize.sh'
    write(script, rewritten(CUSTOMIZE, root))
    env = {'MODPATH': str(module), 'EVENTS': str(root / 'events')}
    return module, old, data, script, env


def run_install_cases():
    cases = [('fresh', '', True), ('legacy', '', True), ('k5', '', True), ('legacy-id', '', True), ('k5-id', '', True), ('core', '', True), ('core-id', '', True), ('legacy-data', '', True),
             ('legacy', 'old-engine', True), ('legacy', 'bad-result', True), ('legacy', '', False),
             ('k5', 'old-k5', True), ('k5', 'old-engine', True), ('k5', 'init', True)]
    for kind, failure, results in cases:
        with tempfile.TemporaryDirectory(prefix='xj-k5-install-') as tmp:
            root = Path(tmp)
            module, old, data, script, env = installer_fixture(root, kind, failure, results)
            run = run_shell(script, env, PREFIX)
            expected_ok = not failure and results
            require((run.returncode == 0) == expected_ok, f'安装 {kind}/{failure}/{results}: {run.returncode} {run.stderr}')
            seen = events(root)
            expected = ([] if kind == 'fresh' else ['old-engine']) if not kind.startswith(('k5', 'core')) else ['old-k5', 'old-engine']
            if failure == 'old-k5':
                expected = ['old-k5']
            if expected_ok or failure == 'init':
                expected += ['new-init']
            require(seen == expected, f'安装顺序或失败阻断不符：{seen} != {expected}')
            require((data / 'state/uninstalling').exists() != expected_ok, '失败停机标记/成功清理不符')
            cleaned = expected_ok or failure == 'init'
            if kind != 'fresh':
                require(old.exists() != cleaned, '旧模块删除时序不符')
                if not cleaned:
                    require((old / 'disable').exists(), '失败后旧模块未保持禁用')
            require((module / 'disable').exists() != expected_ok, '失败后新模块未保持禁用')
            require(module.exists(), '清理误删新staging')
            require((root / 'sdcard/Download/user-file').read_text() == 'KEEP\n', '误删公共用户文件')
            require((root / 'app-private/user-file').read_text() == 'KEEP\n', '误删App私有数据')
            require((module / 'core/config/battery.conf').read_text() == 'unlock=1\ncycle_fake=\n', '清洁安装迁入了旧配置')
            if cleaned:
                require((data / 'config/settings.json').read_text() == '{}\n', '默认数据未重建')
                for name in ('state/old-state', 'log/old.log', 'battery/settings.conf', 'backup/old-backup'):
                    require(not (data / name).exists(), '旧数据未清除：' + name)
                require(not list((data / 'backup').iterdir()), '仍保留永久迁移备份')
            else:
                require((data / 'backup/old-backup').read_text() == 'OLD\n', '恢复失败前删了旧数据')
            if expected_ok:
                require(not list(module.glob('.legacy-restore-*')), '成功安装仍保留临时补丁备份')
                for name in ('core/init.sh', 'core/service.sh', 'core/stop.sh', 'core/scripts/thermal_core.sh', 'core/scripts/battery/battery_baa.sh', 'core/bin/freepps'):
                    require(stat.S_IMODE((module / name).stat().st_mode) == 0o755, f'安装后缺执行权限：{name}')
                require(stat.S_IMODE((module / 'core/config/battery.conf').stat().st_mode) == 0o644, '配置文件权限异常')
            RESULTS.append(f'install:{kind}:{failure or ("ok" if results else "missing-results")}')
    for problem in ('two-modules', 'two-backends', 'root-symlink', 'identity'):
        with tempfile.TemporaryDirectory(prefix='xj-k5-reject-') as tmp:
            root = Path(tmp)
            module, old, data, script, env = installer_fixture(root, 'k5')
            if problem == 'two-modules':
                write(root / 'data/adb/modules/HyperOS_XJ/module.prop', 'id=HyperOS_XJ\n')
            elif problem == 'two-backends':
                write(old / 'core/stop.sh', 'exit 0\n')
            elif problem == 'root-symlink':
                old.rename(root / 'outside')
                old.symlink_to(root / 'outside', target_is_directory=True)
            else:
                write(old / 'module.prop', 'id=unrelated\n')
            run = run_shell(script, env, PREFIX)
            require(run.returncode != 0 and not events(root), f'拒绝路径未在旧恢复前关闭：{problem}')
            RESULTS.append('install-reject:' + problem)


def run_clean_install_cases():
    cases = ('mounted-target', 'pid1-source', 'relative-source', 'mountinfo-missing',
             'data-link', 'dangling-link', 'data-fifo', 'marker-link', 'overlap', 'staging-link',
             'delete-module-fail', 'delete-data-fail', 'invalid-old-config')
    for case in cases:
        with tempfile.TemporaryDirectory(prefix='xj-clean-install-') as tmp:
            root = Path(tmp)
            module, old, data, script, env = installer_fixture(root, 'k5')
            prefix = PREFIX
            if case == 'mounted-target':
                write(root / 'proc/self/mountinfo', f'2 0 0:1 / {data}/battery rw - tmpfs tmpfs rw\n')
            elif case in ('pid1-source', 'relative-source'):
                source = str(old / 'battery/payload') if case == 'pid1-source' else '/adb/modules/rezhale_toolbox/battery/payload'
                write(root / 'proc/1/mountinfo', f'2 0 0:1 {source} /odm/etc/charger/BAA.json rw - tmpfs tmpfs rw\n')
            elif case == 'mountinfo-missing':
                (root / 'proc/1/mountinfo').unlink()
            elif case == 'data-link':
                (data / 'state/external').symlink_to(root / 'sdcard/Download')
            elif case == 'dangling-link':
                (data / 'state/dangling').symlink_to(root / 'absent')
            elif case == 'data-fifo':
                os.mkfifo(data / 'state/pipe')
            elif case == 'marker-link':
                (data / 'state/uninstalling').symlink_to(root / 'sdcard/Download/user-file')
            elif case == 'overlap':
                env['MODPATH'] = str(old)
            elif case == 'staging-link':
                module.rename(root / 'real-stage')
                module.symlink_to(root / 'real-stage', target_is_directory=True)
            elif case.startswith('delete-'):
                target = old if case == 'delete-module-fail' else data / 'config'
                prefix += '\nrm() { [ "$1" != -rf ] || [ "$2" != ' + shlex.quote(str(target)) + ' ] || return 7; command rm "$@"; }\n'
            elif case == 'invalid-old-config':
                write(old / 'k5/config/battery.conf', 'unlock=1\nunlock=0\n')
            run = run_shell(script, env, prefix)
            ok = case in ('invalid-old-config', 'data-link', 'dangling-link', 'data-fifo')
            require((run.returncode == 0) == ok, f'清洁安装 {case}: rc={run.returncode} {run.stderr}')
            require(module.exists() and (module / 'module.prop').exists(), '清理破坏当前staging')
            require((root / 'sdcard/Download/user-file').read_text() == 'KEEP\n', '越界清理公共目录')
            if ok:
                require(not old.exists() and events(root)[-1] == 'new-init', '旧数据阻止清洁重建')
                require(not list((data / 'state').iterdir()), '状态目录残留链接或特殊文件')
            elif case in ('marker-link', 'overlap', 'staging-link'):
                require(not events(root) and old.exists(), '不安全路径进入旧恢复/清理')
            else:
                require(events(root) == ['old-k5', 'old-engine'], '失败后仍初始化新控制')
                require((data / 'state/uninstalling').exists(), '清理失败丢失停机哨兵')
                require((module / 'disable').exists(), '清理失败后新模块未禁用')
                if case != 'delete-data-fail':
                    require(old.exists() and (old / 'disable').exists(), '拒绝路径误删旧模块或解除禁用')
            RESULTS.append('clean-install:' + case)


def run_legacy_patch_cases():
    for case in ('old', 'already-fixed', 'partial', 'unrelated', 'unknown-bad', 'duplicate',
                 'symlink', 'backup-fail', 'compare-fail', 'syntax-fail', 'rename-fail'):
        with tempfile.TemporaryDirectory(prefix='xj-legacy-patch-') as tmp:
            root = Path(tmp)
            old = root / 'old'
            lib = old / 'engine/lib/battery.sh'
            original = LEGACY_BATTERY
            if case == 'already-fixed':
                original = escaped_legacy(original)
            elif case == 'partial':
                original = original.replace('  node=${record%%|*}', '  node=${record%%\\|*}')
            elif case == 'unrelated':
                original = 'future_restore() { return 0; }\n'
            elif case == 'unknown-bad':
                original = original.replace('  phase=${record#*|}', '  phase=${record#*|}; :')
            elif case == 'duplicate':
                original += '\n  phase=${record#*|}\n'
            elif case == 'syntax-fail':
                original += '\nif\n'
            write(lib, original)
            lib.chmod(0o640)
            if case == 'symlink':
                lib.rename(root / 'outside')
                lib.symlink_to(root / 'outside')
            backup = root / 'backup'
            backup.mkdir()
            prefix = '_migration_backup=' + shlex.quote(str(backup)) + '\nprint() { :; }\n'
            if case == 'backup-fail':
                prefix += 'cp() { return 8; }\n'
            elif case == 'compare-fail':
                prefix += 'cmp() { return 8; }\n'
            elif case == 'rename-fail':
                prefix += 'mv() { return 8; }\n'
            script = root / 'patch.sh'
            write(script, prefix + function(CUSTOMIZE, '_patch_legacy_battery')
                  + '\n_patch_legacy_battery ' + shlex.quote(str(old)) + '\n')
            run = run_shell(script, {})
            ok = case in ('old', 'already-fixed', 'partial', 'unrelated')
            require((run.returncode == 0) == ok, f'旧库兼容 {case}: {run.returncode} {run.stderr}')
            expected = escaped_legacy(original) if ok else original
            require(lib.read_text() == expected, f'旧库非预期改动：{case}')
            require(stat.S_IMODE(lib.stat().st_mode) == 0o640, '补丁改变旧库权限')
            if case in ('old', 'partial'):
                require((backup / 'legacy-battery.sh').read_text() == original, '旧库备份未保留')
                second = run_shell(script, {})
                require(second.returncode == 0 and lib.read_text() == expected, '重复补丁不幂等')
            RESULTS.append('legacy-patch:' + case)

    for case in ('ok', 'invalid-device', 'invalid-path', 'unmount-fail'):
        with tempfile.TemporaryDirectory(prefix='xj-legacy-baa-') as tmp:
            root = Path(tmp)
            state = root / 'state'
            record = 'haotian|/odm/etc/charger/BAA_config_haotian.json|active\n'
            if case == 'invalid-device':
                record = record.replace('haotian', 'unknown')
            elif case == 'invalid-path':
                record = record.replace('/odm/etc/charger/', '/unowned/')
            write(state / 'baa_target', record)
            write(root / 'mounts', 'payload /odm/etc/charger/BAA_config_haotian.json none bind 0 0\n')
            script = root / 'baa.sh'
            stubs = '''
dev_code() { printf 'haotian'; }
blog() { :; }
setprop() { return 0; }
grep() { command grep "$1" "$2" "$MOUNTS"; }
umount() { echo "$1" >> "$EVENTS"; [ "$FAIL_UMOUNT" != 1 ] || return 1; : > "$MOUNTS"; }
'''
            write(script, stubs + escaped_legacy(function(LEGACY_BATTERY, 'baa_umount')) + '\nbaa_umount\n')
            run = run_shell(script, {'BT_STATE': str(state), 'SUPPORTED_DEVS': 'haotian',
                                    'COMMON_TGT': '/odm/etc/charger/BAA_common.json',
                                    'MOUNTS': str(root / 'mounts'), 'EVENTS': str(root / 'events'),
                                    'FAIL_UMOUNT': '1' if case == 'unmount-fail' else '0'})
            require((run.returncode == 0) == (case == 'ok'), f'旧 BAA 函数恢复结果：{case} {run.stderr}')
            require((state / 'baa_target').exists() == (case != 'ok'), '失败误清原归属记录')
            require(bool((root / 'mounts').read_text()) == (case != 'ok'), '挂载模型不符')
            require(bool(events(root)) == (case in ('ok', 'unmount-fail')), '未验证归属即调用卸载')
            RESULTS.append('legacy-baa:' + case)


def run_service_cases():
    for marker in ('', 'disable', 'remove', 'uninstalling', 'init-fail', 'during-wait', 'during-init'):
        with tempfile.TemporaryDirectory(prefix='xj-k5-service-') as tmp:
            root = Path(tmp)
            module = root / 'module'
            data = root / 'data/adb/rezhale_toolbox'
            write(module / 'service.sh', rewritten(SERVICE, root))
            init = 'echo init >> "$EVENTS"\n'
            if marker == 'during-init':
                init += 'touch ' + shlex.quote(str(module / 'remove')) + '\n'
            init += 'exit ' + ('5' if marker == 'init-fail' else '0') + '\n'
            write(module / 'core/init.sh', init, True)
            write(module / 'core/service.sh', 'exit 0\n', True)
            write(module / 'engine/boot.sh', 'exit 0\n', True)
            if marker in ('disable', 'remove'):
                write(module / marker, '')
            elif marker == 'uninstalling':
                write(data / 'state/uninstalling', '')
            prefix = PREFIX + '\nsetsid() { printf "%s\\n" "$2" >> "$EVENTS"; }\n'
            if marker == 'during-wait':
                prefix += 'getprop() { printf "0\\n"; }\nsleep() { touch ' + shlex.quote(str(module / 'remove')) + '; }\n'
            run = run_shell(module / 'service.sh', {'EVENTS': str(root / 'events')}, prefix)
            require((run.returncode == 0) == (marker != 'init-fail'), f'service rc异常 {marker}: {run.stderr}')
            seen = events(root)
            if not marker:
                require(seen[0] == 'init' and set(seen[1:]) == {str(module / 'core/service.sh'), str(module / 'engine/boot.sh')}, f'service未按唯一链启动：{seen}')
            elif marker in ('init-fail', 'during-init'):
                require(seen == ['init'], f'init失败或中途停机后仍启动：{seen}')
            else:
                require(not seen, f'停机门未阻断：{marker} {seen}')
            RESULTS.append('service:' + (marker or 'ok'))


def run_uninstall_cases():
    start = UNINSTALL.index('[ -d "$STATE" ] || mkdir -p')
    end = UNINSTALL.index('\necho "还原成功项:', start)
    flow = UNINSTALL[start:end]
    for failure in ('', 'k5', 'rear', 'copy'):
        with tempfile.TemporaryDirectory(prefix='xj-k5-uninstall-') as tmp:
            root = Path(tmp)
            module = root / 'module'
            write(module / 'core/stop.sh', 'echo k5-restore >> "$EVENTS"\nexit ' + ('5' if failure == 'k5' else '0') + '\n')
            write(module / 'engine/xjdaemon.sh', 'echo rear-restore >> "$EVENTS"\nexit ' + ('6' if failure == 'rear' else '0') + '\n')
            prefix = 'MODDIR=' + shlex.quote(str(module)) + '\nSTATE=' + shlex.quote(str(root / 'state')) + '\nUNINSTALLING="$STATE/uninstalling"\n'
            prefix += '_restore_failed=\n_restore_ok=\n_boot_error=\n_recovery_ok=0\n'
            prefix += function(UNINSTALL, 'log_failure')
            prefix += '\nstop_boot_watcher() { :; }\ncopy_recovery_bundle() { echo backup >> "$EVENTS"; return ' + ('7' if failure == 'copy' else '0') + '; }\n'
            prefix += 'make_user_backup() { echo user-backup >> "$EVENTS"; }\n'
            target = root / 'uninstall-flow.sh'
            write(target, prefix + flow + '\n[ -z "$_restore_failed" ]\n')
            run = run_shell(target, {'EVENTS': str(root / 'events')})
            require((run.returncode == 0) == (not failure), f'卸载恢复状态丢失：{failure}')
            seen = events(root)
            if failure == 'copy':
                require(seen == ['backup', 'k5-restore', 'user-backup'], f'备份失败后行为不符：{seen}')
            elif failure == 'k5':
                require(seen == ['backup', 'k5-restore', 'user-backup'], f'K5恢复失败后仍清理背屏：{seen}')
            else:
                require(seen == ['backup', 'k5-restore', 'rear-restore', 'user-backup'], f'卸载顺序错误：{seen}')
            require((root / 'state/uninstalling').exists(), '恢复分支误清停机标记')
            RESULTS.append('uninstall-flow:' + (failure or 'ok'))


def run_recovery_bundle_case():
    with tempfile.TemporaryDirectory(prefix='xj-core-recovery-') as tmp:
        root = Path(tmp)
        module = root / 'module'
        bundle = root / 'download/recovery'
        write(module / 'core/stop.sh', 'echo core-restore >> "$EVENTS"\n')
        write(module / 'core/config/battery.conf', 'unlock=0\n')
        write(module / 'engine/xjdaemon.sh', 'echo rear-restore >> "$EVENTS"\n')
        write(module / 'engine/xjctl.sh', 'exit 0\n')
        write(root / 'data/adb/rezhale_toolbox/state/uninstalling', '')
        script = root / 'bundle.sh'
        prefix = f'MODDIR={shlex.quote(str(module))}\nDOWNLOAD={shlex.quote(str(root / "download"))}\n'
        prefix += f'RECOVERY_DIR={shlex.quote(str(bundle))}\nRECOVERY_ENTRY="$RECOVERY_DIR/recovery.sh"\n'
        bundle_function = UNINSTALL[UNINSTALL.index('copy_recovery_bundle() {'):UNINSTALL.index('\nhash_tree()')]
        write(script, prefix + rewritten(bundle_function, root)
              + '\ncopy_recovery_bundle || exit $?\nsh "$RECOVERY_ENTRY"\n')
        run = run_shell(script, {'EVENTS': str(root / 'events')})
        require(run.returncode == 0, 'core恢复包构建/执行失败：' + run.stderr)
        require(events(root) == ['core-restore', 'rear-restore'], 'core恢复包调用链错误')
        require((bundle / 'module/core/config/battery.conf').read_text() == 'unlock=0\n', '恢复包未保留core配置')
        require(not (bundle / 'module/k5').exists(), '恢复包仍使用旧部署目录')
        RESULTS.append('uninstall-core-recovery-bundle')


def run_stop_cases():
    for mode in ('term', 'kill', 'stuck', 'disappear'):
        with tempfile.TemporaryDirectory(prefix='xj-k5-proc-') as tmp:
            root = Path(tmp)
            proc = root / 'proc'
            write(proc / '12001/cmdline', '')
            (proc / '12001/cmdline').write_bytes(b'/system/bin/sh\0/old/engine/boot.sh\0')
            write(proc / '12002/cmdline', '')
            (proc / '12002/cmdline').write_bytes(b'/system/bin/sh\0/old/engine/boot.sh.backup\0')
            text = rewritten(function(CUSTOMIZE, '_stop_exact'), root)
            stub = 'sleep() { :; }\nkill() {\n  sig=$1; file=' + shlex.quote(str(proc)) + '/"$2"/cmdline\n  [ -f "$file" ] || return 1\n'
            if mode == 'term':
                stub += '  [ "$sig" = -0 ] || rm -f "$file"\n'
            elif mode == 'kill':
                stub += '  [ "$sig" != -KILL ] || rm -f "$file"\n'
            elif mode == 'disappear':
                stub += '  rm -f "$file"; return 1\n'
            stub += '  return 0\n}\n'
            path = root / 'stop.sh'
            write(path, stub + text + '\n_stop_exact /old/engine/boot.sh || exit $?\n'
                  + 'test ! -e ' + shlex.quote(str(proc / '12001/cmdline')) + ' || exit 90\n'
                  + 'test -e ' + shlex.quote(str(proc / '12002/cmdline')) + ' || exit 91\n')
            run = run_shell(path, {})
            require((run.returncode == 0) == (mode != 'stuck'), f'精确停止返回码错误：{mode} rc={run.returncode} {run.stderr}')
            require((proc / '12002/cmdline').exists(), '停止误伤同名前缀 argv')
            RESULTS.append('proc-stop:' + mode)


def run_stage_case():
    engine_files = tuple_value('engine_files')
    k5_dirs = tuple_value('k5_dirs')
    k5_files = tuple_value('k5_files')
    require(set(engine_files) == {'engine/boot.sh', 'engine/xjctl.sh', 'engine/xjdaemon.sh',
                                'engine/lib/env.sh', 'engine/lib/data.sh', 'engine/lib/rear.sh',
                                'engine/lib/dtbo.sh', 'engine/lib/diag.sh'}, 'engine白名单漂移')
    require(set(k5_files) == {'init.sh', 'service.sh', 'stop.sh', 'module.prop', 'config/battery.conf'}, 'K5文件清单漂移')
    match = re.search(r'python3 - "\$ROOT" "\$STAGE/HyperOS_XJ_New" <<\x27PY\x27\n(.*?)\nPY', PACKAGE_SH, re.S)
    require(match is not None, '打包stage代码未定位')
    with tempfile.TemporaryDirectory(prefix='xj-k5-stage-') as tmp:
        stage = Path(tmp) / 'module'
        shutil.copytree(MODULE, stage)
        write(stage / 'thermal_core.sh', 'OLD\n')
        result = subprocess.run([sys.executable, '-c', match[1], str(ROOT), str(stage)], capture_output=True, text=True, timeout=15)
        require(result.returncode == 0, '实际打包stage代码失败：' + result.stderr)
        require({p.relative_to(stage).as_posix() for p in (stage / 'engine').rglob('*') if p.is_file()} == set(engine_files), 'stage混入自研控制库')
        for name in ('battery', 'thermal', 'profiles', 'bin', 'thermal_core.sh', 'k5', 'core/assets/dtbo', 'core/assets/ui', 'webroot', 'hyperosui', 'source_snapshot'):
            require(not (stage / name).exists(), 'stage包含禁止资源：' + name)
        require({p.relative_to(stage / 'core/config').as_posix() for p in (stage / 'core/config').rglob('*') if p.is_file()} == {'battery.conf'}, '发行config带入运行状态')
        require([p.relative_to(stage).as_posix() for p in stage.rglob('*.apk')] == ['app/rezhale_toolbox.apk'], '不是唯一App')
        require(all(stat.S_IMODE(p.stat().st_mode) == 0o755 for p in stage.rglob('*.sh')), 'stage脚本缺执行位')
        require(stat.S_IMODE((stage / 'core/bin/freepps').stat().st_mode) == 0o755, 'freepps缺执行位')
    for name in engine_files:
        require("'" + name.removeprefix('engine/') + "'" in PACKAGE_PS1, 'PS1 engine清单不一致：' + name)
    for name in k5_dirs + k5_files:
        require("'" + name + "'" in PACKAGE_PS1, 'PS1 K5清单不一致：' + name)
    require('cp -a "$ROOT/engine"' not in PACKAGE_SH, '后续全量engine覆盖允许清单')
    require('rm -rf "$RECOVERY_DIR"' not in UNINSTALL, '卸载删除恢复备份')
    require('bt_install' not in CUSTOMIZE and 'bt_install' not in SERVICE, '父链调用K5安装器')
    RESULTS.append('actual-package-stage-and-static-PS1-parity')


def run_mutation_controls(install_only=False):
    global SERVICE, CUSTOMIZE
    for target, runner, old, new in (
        ('SERVICE', run_service_cases, 'service_stopping && exit 0', 'service_stopping || exit 0'),
        ('CUSTOMIZE', run_install_cases, '_patch_legacy_battery "$_base" || {', 'true || {'),
        ('CUSTOMIZE', run_install_cases,
         'sh "$_old_core/stop.sh" restore || { print " [!] 旧底层停止/恢复失败，拒绝启动新控制"; exit 1; }',
         'sh "$_old_core/stop.sh" restore || :'),
    ):
        if install_only and target == 'SERVICE':
            continue
        original = globals()[target]
        require(old in original, '变异负控定位失败：' + target)
        count = len(RESULTS)
        globals()[target] = original.replace(old, new)
        rejected = False
        try:
            runner()
        except (AssertionError, IndexError):
            rejected = True
        finally:
            globals()[target] = original
            del RESULTS[count:]
        require(rejected, '变异负控未被回归识别：' + target)
        RESULTS.append('mutation-rejected:' + target)


def main():
    install_only = sys.argv[1:] == ['--install-only']
    require(not sys.argv[1:] or install_only, '只支持 --install-only 或完整回归')
    run_install_cases()
    run_clean_install_cases()
    if not install_only:
        run_legacy_patch_cases()
        run_service_cases()
        run_uninstall_cases()
        run_recovery_bundle_case()
        run_stop_cases()
        run_stage_case()
    run_mutation_controls(install_only)
    for name in RESULTS:
        print('PASS ' + name)
    print(f'Toolbox lifecycle regression {len(RESULTS)}/{len(RESULTS)} PASS; isolated legacy functions and fixtures only, no live product/device entry executed')


if __name__ == '__main__':
    main()
