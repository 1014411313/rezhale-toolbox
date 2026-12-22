#!/usr/bin/env python3
"""仅从根 module/ 和与当前正式发布签名一致的 release APK 组装正式版模块。"""

import argparse
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "module"
APP_ASSETS = ROOT / "ToolboxApp/androidApp/src/main/assets"
APK_ENTRY = "热炸了工具箱.apk"
PACKAGE = "com.rezhale.toolbox"
VERSION = "4.0.0 r3"
MODULE_CODE = "523"
APK_CODE = "5230"
PRODUCT = {
    "id": "rezhaletoolbox",
    "name": "热炸了工具箱",
    "version": VERSION,
    "versionCode": MODULE_CODE,
}
UPDATE_BINARY = "META-INF/com/google/android/update-binary"
REQUIRED = {
    "module.prop", "customize.sh", "service.sh", "post-fs-data.sh", "action.sh",
    "uninstall.sh", UPDATE_BINARY, "META-INF/com/google/android/update-script",
    "lib/common.sh", "lib/battery.sh", "scripts/thermal_core.sh",
    "scripts/charge_power.sh", "scripts/diagnose.sh", "scripts/diagnose_start.sh",
    "assets/defaults/default_settings.json",
    "assets/defaults/default_settings.mtk.json",
    "assets/defaults/default_settings.full.json", "config/battery.conf", APK_ENTRY,
}
UI_FILES = {
    "index.html", "shell.css", ".file/1.png", ".file/2.jpg", ".file/XJ1",
    "cell/index.html", "cell/app.js", "cell/cell.js", "cell/view.js",
    "cell/panel.js", "cell/home.css", "cell/panel.css",
    "cell/vendor/three.core.js", "cell/vendor/three.module.js", "cell/vendor/LICENSE",
    "cell/vendor/addons/controls/OrbitControls.js",
    "audio/wake-e.mp3", "audio/cell-zoom-in-c.mp3", "audio/cell-zoom-out-d.mp3",
    "audio/cell-rotate-h.mp3", "audio/cell-transition-g.wav",
}
FORBIDDEN_PARTS = {"legacy", "attic", ".git", ".hg", ".svn"}
EXECUTABLES = {UPDATE_BINARY, "bin/freepps", "assets/hyperos/HyperOS-yes",
               "assets/hyperos/HyperOS-off"}


