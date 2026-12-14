#!/usr/bin/env bash
# 打包并发布自定义版本到 qianyueping1211/fnmedia-ext 的 GitHub Release，
# 插件内「关于与更新 → 版本更新」即可检测并一键安装。
#
# 用法：custom/publish_release.sh ["本次更新说明"]
#   - 版本号 = 上游 VERSION + -custom.<custom/REVISION>，发布前请先把 REVISION 加 1 并提交；
#   - 需要 gh 已登录且对仓库有写权限（gh auth status）；
#   - custom/RELEASE_CHANNEL=beta 时发成预发布（仅「测试版」通道可见），stable 时发正式版。
set -euo pipefail
REPO="qianyueping1211/fnmedia-ext"
cd "$(git rev-parse --show-toplevel)"

git diff --quiet && git diff --cached --quiet || { echo "工作区有未提交修改，先提交" >&2; exit 1; }
PY="${PYTHON:-python3}"
UP="$(awk 'NR==1{print $1}' VERSION)"
REV="$(tr -d '[:space:]' < custom/REVISION)"
VER="${UP}-custom.${REV}"
TAG="v${VER}"
CH="$(tr -d '[:space:]' < custom/RELEASE_CHANNEL 2>/dev/null || echo beta)"
if [ "$CH" = "stable" ]; then PRE=false; LATEST=true; TITLE="$TAG"; else PRE=true; LATEST=false; TITLE="${TAG}（测试版）"; fi
FPK="dist/fnmedia-ext-${VER}.fpk"

if gh api "repos/${REPO}/releases/tags/${TAG}" >/dev/null 2>&1; then
  echo "Release ${TAG} 已存在；请先把 custom/REVISION 加 1 并提交" >&2; exit 1
fi

"$PY" custom/build_local_fpk.py --out dist
[ -f "$FPK" ] && [ -f "$FPK.sha256" ] || { echo "打包产物缺失" >&2; exit 1; }

git fetch -q "${REMOTE:-origin}" --tags 2>/dev/null || true
PREV="$(git tag -l 'v*-custom.*' --sort=-v:refname | head -n1)"
NOTES="${1:-}"
{
  echo "自定义版本：上游 v${UP} + 本分支功能（修订 ${REV}）。"
  [ -n "$NOTES" ] && { echo; echo "$NOTES"; }
  echo; echo "本次提交："
  if [ -n "$PREV" ]; then git log --format='- %s' "${PREV}..HEAD" -- . ':!custom/REVISION'
  else git log --format='- %s' "v${UP}..HEAD"; fi
  echo; echo "源码分支：https://github.com/${REPO}/tree/custom/main"
} > dist/release-notes.md

# 提交必须已在远程分支上；tag 由 GitHub 在创建 Release 时生成（target_commitish）。
SHA="$(git rev-parse HEAD)"
gh api "repos/${REPO}/commits/${SHA}" --jq .sha >/dev/null 2>&1 || {
  echo "HEAD ${SHA} 还没推送到 ${REPO}，先 git push" >&2; exit 1; }

ID="$(gh api "repos/${REPO}/releases" -X POST \
  -f tag_name="$TAG" -f target_commitish="$SHA" -f name="$TITLE" -F prerelease=$PRE -F draft=false \
  -f make_latest=$LATEST -F body=@dist/release-notes.md --jq .id)"
for f in "$FPK" "$FPK.sha256"; do
  gh api -X POST -H "Content-Type: application/octet-stream" \
    "https://uploads.github.com/repos/${REPO}/releases/${ID}/assets?name=$(basename "$f")" \
    --input "$f" --jq '.name + "  " + (.size|tostring)'
done
git fetch -q "${REMOTE:-origin}" --tags 2>/dev/null || true
echo "已发布：https://github.com/${REPO}/releases/tag/${TAG}"
