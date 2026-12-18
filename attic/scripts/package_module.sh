#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODULE="$ROOT/dist/HyperOS_XJ_New"
PROP="$MODULE/module.prop"
VERSION=""
ASSET=""
LOCAL=0
ONLINE=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        --local) LOCAL=1; shift ;;
        --online) ONLINE=1; shift ;;
        --asset)
            [ "$#" -ge 2 ] || { echo '--asset 缺少文件名' >&2; exit 2; }
            ASSET="$2"; shift 2 ;;
        -*) echo "未知参数: $1" >&2; exit 2 ;;
        *)
            [ -z "$VERSION" ] || { echo '只接受一个版本号' >&2; exit 2; }
            VERSION="$1"; shift ;;
    esac
done

prop_get() { grep -m1 "^$1=" "$PROP" | cut -d= -f2-; }
CURRENT_VERSION="$(prop_get version)"
CURRENT_CODE="$(prop_get versionCode)"
VERSION="${VERSION:-$CURRENT_VERSION}"
[ "$VERSION" = "$CURRENT_VERSION" ] || {
    echo "module.prop 版本不符: $CURRENT_VERSION != $VERSION" >&2; exit 2; }
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
    echo "版本号格式应为 X.Y.Z，收到: $VERSION" >&2; exit 2; }
