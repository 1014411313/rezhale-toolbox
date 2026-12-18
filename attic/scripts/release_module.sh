#!/usr/bin/env bash
# 打包并发布 HyperOS_XJ：构建 APK → 生成模块 zip → 更新清单 → 提交打标 → 推送 Gitee/GitHub → 建 release 传资产 → 输出可复制的地址。
#
#   scripts/release_module.sh 3.1.67 --notes "变更说明"      # 完整发布
#   scripts/release_module.sh --local                        # 只打包当前版本，不提交、不推送
#   scripts/release_module.sh 3.1.67 --notes "..." --dry-run # 只打印将要执行的动作
#
# 依赖：Bash、git、zip、python3、curl、JDK/SDK；Windows 在 WSL 中运行。
# 首次构建加 --online；发布令牌取自 GITEE_TOKEN/GITHUB_TOKEN 或已配置的 Git credential helper。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GITEE_REPO="${GITEE_REPO:-xiaomirezhale/HyperOS_XJ}"
GITHUB_REPO="${GITHUB_REPO:-1014411313/HyperOS_XJ}"
GITEE_URL="https://gitee.com/${GITEE_REPO}.git"
GITHUB_URL="https://github.com/${GITHUB_REPO}.git"
MODULE_DIR="$ROOT/dist/HyperOS_XJ_New"
PROP="$MODULE_DIR/module.prop"

usage() {
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
    echo '  --online：联网下载首次构建所需依赖；默认使用离线缓存'
    echo '  --check：只检查双仓库及发布环境，不构建、不推送'
}

VERSION=""; NOTES=""; CODE=""; DRY_RUN=0; LOCAL=0; ONLINE=0
while [ $# -gt 0 ]; do
    case "$1" in
        -n|--dry-run) DRY_RUN=1; shift ;;
        --local)      LOCAL=1; shift ;;
        --online)     ONLINE=1; shift ;;
        --check)      exec python3 "$ROOT/scripts/doctor.py" --profile release ;;
        --notes)      [ $# -ge 2 ] || { echo '--notes 缺少说明' >&2; exit 2; }; NOTES="$2"; shift 2 ;;
        --code)       [ $# -ge 2 ] || { echo '--code 缺少数值' >&2; exit 2; }; CODE="$2"; shift 2 ;;
        -h|--help)    usage; exit 0 ;;
        -*)           echo "未知参数: $1" >&2; usage >&2; exit 2 ;;
        *)            [ -z "$VERSION" ] || { echo "只接受一个版本号" >&2; exit 2; }; VERSION="$1"; shift ;;
    esac
done

prop_get() { grep -m1 "^$1=" "$PROP" | cut -d= -f2-; }
CUR_VER="$(prop_get version)"
CUR_CODE="$(prop_get versionCode)"

if [ "$LOCAL" = 1 ] && [ -z "$VERSION" ]; then
    VERSION="$CUR_VER"
fi
[ -n "$VERSION" ] || { echo "缺少版本号（如 3.1.67）" >&2; usage >&2; exit 2; }
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
    echo "版本号格式应为 X.Y.Z，收到: $VERSION" >&2; exit 2; }
