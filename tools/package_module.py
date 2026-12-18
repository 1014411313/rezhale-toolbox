#!/usr/bin/env python3
"""按白名单组装可刷入的模块 ZIP。

模块树 = 外壳（META-INF / customize.sh / service.sh / post-fs-data.sh / uninstall.sh
/ action.sh / module.prop / default_settings*.json / backdrop / licenses / app）
        + engine/（模块自身的命令入口与自愈脚本）
        + core/（K5 本体：assets、bin、lib、scripts、init.sh、service.sh、stop.sh、module.prop、config）

禁止出现：assets/ui、webroot、hyperosui、source_snapshot、第二份 APK、符号链接。

用法：
  python3 tools/package_module.py --version 4.0.0 \
      --apk ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk \
      --out dist/热炸了工具箱_v4.0.0_模块.zip
"""
import argparse
import hashlib
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHELL = ROOT / "attic" / "dist" / "HyperOS_XJ_New"      # 模块外壳（已清理过的底座）
ENGINE = ROOT / "attic" / "engine"                       # 模块命令入口
K5 = ROOT / "attic" / "k5"                               # K5 本体

SHELL_ENTRIES = (
    "META-INF", "customize.sh", "service.sh", "post-fs-data.sh",
    "uninstall.sh", "action.sh", "default_settings.json", "default_settings.mtk.json",
    "backdrop", "licenses",
)
ENGINE_FILES = (
    "boot.sh", "xjctl.sh", "xjdaemon.sh",
    "lib/env.sh", "lib/data.sh", "lib/rear.sh", "lib/dtbo.sh", "lib/diag.sh",
)
K5_DIRS = ("assets/baa", "assets/defaults", "assets/hyperos", "assets/profiles",
           "assets/thermal", "bin", "lib", "scripts")
K5_FILES = ("init.sh", "service.sh", "stop.sh", "module.prop", "config/battery.conf")
BLOCKED = ("assets/ui", "webroot", "hyperosui", "source_snapshot")


def copy_file(src: Path, dst: Path):
    if not src.is_file():
        sys.exit(f"缺失文件：{src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def copy_tree(src: Path, dst: Path):
    if not src.is_dir():
        sys.exit(f"缺失目录：{src}")
    shutil.copytree(src, dst, dirs_exist_ok=True)


def build_stage(stage: Path, version: str, code: str, apk: Path):
    for name in SHELL_ENTRIES:
        src = SHELL / name
        if src.is_dir():
            copy_tree(src, stage / name)
        elif src.is_file():
            copy_file(src, stage / name)
        else:
            sys.exit(f"底座缺少条目：{name}")

    for name in ENGINE_FILES:
        copy_file(ENGINE / name, stage / "engine" / name)

    for name in K5_DIRS:
        copy_tree(K5 / name, stage / "core" / name)
    for name in K5_FILES:
        copy_file(K5 / name, stage / "core" / name)

    (stage / "module.prop").write_text(
        "id=rezhale_toolbox\n"
        "name=热炸了工具箱\n"
        f"version={version}\n"
        f"versionCode={code}\n"
        "author=小米热炸了\n"
        "description=热炸了工具箱 4.0 ｜ 新界面（高透玻璃）+ K5 温控/充电/电池 + 背屏卡片\n",
        encoding="utf-8",
    )

    copy_file(apk, stage / "app" / "rezhale_toolbox.apk")

    # 安全检查
    for blocked in BLOCKED:
        if (stage / "core" / blocked).exists():
            sys.exit(f"底层树包含禁止目录：core/{blocked}")
    apks = [p for p in stage.rglob("*.apk")]
    if [p.relative_to(stage).as_posix() for p in apks] != ["app/rezhale_toolbox.apk"]:
        sys.exit(f"模块树 APK 数量不符：{[p.as_posix() for p in apks]}")
    for p in stage.rglob("*"):
        if p.is_symlink():
            sys.exit(f"发行树包含符号链接：{p.relative_to(stage)}")

    # 权限：脚本可执行，其余 644
    for p in stage.rglob("*"):
        if p.is_dir():
            p.chmod(0o755)
        elif p.suffix == ".sh" or p.name == "update-binary" or p.as_posix().endswith("core/bin/freepps"):
            p.chmod(0o755)
        else:
            p.chmod(0o644)


def zip_stage(stage: Path, out: Path):
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    entries = sorted(stage.rglob("*"))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in entries:
            rel = path.relative_to(stage).as_posix()
            if path.is_dir():
                info = zipfile.ZipInfo(rel + "/")
                info.external_attr = (stat.S_IFDIR | 0o755) << 16
                info.compress_type = zipfile.ZIP_STORED
                z.writestr(info, b"")
            else:
                info = zipfile.ZipInfo(rel)
                info.external_attr = (stat.S_IFREG | (path.stat().st_mode & 0o777)) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, path.read_bytes())


def verify(out: Path):
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        required = {
            "module.prop", "customize.sh", "service.sh", "post-fs-data.sh", "uninstall.sh",
            "META-INF/com/google/android/update-binary", "app/rezhale_toolbox.apk",
            "core/init.sh", "core/scripts/thermal_core.sh", "core/scripts/charge_power.sh",
            "engine/xjctl.sh",
        }
        missing = sorted(required - names)
        if missing:
            sys.exit(f"包内缺少必需文件：{missing}")
        apk_entries = [n for n in names if n.endswith(".apk")]
        if apk_entries != ["app/rezhale_toolbox.apk"]:
            sys.exit(f"包内 APK 不唯一：{apk_entries}")
        info = z.getinfo("META-INF/com/google/android/update-binary")
        mode = (info.external_attr >> 16) & 0o777
        if mode != 0o755:
            sys.exit(f"update-binary 权限不是 755：{oct(mode)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--code", default="")
    ap.add_argument("--apk", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    apk = (ROOT / args.apk).resolve() if not Path(args.apk).is_absolute() else Path(args.apk)
    if not apk.is_file():
        sys.exit(f"APK 不存在：{apk}")
    version = args.version
    code = args.code or version.replace(".", "")

    with tempfile.TemporaryDirectory(prefix="xj-module-") as tmp:
        stage = Path(tmp) / "module"
        stage.mkdir()
        build_stage(stage, version, code, apk)
        out = (ROOT / args.out).resolve() if not Path(args.out).is_absolute() else Path(args.out)
        zip_stage(stage, out)
        verify(out)
        digest = hashlib.sha256(out.read_bytes()).hexdigest()
        count = sum(1 for _ in zipfile.ZipFile(out).namelist())
        print(f"OK {out.relative_to(ROOT)}")
        print(f"  版本 {version} / {code}  条目 {count}  体积 {out.stat().st_size // 1024} KB")
        print(f"  sha256 {digest}")


if __name__ == "__main__":
    main()