ASSET="${ASSET:-热炸了工具箱_v${VERSION}.zip}"
[[ "$ASSET" == *.zip && "$ASSET" != */* ]] || {
    echo "发行包名必须是单层 .zip 文件名: $ASSET" >&2; exit 2; }

python3 - "$ROOT/state/workspace.json" <<'PY'
import json, sys
from pathlib import Path
config = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
keystore = Path(config['android_signing']['keystore']).expanduser()
if not keystore.is_file():
    raise SystemExit('既有 Android 签名文件缺失；为避免 Gradle 生成替代签名，已停止构建')
PY

if [ "$LOCAL" = 1 ]; then
    VARIANT=debug
    APK="$ROOT/ToolboxApp/androidApp/build/outputs/apk/debug/androidApp-debug.apk"
    GRADLE_TASK=:androidApp:assembleDebug
else
    VARIANT=release
    APK="$ROOT/ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk"
    UNSIGNED_APK="$ROOT/ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release-unsigned.apk"
    GRADLE_TASK=:androidApp:assembleRelease
fi

GRADLE_ARGS=(--offline)
[ "$ONLINE" = 0 ] || GRADLE_ARGS=()
[ "$LOCAL" = 1 ] || GRADLE_ARGS+=(-Pandroid.enableResourceOptimizations=false)
( cd "$ROOT/ToolboxApp" && ./gradlew "$GRADLE_TASK" "${GRADLE_ARGS[@]}" --console=plain )

if [ "$LOCAL" != 1 ] && [ ! -f "$APK" ] && [ -f "$UNSIGNED_APK" ]; then
    echo "正式 release APK 未签名；当前 release 未绑定符合登记证书的签名配置，unsigned APK 不会打入模块。" >&2
    exit 1
fi

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/xj-package.XXXXXX")"
trap 'rm -rf -- "$STAGE"' EXIT
cp -a "$MODULE" "$STAGE/HyperOS_XJ_New"
python3 - "$ROOT" "$STAGE/HyperOS_XJ_New" <<'PY'
import shutil
import sys
from pathlib import Path

root, module = map(Path, sys.argv[1:3])

def copy_path(source, target):
    if not source.exists():
        raise SystemExit(f'发行白名单源文件缺失: {source}')
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)
    else:
        shutil.copy2(source, target)

module_entries = {
    'META-INF', 'app', 'backdrop', 'licenses', 'module.prop', 'default_settings.json',
    'customize.sh', 'service.sh', 'post-fs-data.sh', 'uninstall.sh', 'action.sh',
}
for path in module.iterdir():
    if path.name not in module_entries:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()

engine_files = (
    'engine/boot.sh', 'engine/xjctl.sh', 'engine/xjdaemon.sh',
    'engine/lib/env.sh', 'engine/lib/data.sh', 'engine/lib/rear.sh',
    'engine/lib/dtbo.sh', 'engine/lib/diag.sh',
)
(module / 'engine').mkdir(parents=True)
(module / 'engine/lib').mkdir(parents=True)
for item in engine_files:
    copy_path(root / item, module / item)

k5_dirs = (
    'assets/baa', 'assets/defaults', 'assets/hyperos', 'assets/profiles', 'assets/thermal',
    'bin', 'lib', 'scripts',
)
k5_files = ('init.sh', 'service.sh', 'stop.sh', 'module.prop', 'config/battery.conf')
(module / 'core').mkdir(parents=True)
for item in k5_dirs:
    copy_path(root / 'k5' / item, module / 'core' / item)
for item in k5_files:
    copy_path(root / 'k5' / item, module / 'core' / item)
for blocked in ('assets/ui', 'assets/dtbo', 'webroot', 'hyperosui', 'source_snapshot'):
    if (module / 'core' / blocked).exists():
        raise SystemExit(f'底层发行树包含禁止目录: {blocked}')
for path in module.rglob('*'):
    if path.is_symlink():
        raise SystemExit(f'发行树包含符号链接: {path.relative_to(module)}')
    if path.is_file() and (path.suffix == '.sh' or path.relative_to(module).as_posix() in (
        'core/bin/freepps', 'META-INF/com/google/android/update-binary',
    )):
        path.chmod(0o755)
PY

python3 - "$ROOT" "$STAGE/HyperOS_XJ_New" "$PROP" "$APK" "$VARIANT" "$VERSION" "$CURRENT_CODE" <<'PY'
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

root, module, prop, apk = map(Path, sys.argv[1:5])
variant, expected_version, expected_code = sys.argv[5:8]

def fail(message):
    raise SystemExit(message)

def properties(path):
    return dict(line.split('=', 1) for line in path.read_text(encoding='utf-8').splitlines() if '=' in line)

props = properties(prop)
if props.get('version') != expected_version or props.get('versionCode') != expected_code:
    fail('module.prop 版本或 versionCode 在构建期间发生变化')

apk_dir = root / 'ToolboxApp/androidApp/build/outputs/apk' / variant
apk_files = sorted(apk_dir.rglob('*.apk')) if apk_dir.is_dir() else []
if apk_files != [apk] or not apk.is_file():
    fail(f'{variant} APK 数量或路径不符；期望唯一文件 {apk.relative_to(root)}，发现 {[str(p.relative_to(root)) for p in apk_files]}')

sdk_value = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT')
local_properties = root / 'ToolboxApp/local.properties'
if not sdk_value and local_properties.is_file():
    match = re.search(r'^sdk.dir=(.+)$', local_properties.read_text(encoding='utf-8'), re.M)
    if match:
        sdk_value = match[1].replace('\\:', ':').replace('\\\\', '\\')
if not sdk_value:
    fail('未配置 Android SDK，无法执行 APK 清单和签名检查')
build_tools = Path(sdk_value).expanduser() / 'build-tools'
versions = sorted(
    (path for path in build_tools.iterdir() if path.is_dir()),
    key=lambda path: tuple(int(part) if part.isdigit() else 0 for part in path.name.split('.')),
    reverse=True,
)
aapt = None
badging = None
for version in versions:
    candidate = version / 'aapt'
    if not candidate.is_file():
        continue
    try:
        result = subprocess.run([str(candidate), 'dump', 'badging', str(apk)], capture_output=True, text=True)
    except OSError:
        continue
    if result.returncode == 0:
        aapt, badging = candidate, result
        break
if aapt is None:
    fail('Android SDK 没有可在当前主机运行、且能读取 APK 清单的 aapt')

apksigner = None
signature = None
for version in versions:
    candidate = version / 'apksigner'
    if not candidate.is_file():
        continue
    try:
        result = subprocess.run([str(candidate), 'verify', '--print-certs', str(apk)], capture_output=True, text=True)
    except OSError:
        continue
    if result.returncode == 0:
        apksigner, signature = candidate, result
        break
if apksigner is None:
    fail('Android SDK 没有可在当前主机运行、且能校验 APK 签名的 apksigner')
match = re.search(r"^package: name='([^']+)' versionCode='([^']+)' versionName='([^']*)'", badging.stdout, re.M)
if not match:
    fail('APK 清单缺少 package/version 信息')
package_id, version_code, version_name = match.groups()
if package_id != 'com.hyperos.xj':
    fail(f'APK packageId 不符: {package_id}')
if (version_name, version_code) != (expected_version, expected_code):
    fail(f'APK 版本不符: {version_name}/{version_code} != {expected_version}/{expected_code}')
debuggable = bool(re.search(r'^application-debuggable$', badging.stdout, re.M))
if variant == 'release' and debuggable:
    fail('正式 release APK 标记为 debuggable=true')
if variant == 'debug' and not debuggable:
    fail('本地 --local 需要 debuggable debug APK')

workspace = json.loads((root / 'state/workspace.json').read_text(encoding='utf-8'))
expected_cert = workspace['android_signing']['certificate_sha256'].lower()
signature = subprocess.run([str(apksigner), 'verify', '--print-certs', str(apk)], capture_output=True, text=True)
if signature.returncode:
    fail('APK 签名校验失败或 APK 未签名')
certs = re.findall(r'certificate SHA-256 digest: ([0-9a-fA-F]+)', signature.stdout + signature.stderr)
if len(certs) != 1 or certs[0].lower() != expected_cert:
    fail('APK 签名证书与 state/workspace.json 登记证书不一致')

target = module / 'app/rezhale_toolbox.apk'
other_apks = [p for p in module.rglob('*.apk') if p != target]
if other_apks:
    fail(f'模块树存在额外 APK: {[p.relative_to(module).as_posix() for p in other_apks]}')
if target.is_file():
    installed = subprocess.run([str(aapt), 'dump', 'badging', str(target)], capture_output=True, text=True)
    if installed.returncode or not re.search(r"^package: name='com\.hyperos\.xj' ", installed.stdout, re.M):
        fail('模块中既有 APK 的 packageId 不符或无法读取')
    installed_signature = subprocess.run([str(apksigner), 'verify', '--print-certs', str(target)], capture_output=True, text=True)
    installed_certs = re.findall(r'certificate SHA-256 digest: ([0-9a-fA-F]+)', installed_signature.stdout + installed_signature.stderr)
    if installed_signature.returncode or len(installed_certs) != 1 or installed_certs[0].lower() != expected_cert:
        fail('模块中既有 APK 的签名证书与登记证书不一致')
target.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(apk, target)
module_apks = [p.relative_to(module).as_posix() for p in module.rglob('*.apk')]
if module_apks != ['app/rezhale_toolbox.apk']:
    fail(f'模块 APK 数量或路径不符: {module_apks}')

print(f'APK 门禁通过：{package_id} {version_name}/{version_code} debuggable={str(debuggable).lower()}，签名与登记证书一致')
PY

find "$STAGE/HyperOS_XJ_New" -type f -name '*.sh' -exec sh -c 'for file do sh -n "$file" || exit; done' sh {} +

ARCHIVE="$ROOT/dist/$ASSET"
[ ! -e "$ARCHIVE" ] || { echo "目标归档已存在，保留原文件: $ARCHIVE" >&2; exit 1; }
TEMP_ARCHIVE="$STAGE/$ASSET"
(cd "$STAGE/HyperOS_XJ_New" && zip -qr "$TEMP_ARCHIVE" .)
python3 - "$STAGE/HyperOS_XJ_New" "$TEMP_ARCHIVE" "$VERSION" "$CURRENT_CODE" <<'PY'
import hashlib, stat, sys, zipfile
from pathlib import Path, PurePosixPath
module, archive, version, code = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
expected = {p.relative_to(module).as_posix() for p in module.rglob('*') if p.is_file()}
with zipfile.ZipFile(archive) as z:
    infos = z.infolist()
    names = [item.filename for item in infos]
    assert len(names) == len(set(names)), 'zip 有重名条目'
    assert z.testzip() is None, 'zip CRC 校验失败'
    assert {name for name in names if not name.endswith('/')} == expected, 'zip 内容与模块树不一致'
    for item in infos:
        parts = PurePosixPath(item.filename).parts
        assert not item.filename.startswith('/') and '..' not in parts, item.filename
        assert not stat.S_ISLNK(item.external_attr >> 16), f'符号链接 {item.filename}'
    assert [name for name in names if name.lower().endswith('.apk')] == ['app/rezhale_toolbox.apk'], 'zip 内 APK 数量或路径不符'
    forbidden = ('battery/', 'thermal/', 'profiles/', 'webroot/', 'hyperosui/', 'source_snapshot/', 'core/assets/ui/', 'core/assets/dtbo/', 'k5/')
    assert not [name for name in names if name.startswith(forbidden)], 'zip 内含旧控制库或底层禁止资源'
    props = dict(line.split('=', 1) for line in z.read('module.prop').decode('utf-8').splitlines() if '=' in line)
    assert (props.get('version'), props.get('versionCode')) == (version, code), 'zip 内模块版本不符'
    assert stat.S_IMODE(z.getinfo('META-INF/com/google/android/update-binary').external_attr >> 16) == 0o755, 'zip 内 update-binary 权限不是 0755'
    apk = z.read('app/rezhale_toolbox.apk')
    assert hashlib.sha256(apk).digest() == hashlib.sha256((module / 'app/rezhale_toolbox.apk').read_bytes()).digest(), 'zip 内 APK 与模块树不一致'
print(f'归档校验通过：{len(expected)} 个文件，APK SHA-256 {hashlib.sha256(apk).hexdigest()[:12]}')
PY
mv -- "$TEMP_ARCHIVE" "$ARCHIVE"
printf 'OK: %s\n' "$ARCHIVE"