for repo in "$GITEE_REPO" "$GITHUB_REPO"; do
    [[ "$repo" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || {
        echo '仓库必须为 owner/repository' >&2; exit 2; }
done
python3 - "$ROOT/state/workspace.json" "$GITEE_URL" "$GITHUB_URL" <<'PY'
import json, sys
source = json.load(open(sys.argv[1], encoding='utf-8'))['repositories']['source']
if (sys.argv[2], sys.argv[3]) != (source['origin'], source['mirror']):
    raise SystemExit('发行目标与源码仓库清单不符，请核对 state/workspace.json；不得向诊断仓库发布')
PY
[ -n "$CODE" ] || { if [ "$LOCAL" = 1 ]; then CODE="$CUR_CODE"; else CODE=$((CUR_CODE + 1)); fi; }
case "$CODE" in ''|*[!0-9]*) echo "versionCode 必须是整数: $CODE" >&2; exit 2 ;; esac
if [ "$LOCAL" = 1 ]; then
    [ "$CODE" -eq "$CUR_CODE" ] && [ "$VERSION" = "$CUR_VER" ] || {
        echo '--local 只打包当前版本，不接受另一个版本或 versionCode' >&2; exit 2; }
else
    [ "$CODE" -gt "$CUR_CODE" ] || { echo "versionCode $CODE 必须大于当前 $CUR_CODE" >&2; exit 2; }
fi

TAG="v$VERSION"
ASSET="rezhale_toolbox_v$VERSION.zip"
if [ "$LOCAL" = 1 ]; then ASSET="热炸了工具箱_v$VERSION.zip"; fi
DATE="$(date +%F)"
[ -n "$NOTES" ] || NOTES="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("notes",""))' "$ROOT/latest.json")"

step() { printf '\n=== %s ===\n' "$*"; }

if [ "$DRY_RUN" = 1 ]; then
    step '干跑：将执行以下动作'
    echo "模块版本      : $CUR_VER($CUR_CODE) → $VERSION($CODE)"
    echo "产物          : dist/$ASSET"
    echo "提交与标签    : 更新 latest.json / state/release.json，commit，tag $TAG"
    echo "推送          : $GITEE_URL 与 $GITHUB_URL 的 master 与 $TAG"
    echo "发布          : 两个仓库各建 release 并附加 $ASSET"
    echo "说明          : $NOTES"
    [ "$LOCAL" = 1 ] && echo "（--local 下只做到生成 zip）"
    exit 0
fi

if [ "$LOCAL" != 1 ]; then
    BRANCH="$(git -C "$ROOT" symbolic-ref --quiet --short HEAD 2>/dev/null)" || {
        echo '正式发布拒绝 detached HEAD；请切换到 master' >&2; exit 2; }
    [ "$BRANCH" = master ] || {
        echo "正式发布只允许在 master 分支，当前为 $BRANCH" >&2; exit 2; }
    git -C "$ROOT" diff --cached --quiet || {
        echo '正式发布拒绝已有暂存改动；请先自行处理 index' >&2; exit 2; }
    UNTRACKED="$(git -C "$ROOT" ls-files --others --exclude-standard -- ToolboxApp dist/HyperOS_XJ_New engine)"
    [ -z "$UNTRACKED" ] || {
        echo '正式发布拒绝发行源码目录中的未跟踪文件；请审查并纳入版本控制后重试' >&2
        printf '%s\\n' "$UNTRACKED" >&2
        exit 2; }
    git -C "$ROOT" rev-parse -q --verify "refs/tags/$TAG" >/dev/null && {
        echo "标签 $TAG 已存在" >&2; exit 2; }
    git -C "$ROOT" config user.name >/dev/null 2>&1 && git -C "$ROOT" config user.email >/dev/null 2>&1 || {
        echo "未配置 git 身份，先执行：" >&2
        echo "  git -C '$ROOT' config --local user.name '<名字>'" >&2
        echo "  git -C '$ROOT' config --local user.email '<邮箱>'" >&2
        exit 2; }
fi

cred_for() {
    local token=""
    case "$1" in
        gitee.com) token="${GITEE_TOKEN:-}" ;;
        github.com) token="${GITHUB_TOKEN:-}" ;;
    esac
    if [ -n "$token" ]; then
        printf '%s' "$token"
    else
        printf 'protocol=https\nhost=%s\n\n' "$1" \
            | GIT_TERMINAL_PROMPT=0 git -C "$ROOT" credential fill 2>/dev/null \
            | sed -n 's/^password=//p'
    fi
}
RELEASE_TMP="$(mktemp -d)"
COMMIT_CREATED=0
cp -p "$PROP" "$RELEASE_TMP/module.prop.bak"
cleanup_release() {
    status=$?
    if [ "$status" -ne 0 ] && [ "$LOCAL" != 1 ] && [ "$COMMIT_CREATED" = 0 ]; then
        cp -p "$RELEASE_TMP/module.prop.bak" "$PROP"
    fi
    rm -r -- "$RELEASE_TMP"
    return "$status"
}
trap cleanup_release EXIT

if [ "$LOCAL" != 1 ]; then
    GT="$(cred_for gitee.com)" || { echo 'Gitee 发布凭据不可用' >&2; exit 1; }
    GH="$(cred_for github.com)" || { echo 'GitHub 发布凭据不可用' >&2; exit 1; }
    [ -n "$GT" ] && [ -n "$GH" ] || { echo '两个源码发行端均需配置发布凭据' >&2; exit 1; }
    cat > "$RELEASE_TMP/askpass" <<'SH'
#!/bin/sh
case "$1" in
    *Username*gitee.com*) printf '%s\n' "$XJ_GITEE_USER" ;;
    *Username*github.com*) printf '%s\n' 'x-access-token' ;;
    *Password*gitee.com*) printf '%s\n' "$GT" ;;
    *Password*github.com*) printf '%s\n' "$GH" ;;
    *) exit 1 ;;