class PackageError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise PackageError(message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_path(path, directory=False):
    for parent in (path, *path.parents):
        require(not parent.is_symlink(), f"路径包含符号链接：{parent}")
    mode = path.stat().st_mode
    require(stat.S_ISDIR(mode) if directory else stat.S_ISREG(mode),
            f"不是{'目录' if directory else '普通文件'}：{path}")


def safe_name(name):
    parts = PurePosixPath(name).parts
    require(bool(name) and not name.startswith("/") and "\\" not in name
            and all(part not in ("", ".", "..") for part in name.split("/"))
            and not any(ord(char) < 32 for char in name)
            and not any(part.casefold() in FORBIDDEN_PARTS for part in parts),
            f"不安全或禁止的相对路径：{name!r}")


def tree(root):
    check_path(root, directory=True)
    directories, files = [], []

    def walk_error(error):
        raise error

    for base, dirs, names in os.walk(root, followlinks=False, onerror=walk_error):
        dirs.sort()
        names.sort()
        for name in dirs + names:
            path = Path(base) / name
            rel = path.relative_to(root).as_posix()
            safe_name(rel)
            mode = path.lstat().st_mode
            require(not stat.S_ISLNK(mode), f"源树包含符号链接：{path}")
            if stat.S_ISDIR(mode):
                directories.append(rel)
            else:
                require(stat.S_ISREG(mode), f"源树包含非普通文件：{path}")
                files.append(rel)
    return sorted(directories), sorted(files)


def command(argv, allowed=(0,), input_text=None):
    env = os.environ.copy()
    env.update({"LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"})
    try:
        result = subprocess.run(
            [str(arg) for arg in argv], cwd=ROOT, env=env, input=input_text,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="strict", timeout=180, check=False,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as error:
        raise PackageError(f"无法可靠执行 {argv[0]}：{error}") from error
    require(result.returncode in allowed,
            f"命令失败（{result.returncode}）：{' '.join(map(str, argv))}\n"
            f"{result.stdout[-6000:]}\n{result.stderr[-6000:]}")
    return result


def source_entries():
    directories, files = tree(SOURCE)
    candidates = [f"module/{name}/" for name in directories]
    candidates += [f"module/{name}" for name in files]
    require(bool(candidates), "module/ 为空，不能打包")
    git = shutil.which("git")
    require(git is not None, "缺少 git，无法可靠判断 module/ 的忽略规则")
    result = command([git, "check-ignore", "--no-index", "-z", "--stdin"],
                     allowed=(0, 1), input_text="\0".join(candidates) + "\0")
    ignored = set(filter(None, result.stdout.split("\0")))
    require(ignored <= set(candidates), "git check-ignore 返回了无法识别的路径格式")
    directories = [name for name in directories if f"module/{name}/" not in ignored]
    files = [name for name in files if f"module/{name}" not in ignored
             and PurePosixPath(name).suffix.casefold() not in (".apk", ".idsig")]
    return directories, files


def file_mode(name):
    if name in EXECUTABLES or (name.endswith(".sh") and not name.startswith("lib/")):
        return 0o755
    return 0o644


def module_prop(raw):
    lines, seen = [], set()
    for line in raw.decode("utf-8").splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else ""
        if key in PRODUCT:
            require(key not in seen, f"源 module.prop 的产品字段重复：{key}")
            seen.add(key)
            line = f"{key}={PRODUCT[key]}"
        lines.append(line)
    lines.extend(f"{key}={value}" for key, value in PRODUCT.items() if key not in seen)
    return ("\n".join(lines) + "\n").encode("utf-8")


def signature_digest(raw):
    require(isinstance(raw, str) and re.fullmatch(r"[0-9a-fA-F:]+", raw) is not None,
            "签名 SHA-256 指纹格式无法识别")
    value = raw.replace(":", "").lower()
    require(len(value) == 64, "签名 SHA-256 指纹必须为32字节")
    return value


def release_certificate():
    path = ROOT / "state/release.json"
    check_path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        version_prefix = f"{VERSION}（模块{MODULE_CODE}，App {APK_CODE}，"
        versions = [item for item in data["history"]
                    if isinstance(item, dict)
                    and item.get("version", "").startswith(version_prefix)]
        require(len(versions) == 1, "state/release.json 未提供唯一当前发布签名基线")
        value = versions[0]["certificate_sha256"]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise PackageError("state/release.json 缺少有效的发布版本 certificate_sha256") from error
    return signature_digest(value)


def android_tool(name):
    found = shutil.which(name)
    if found:
        return Path(found)
    sdk_dirs = {Path(value).expanduser() for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT")
                if (value := os.environ.get(key))}
    properties = ROOT / "ToolboxApp/local.properties"
    if properties.is_file():
        for line in properties.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("sdk.dir="):
                value = line.strip().split("=", 1)[1].replace("\\:", ":").replace("\\\\", "\\")
                sdk = Path(value).expanduser()
                sdk_dirs.add(sdk if sdk.is_absolute() else properties.parent / sdk)
    candidates = [path for sdk in sdk_dirs for path in (sdk / "build-tools").glob(f"*/{name}")
                  if path.is_file() and os.access(path, os.X_OK)]
    candidates.sort(key=lambda path: (tuple(map(int, re.findall(r"\d+", path.parent.name))),
                                      str(path)), reverse=True)
    require(bool(candidates), f"缺少可执行 {name}：请配置 PATH 或 Android SDK 路径；不会跳过 APK 校验")
    return candidates[0]


def verify_apk_identity(apk, certificate):
    badging = command([android_tool("aapt2"), "dump", "badging", apk]).stdout
    packages = [line.strip() for line in badging.splitlines() if line.startswith("package:")]
    require(len(packages) == 1, "aapt2 未返回唯一 package 行，无法确认 APK 身份")
    match = re.fullmatch(r"package: name='([^']+)' versionCode='([0-9]+)' versionName='([^']*)'(?: .*)?",
                         packages[0])
    require(match is not None, f"无法识别 aapt2 package 行：{packages[0]}")
    require(match.groups() == (PACKAGE, APK_CODE, VERSION),
            f"APK 身份不匹配：实际 {match.groups()}，要求 {(PACKAGE, APK_CODE, VERSION)}")
    output = command([android_tool("apksigner"), "verify", "--verbose", "--print-certs", apk]).stdout
    require("Verifies" in [line.strip() for line in output.splitlines()],
            "apksigner 未明确报告 Verifies，拒绝推断签名有效")
    signers = re.findall(r"^Number of signers: (\d+)\s*$", output, re.MULTILINE)
    digests = re.findall(r"^(?:V\d+(?:\.\d+)? Signer: certificate SHA-256 digest|Signer #1 certificate SHA-256 digest): ([0-9a-fA-F:]+)\s*$",
                         output, re.MULTILINE)
    schemes = re.findall(r"^Verified using v\d+(?:\.\d+)? scheme[^\n]*: true\s*$",
                         output, re.MULTILINE)
    require(signers == ["1"] and len(digests) == 1 and bool(schemes),
            "apksigner 输出格式不明确，或 APK 不是单签名有效包，拒绝打包")
    require(signature_digest(digests[0]) == certificate,
            "APK 签名证书与当前发布基线 SHA-256 不一致，拒绝生成可能无法覆盖安装的模块包")


def zip_entries(archive):
    entries = {}
    for info in archive.infolist():
        name = info.filename[:-1] if info.is_dir() else info.filename
        safe_name(name)
        require(name not in entries, f"ZIP 含重复/文件目录冲突条目：{name}")
        mode = info.external_attr >> 16
        require(not stat.S_ISLNK(mode), f"ZIP 含符号链接：{name}")
        require(stat.S_IFMT(mode) in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG),
                f"ZIP 含非普通文件/目录：{name}")
        require(not (info.flag_bits & 1), f"ZIP 含加密条目：{name}")
        entries[name] = info
    for name in entries:
        for parent in PurePosixPath(name).parents:
            if str(parent) in entries:
                require(entries[str(parent)].is_dir(), f"ZIP 父路径不是目录：{name}")
    bad = archive.testzip()
    require(bad is None, f"ZIP CRC 校验失败：{bad}")
    return entries


class UIParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.references = []
        self.importmaps = []
        self.map_text = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        require(tag != "base", "UI 含 base 标签，无法可靠校验资源相对路径")
        for key in ("src", "href", "poster", "data"):
            if attrs.get(key) and (key != "data" or tag == "object"):
                self.references.append((attrs[key], tag not in ("a", "area")))
        require(not attrs.get("srcset"), "UI 出现未支持的 srcset，请扩展闭包检查后再打包")
        if tag == "script" and attrs.get("type") == "importmap":
            require(self.map_text is None, "UI importmap 嵌套异常")
            self.map_text = ""

    def handle_data(self, data):
        if self.map_text is not None:
            self.map_text += data

    def handle_endtag(self, tag):
        if tag == "script" and self.map_text is not None:
            try:
                self.importmaps.append(json.loads(self.map_text))
            except json.JSONDecodeError as error:
                raise PackageError("UI importmap 不是有效 JSON") from error
            self.map_text = None


def ui_target(origin, reference, resource=True):
    reference = reference.strip()
    if not reference or reference.startswith("#") or "${" in reference:
        return None
    parsed = urlsplit(reference)
    if parsed.scheme in ("data", "blob"):
        return None
    if parsed.scheme or parsed.netloc:
        require(not resource, f"UI 资源不是本地闭包：{origin} -> {reference}")
        return None
    path = unquote(parsed.path)
    if not path:
        return None
    require(not path.startswith("/") and "\\" not in path,
            f"UI 资源使用不支持的绝对路径：{origin} -> {reference}")
    target = posixpath.normpath(posixpath.join(posixpath.dirname(origin), path))
    safe_name(target)
    return target


def verify_ui(root):
    _, files = tree(root)
    require(set(files) == UI_FILES,
            f"UI 必须是既定21项：缺失={sorted(UI_FILES - set(files))}，多余={sorted(set(files) - UI_FILES)}")
    texts, references, imports = {}, {}, {}
    require(all((root / name).stat().st_size > 0 for name in UI_FILES), "UI 文件不能是空文件")
    for name in files:
        if PurePosixPath(name).suffix not in (".html", ".css", ".js"):
            continue
        text = (root / name).read_text(encoding="utf-8")
        texts[name] = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
        references[name] = []
        if name.endswith(".html"):
            parser = UIParser()
            parser.feed(text)
            parser.close()
            require(parser.map_text is None, f"UI importmap 未闭合：{name}")
            for reference, resource in parser.references:
                target = ui_target(name, reference, resource)
                if target:
                    references[name].append(target)
            for mapping in parser.importmaps:
                require(isinstance(mapping, dict) and isinstance(mapping.get("imports"), dict)
                        and not mapping.get("scopes"), f"不支持的 importmap 格式：{name}")
                for key, value in mapping["imports"].items():
                    require(isinstance(value, str), f"importmap 值不是字符串：{key}")
                    target = ui_target(name, value)
                    require(target is not None, f"importmap 目标不是本地文件：{key}")
                    require(key not in imports or imports[key] == target,
                            f"UI importmap 同名映射冲突：{key}")
                    imports[key] = target
                    references[name].append(target)
    for name, text in texts.items():
        refs = re.findall(r'''\b(?:import|export)\s+[^;]*?\bfrom\s*["']([^"']+)["']''', text)
        refs += re.findall(r'''\bimport\s*(?:\(\s*)?["']([^"']+)["']''', text)
        for reference in refs:
            if not reference.startswith(("./", "../", "/")) and not urlsplit(reference).scheme:
                require(reference in imports, f"UI 裸模块导入未登记：{name} -> {reference}")
                references[name].append(imports[reference])
            else:
                target = ui_target(name, reference)
                if target:
                    references[name].append(target)
        literals = re.findall(r'''["']((?:\./|\.\./)[^"'\r\n<>]+?\.(?:m?js|css|html|png|jpe?g|svg|mp3|wav)(?:[?#][^"'\r\n]*)?)["']''', text)
        literals += re.findall(r'''\b(?:Audio|fetch|URL)\s*\(\s*["']([^"']+)["']''', text)
        literals += re.findall(r'''\burl\(\s*["']?([^\s\)"']+)["']?\s*\)''', text)
        literals += [f"../audio/{value}" for value in re.findall(
            r'''\bloadCellAudio\(\s*["']([^"']+)["']''', text)]
        for reference in literals:
            target = ui_target(name, reference)
            if target:
                references[name].append(target)
    for origin, targets in references.items():
        for target in targets:
            require(target in UI_FILES, f"UI 资源闭包缺失：{origin} -> {target}")
    reachable, pending = set(), ["index.html"]
    while pending:
        name = pending.pop()
        if name not in reachable:
            reachable.add(name)
            pending.extend(references.get(name, []))
    retained = {".file/1.png", ".file/2.jpg", ".file/XJ1", "cell/vendor/LICENSE"}
    require(reachable | retained == UI_FILES,
            f"UI 资源未在入口闭包内：{sorted(UI_FILES - reachable - retained)}")


def source_assets():
    _, files = tree(APP_ASSETS)
    require(not any(name == "web" or name.startswith("web/") for name in files),
            "Android assets 仍含旧 web/ 界面，请完成正式 assets/ui 迁移后再打包")
    verify_ui(APP_ASSETS / "ui")
    return {name: sha256(APP_ASSETS / name) for name in files}


def verify_apk_assets(apk, assets):
    with zipfile.ZipFile(apk) as archive:
        entries = zip_entries(archive)
        require("AndroidManifest.xml" in entries and "classes.dex" in entries,
                "APK 缺少 AndroidManifest.xml 或 classes.dex")
        actual = {name[7:]: info for name, info in entries.items()
                  if name.startswith("assets/") and not info.is_dir()}
        require(set(actual) == set(assets),
                f"APK assets 与 Android 源码集合不符：缺失={sorted(set(assets) - set(actual))}，"
                f"多余={sorted(set(actual) - set(assets))}")
        for name, digest in assets.items():
            require(hashlib.sha256(archive.read(actual[name])).hexdigest() == digest,
                    f"APK assets 与源码不同：{name}；请重建 release APK")


def verify_install_references(stage, excluded_apks):
    customize = (stage / "customize.sh").read_text(encoding="utf-8")
    require(APK_ENTRY in customize, f"模块安装脚本未引用固定 APK 路径 {APK_ENTRY}")
    customize_values = re.findall(
        r'''^\s*APP_PKG\s*=\s*["']?([A-Za-z0-9_.]+)["']?\s*(?:#.*)?$''',
        customize, re.MULTILINE)
    require(customize_values == [PACKAGE],
            f"customize.sh 的 APP_PKG 必须唯一且匹配 APK 包名 {PACKAGE}")
    action = (stage / "action.sh").read_text(encoding="utf-8")
    require('UNINSTALL_SCRIPT=' in action and 'sh "$UNINSTALL_SCRIPT"' in action
            and 'REMOVE_DIR=' in action and '"$REMOVE_DIR/remove"' in action,
            "action.sh 必须调用受限的卸载脚本并标记 Root 管理器移除模块")
    for path in stage.rglob("*.sh"):
        text = path.read_text(encoding="utf-8")
        for old in excluded_apks:
            if old != APK_ENTRY:
                require(old not in text,
                        f"模块源仍引用已排除的旧 APK：{path.relative_to(stage)} -> {old}；请修正源码，不在打包时改写")


def stage_module(stage, apk):
    directories, files = source_entries()
    _, all_files = tree(SOURCE)
    excluded_apks = [name for name in all_files if name.casefold().endswith(".apk")]
    require("module.prop" in files, "module/ 缺少未忽略的根 module.prop")
    original, expected = {}, {}
    for name in directories:
        (stage / name).mkdir(parents=True, exist_ok=True)
    for name in files:
        data = (SOURCE / name).read_bytes()
        original[name] = hashlib.sha256(data).hexdigest()
        if name == "module.prop":
            data = module_prop(data)
        destination = stage / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        expected[name] = hashlib.sha256(data).hexdigest()
    destination = stage / APK_ENTRY
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(apk, destination)
    expected[APK_ENTRY] = sha256(destination)
    for path in stage.rglob("*"):
        name = path.relative_to(stage).as_posix()
        path.chmod(0o755 if path.is_dir() else file_mode(name))
    stage.chmod(0o755)
    stage_dirs, stage_files = tree(stage)
    require(not (REQUIRED - set(stage_files)), f"缺少必需启动/安装文件：{sorted(REQUIRED - set(stage_files))}")
    require(all((stage / name).stat().st_size > 0 for name in REQUIRED), "必需启动/安装文件不能是空文件")
    require([name for name in stage_files if name.casefold().endswith(".apk")] == [APK_ENTRY],
            "stage 中必须且只能有固定路径的唯一 APK")
    require(not any(name.casefold().endswith(".idsig") for name in stage_files), "stage 含 idsig")
    verify_install_references(stage, excluded_apks)
    verify_ui(stage / "assets/ui")
    for name in UI_FILES:
        require(sha256(stage / "assets/ui" / name) == sha256(APP_ASSETS / "ui" / name),
                f"module 与 Android 源码 UI 不同：{name}")
    return original, expected, stage_dirs


def write_zip(stage, temporary, expected, directories):
    with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(set(expected) | set(directories)):
            is_dir = name in directories
            info = zipfile.ZipInfo(name + "/" if is_dir else name)
            info.create_system = 3
            mode = 0o755 if is_dir else file_mode(name)
            info.external_attr = ((stat.S_IFDIR if is_dir else stat.S_IFREG) | mode) << 16
            if is_dir:
                info.external_attr |= 0x10
            info.compress_type = zipfile.ZIP_STORED if is_dir else zipfile.ZIP_DEFLATED
            archive.writestr(info, b"" if is_dir else (stage / name).read_bytes())
    with zipfile.ZipFile(temporary) as archive:
        entries = zip_entries(archive)
        require(set(entries) == set(expected) | set(directories), "ZIP 文件/目录集合与 stage 不同")
        for name, info in entries.items():
            mode = (info.external_attr >> 16) & 0o7777
            require(info.create_system == 3 and mode == (0o755 if info.is_dir() else file_mode(name)),
                    f"ZIP 权限错误：{name} ({mode:04o})")
            if not info.is_dir():
                require(hashlib.sha256(archive.read(info)).hexdigest() == expected[name],
                        f"ZIP 文件内容与输入不符：{name}")
        apks = [name for name, info in entries.items() if not info.is_dir() and name.casefold().endswith(".apk")]
        require(apks == [APK_ENTRY], "ZIP 中 APK 不唯一或路径错误")
        require(not (REQUIRED - set(entries)), "ZIP 中缺少必需文件")
        require(((entries[UPDATE_BINARY].external_attr >> 16) & 0o7777) == 0o755,
                "ZIP update-binary 权限不是0755")
        prop = archive.read("module.prop")
        require(module_prop(prop) == prop, "ZIP 根 module.prop 产品字段不匹配")


def input_path(value):
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--version", required=True, choices=[VERSION])
    parser.add_argument("--code", required=True, choices=[MODULE_CODE])
    parser.add_argument("--apk", required=True, type=input_path,
                        help="已重建的 ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk")
    parser.add_argument("--out", required=True, type=input_path, help="尚不存在的目标 ZIP")
    args = parser.parse_args()
    apk, out = args.apk.absolute(), args.out.absolute()
    check_path(apk)
    require(apk.suffix.casefold() == ".apk", "--apk 必须指向 APK 普通文件")
    require(not any(part.casefold() in FORBIDDEN_PARTS for part in apk.parts),
            "APK 不得来自历史/版本控制目录")
    require(not out.exists() and not out.is_symlink(), f"拒绝覆盖已有输出：{out}")
    require(out.suffix.casefold() == ".zip", "--out 必须使用 .zip 后缀")
    require(not out.resolve().is_relative_to(SOURCE.resolve())
            and not out.resolve().is_relative_to(APP_ASSETS.resolve()), "输出不能位于输入源码树内")
    source_hash = sha256(apk)
    certificate = release_certificate()
    assets = source_assets()
    out.parent.mkdir(parents=True, exist_ok=True)
    check_path(out.parent, directory=True)
    with tempfile.TemporaryDirectory(prefix=f".{out.stem}.stage-", dir=out.parent) as directory:
        temporary_root = Path(directory)
        stage = temporary_root / "module"
        stage.mkdir()
        original, expected, directories = stage_module(stage, apk)
        staged_apk = stage / APK_ENTRY
        require(expected[APK_ENTRY] == source_hash, "复制 APK 期间输入发生变化")
        verify_apk_identity(staged_apk, certificate)
        verify_apk_assets(staged_apk, assets)
        temporary_zip = temporary_root / "package.zip"
        write_zip(stage, temporary_zip, expected, directories)
        _, current = source_entries()
        require(set(current) == set(original), "打包期间 module/ 未忽略文件集合发生变化")
        require(all(sha256(SOURCE / name) == digest for name, digest in original.items()),
                "打包期间 module/ 源文件内容发生变化")
        require(sha256(apk) == source_hash, "打包期间输入 APK 发生变化")
        require(source_assets() == assets, "打包期间 Android assets 源文件发生变化")
        require(release_certificate() == certificate, "打包期间正式版签名基线发生变化")
        digest, size = sha256(temporary_zip), temporary_zip.stat().st_size
        try:
            os.link(temporary_zip, out)
        except FileExistsError as error:
            raise PackageError(f"输出已存在，未覆盖：{out}") from error
        except OSError as error:
            raise PackageError(f"无法原子发布 ZIP（未覆盖目标，不降级为覆盖写入）：{error}") from error
    print(f"OK {out}")
    print(f"sha256={digest}")
    print(f"bytes={size}")
    print(f"files={len(expected)}")
    print(f"apk_sha256={source_hash}")
    print(f"apk_identity={PACKAGE}/{VERSION}/{APK_CODE}")
    print(f"release_certificate_sha256={certificate}")
    print(f"ui_files={len(UI_FILES)}")


if __name__ == "__main__":
    try:
        main()
    except (PackageError, OSError, ValueError, UnicodeError, zipfile.BadZipFile, RuntimeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        sys.exit(1)
