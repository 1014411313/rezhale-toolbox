#!/usr/bin/env python3
"""打包「K5 + 新界面」模块（当前发行布局）。

模块树：
  module.prop
  META-INF/com/google/android/{update-binary,update-script}
  customize.sh / service.sh / post-fs-data.sh / uninstall.sh   ← 本仓库新写的薄壳脚本
  core/                                                          ← K5 本体（原样，不改；K5 脚本默认 MODDIR 就是 core）
  app/rezhale_toolbox.apk                                        ← 新界面 APK

约定：
  - K5 目录名固定 k5/；App 侧执行脚本会同时兼容 k5/ 与 core/；
  - 只有一个 APK；不允许符号链接；脚本必须 755；module.prop 644；
  - 列出实际内容与校验和，便于装机前核对。

用法：
  python3 tools/package_k5app.py --version 4.0.0 \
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
SCRIPTS = ROOT / "tools" / "module_scripts"      # 薄壳脚本
K5 = ROOT / "attic" / "k5"
UPDATE_BINARY = ROOT / "attic" / "dist" / "HyperOS_XJ_New" / "META-INF" / "com" / "google" / "android" / "update-binary"

REQUIRED = (
    "module.prop", "customize.sh", "service.sh", "action.sh", "post-fs-data.sh", "uninstall.sh",
    "META-INF/com/google/android/update-binary",
    "app/rezhale_toolbox.apk",
    "core/init.sh", "core/service.sh", "core/stop.sh",
    "core/lib/common.sh", "core/lib/battery.sh",
    "core/scripts/thermal_core.sh", "core/scripts/charge_power.sh",
    "core/assets/defaults/default_settings.json", "core/config/battery.conf",
)


def stage_module(stage: Path, version: str, code: str, apk: Path):
    (stage / "META-INF/com/google/android").mkdir(parents=True, exist_ok=True)
    (stage / "app").mkdir(parents=True, exist_ok=True)

    (stage / "module.prop").write_text(
        "id=rezhale_toolbox\n"
        "name=热炸了工具箱\n"
        f"version={version}\n"
        f"versionCode={code}\n"
        "author=小米热炸了 ｜ 动态温控 K5（AxiaojiuY）｜ 解容工具箱 听夜风1337 ｜ FreePPS（Seyud）\n"
        f"description=热炸了工具箱 {version} ｜ 新界面 + K5 温控/充电/电池 + 背屏卡片\n",
        encoding="utf-8",
    )

    for name in ("customize.sh", "service.sh", "action.sh", "post-fs-data.sh", "uninstall.sh"):
        src = SCRIPTS / name
        if not src.is_file():
            sys.exit(f"缺少模块脚本：{src}")
        shutil.copy2(src, stage / name)

    if not UPDATE_BINARY.is_file():
        sys.exit(f"缺少安装器 update-binary：{UPDATE_BINARY}")
    shutil.copy2(UPDATE_BINARY, stage / "META-INF/com/google/android/update-binary")
    (stage / "META-INF/com/google/android/update-script").write_text("#!/sbin/sh\n", encoding="utf-8")

    if not K5.is_dir():
        sys.exit(f"缺少 K5 本体：{K5}")
    shutil.copytree(K5, stage / "core")
    # K5 自带更新日志不属于发行内容
    for junk in ("core/assets/更新日志.log",):
        p = stage / junk
        if p.exists():
            p.unlink()

    shutil.copy2(apk, stage / "app/rezhale_toolbox.apk")

    for p in stage.rglob("*"):
        if p.is_symlink():
            sys.exit(f"发行树包含符号链接：{p.relative_to(stage)}")
    apks = [p.relative_to(stage).as_posix() for p in stage.rglob("*.apk")]
    if apks != ["app/rezhale_toolbox.apk"]:
        sys.exit(f"模块树 APK 不唯一：{apks}")

    for p in stage.rglob("*"):
        if p.is_dir():
            p.chmod(0o755)
        elif p.suffix == ".sh" or p.name == "update-binary" or p.as_posix() == "core/bin/freepps":
            p.chmod(0o755)
        else:
            p.chmod(0o644)


def zip_stage(stage: Path, out: Path):
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(stage.rglob("*")):
            rel = p.relative_to(stage).as_posix()
            if p.is_dir():
                info = zipfile.ZipInfo(rel + "/")
                info.create_system = 3
                info.external_attr = (stat.S_IFDIR | 0o755) << 16
                info.compress_type = zipfile.ZIP_STORED
                z.writestr(info, b"")
            else:
                info = zipfile.ZipInfo(rel)
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | (p.stat().st_mode & 0o777)) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, p.read_bytes())


def verify(out: Path):
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        missing = [n for n in REQUIRED if n not in names]
        if missing:
            sys.exit(f"包内缺少必需文件：{missing}")
        apks = [n for n in names if n.endswith(".apk")]
        if apks != ["app/rezhale_toolbox.apk"]:
            sys.exit(f"包内 APK 不唯一：{apks}")
        mode = (z.getinfo("META-INF/com/google/android/update-binary").external_attr >> 16) & 0o777
        if mode != 0o755:
            sys.exit(f"update-binary 权限异常：{oct(mode)}")
        if z.getinfo("app/rezhale_toolbox.apk").file_size < 100_000:
            sys.exit("APK 体积异常（疑似未构建）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--code", default="")
    ap.add_argument("--apk", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    apk = Path(args.apk)
    if not apk.is_absolute():
        apk = ROOT / apk
    if not apk.is_file():
        sys.exit(f"APK 不存在：{apk}")
    code = args.code or args.version.replace(".", "")
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out

    with tempfile.TemporaryDirectory(prefix="xj-k5app-") as tmp:
        stage = Path(tmp) / "module"
        stage.mkdir()
        stage_module(stage, args.version, code, apk)
        zip_stage(stage, out)
        verify(out)

    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    with zipfile.ZipFile(out) as z:
        count = len(z.namelist())
    print(f"OK {out.relative_to(ROOT)}")
    print(f"  版本 {args.version} / {code}   条目 {count}   体积 {out.stat().st_size // 1024} KB")
    print(f"  sha256 {digest}")


if __name__ == "__main__":
    main()