esac
SH
    chmod 700 "$RELEASE_TMP/askpass"
    XJ_GITEE_USER="${GITEE_USERNAME:-${GITEE_REPO%%/*}}"
    GIT_ASKPASS="$RELEASE_TMP/askpass"
    export GT GH XJ_GITEE_USER GIT_ASKPASS
    export GIT_TERMINAL_PROMPT=0 LC_ALL=C
fi

step "1/7 构建并校验 App ($VERSION/$CODE)"
if [ "$LOCAL" != 1 ]; then
    python3 - "$PROP" "$VERSION" "$CODE" <<'PY'
import re, sys
path, ver, code = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(path, encoding='utf-8').read()
text = re.sub(r'^version=.*$', f'version={ver}', text, count=1, flags=re.M)
text = re.sub(r'^versionCode=.*$', f'versionCode={code}', text, count=1, flags=re.M)
open(path, 'w', encoding='utf-8').write(text)
PY
fi
PACKAGE_ARGS=("$VERSION" --asset "$ASSET")
[ "$ONLINE" = 0 ] || PACKAGE_ARGS+=(--online)
[ "$LOCAL" = 0 ] || PACKAGE_ARGS+=(--local)
bash "$ROOT/scripts/package_module.sh" "${PACKAGE_ARGS[@]}"
if [ "$LOCAL" = 1 ]; then
    step "完成（--local）"
    echo "产物: $ROOT/dist/$ASSET"
    exit 0
fi

update_release_metadata() {
step "更新 latest.json 与 state/release.json（资产校验后）"
python3 - "$ROOT/latest.json" "$VERSION" "$CODE" "$DATE" "$NOTES" "$GITEE_REPO" "$GITHUB_REPO" "$TAG" "$ASSET" <<'PY'
import json, sys
path, ver, code, date, notes, grepo, hrepo, tag, asset = sys.argv[1:]
d = json.load(open(path, encoding='utf-8'))
d.update({
    'version': ver, 'versionCode': int(code), 'date': date, 'notes': notes,
    'download': f'https://github.com/{hrepo}/releases/download/{tag}/{asset}',
    'download_gitee': f'https://gitee.com/{grepo}/releases/download/{tag}/{asset}',
    'release': f'https://github.com/{hrepo}/releases/tag/{tag}',
    'release_gitee': f'https://gitee.com/{grepo}/releases/tag/{tag}',
})
d.setdefault('url', '')
open(path, 'w', encoding='utf-8').write(json.dumps(d, ensure_ascii=False, indent=2) + '\n')
PY
python3 - "$ROOT/state/release.json" "$VERSION" "$CODE" "$DATE" "$NOTES" <<'PY'
import json, sys
path, ver, code, date, notes = sys.argv[1:]
d = json.load(open(path, encoding='utf-8'))
changes = [{'id': f'{ver}-{i}', 'title': l.lstrip('- *').strip(), 'status': '已发布'}
           for i, l in enumerate(notes.splitlines(), 1) if l.strip()]
# 需要精确 bug id 时，事后手动改写该条目的 id
d['history'].insert(0, {'version': f'{ver}（{code}，已发布）', 'date': date, 'changes': changes})
open(path, 'w', encoding='utf-8').write(json.dumps(d, ensure_ascii=False, indent=2) + '\n')
PY
LINKS="$ROOT/dist/下载链接_$TAG.txt"
cat > "$LINKS" <<EOF
热炸了工具箱 $TAG 模块包下载

Gitee（国内推荐）：
https://gitee.com/$GITEE_REPO/releases/download/$TAG/$ASSET

GitHub：
https://github.com/$GITHUB_REPO/releases/download/$TAG/$ASSET

本版本发布页：
https://gitee.com/$GITEE_REPO/releases/tag/$TAG
https://github.com/$GITHUB_REPO/releases/tag/$TAG

全部版本（含历史安装包）：
https://gitee.com/$GITEE_REPO/releases
https://github.com/$GITHUB_REPO/releases
EOF
}
# Stage release sources and module content before creating the immutable release tag.
git -C "$ROOT" add -u -- ToolboxApp dist/HyperOS_XJ_New engine
for path in scripts/package_module.sh scripts/package_module.ps1 \
    scripts/release_module.sh scripts/portability_regression.py \
    scripts/package_release_regression.py \
    scripts/charge_control_regression.py scripts/rear_guard_regression.py \
    scripts/battery_idle_regression.py scripts/idle_dispatch_regression.py; do
    [ ! -e "$ROOT/$path" ] || git -C "$ROOT" add -- "$path"
done

step "5/7 提交并打标签 $TAG"
if git -C "$ROOT" diff --cached --quiet; then
    echo "没有需要提交的改动，沿用当前提交打标签"
else
    git -C "$ROOT" commit -q -m "release: $TAG" -m "$NOTES"
fi
git -C "$ROOT" tag -a "$TAG" -m "$TAG"
git -C "$ROOT" log --oneline -1

step "6/7 推送 release tag（master 暂不更新）"
git -C "$ROOT" -c credential.helper= push "$GITEE_URL" "$TAG"
git -C "$ROOT" -c credential.helper= push "$GITHUB_URL" "$TAG"

step "7/7 创建 release 并上传、校验 $ASSET"
ZIP="$ROOT/dist/$ASSET"
python3 -c 'import json,sys;json.dump({"tag_name":sys.argv[1],"name":sys.argv[1],"body":sys.argv[2],"target_commitish":"master","prerelease":False},open(sys.argv[3],"w"),ensure_ascii=False)' "$TAG" "$NOTES" "$RELEASE_TMP/rel-body.json"

curl -fsS --connect-timeout 30 --max-time 900 -o "$RELEASE_TMP"/rel-gitee.json -w 'gitee release http=%{http_code}\n' -X POST \
    -H "Authorization: token $GT" -H 'Content-Type: application/json' \
    --data-binary "@$RELEASE_TMP/rel-body.json" \
    "https://gitee.com/api/v5/repos/$GITEE_REPO/releases"
GID="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("id",""))' "$RELEASE_TMP/rel-gitee.json")"
[ -n "$GID" ] || { echo 'Gitee release 响应缺少 id，未继续上传' >&2; exit 1; }
curl -fsS --connect-timeout 30 --max-time 900 -o "$RELEASE_TMP"/rel-gitee-asset.json -w 'gitee asset   http=%{http_code}\n' -X POST \
    -H "Authorization: token $GT" -F "file=@$ZIP" \
    "https://gitee.com/api/v5/repos/$GITEE_REPO/releases/$GID/attach_files"
python3 - "$RELEASE_TMP/rel-gitee-asset.json" "$ASSET" "$ZIP" <<'PY'
import json, os, sys
d = json.load(open(sys.argv[1]))
assert d.get('name') == sys.argv[2] and d.get('size') == os.path.getsize(sys.argv[3]), 'Gitee 资产校验失败'
PY

if [ -n "$GH" ]; then
    curl -fsS --connect-timeout 30 --max-time 900 -o "$RELEASE_TMP"/rel-github.json -w 'github release http=%{http_code}\n' -X POST \
        -H "Authorization: Bearer $GH" -H 'Accept: application/vnd.github+json' \
        -H 'Content-Type: application/json' --data-binary "@$RELEASE_TMP/rel-body.json" \
        "https://api.github.com/repos/$GITHUB_REPO/releases"
    HGID="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("id",""))' "$RELEASE_TMP/rel-github.json")"
    if [ -n "$HGID" ]; then
        curl -fsS --connect-timeout 30 --max-time 900 -o "$RELEASE_TMP"/rel-github-asset.json -w 'github asset   http=%{http_code}\n' -X POST \
            -H "Authorization: Bearer $GH" -H 'Accept: application/vnd.github+json' \
            -H 'Content-Type: application/zip' --data-binary "@$ZIP" \
            "https://uploads.github.com/repos/$GITHUB_REPO/releases/$HGID/assets?name=$ASSET"
        python3 - "$RELEASE_TMP/rel-github-asset.json" "$ASSET" "$ZIP" <<'PY'
import json, os, sys
d = json.load(open(sys.argv[1]))
assert d.get('name') == sys.argv[2] and d.get('size') == os.path.getsize(sys.argv[3]) and d.get('state') == 'uploaded', 'GitHub 资产校验失败'
PY
    else
        echo "GitHub release 创建失败（Gitee 已发布）" >&2
        exit 1
    fi
else
    echo "GitHub 发布凭据不可用" >&2
    exit 1
fi

step "7/7 资产校验通过后更新 latest 并推送 master"
update_release_metadata
git -C "$ROOT" add -- latest.json state/release.json "$LINKS"
git -C "$ROOT" commit -q -m "release: publish metadata $TAG" -m "$NOTES"
COMMIT_CREATED=1
git -C "$ROOT" -c credential.helper= push "$GITEE_URL" master
git -C "$ROOT" -c credential.helper= push "$GITHUB_URL" master

printf '\n========== 链接文件（纯地址，可跨设备/模型）==========\n'
cat "$LINKS"
printf '\n本机产物：\n  %s\n  %s\n' "$ZIP" "$MODULE_DIR/app/rezhale_toolbox.apk"
