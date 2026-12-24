#!/usr/bin/env bash
# 把本分支（custom/main）的自定义提交迁移到上游新版本上。
#
# 用法：custom/rebase-upstream.sh [上游 tag，默认取上游最新 tag]
#
# 过程：
#   1. 拉取上游 yujian0815/fnmedia-ext 的提交和 tag；
#   2. 自动找出 custom/main 当前所基于的上游 tag（旧基线）；
#   3. 从 custom/main 新建 custom/<新tag> 分支，并把自定义提交 rebase 到新 tag；
#   4. 打开 git rerere：以前解决过的同类冲突会被自动复用；
#   5. rebase 成功后跑全量测试，并与上游自身的测试结果对比，只报告「本分支新增」的失败；
#   6. 你确认无误后，再手动执行  git branch -f custom/main custom/<新tag>  并推送。
#
# 遇到冲突时脚本会停下：按提示解决 → git add → git rebase --continue，
# 然后重新运行本脚本并加 --after-rebase 只做测试对比。
set -euo pipefail

UPSTREAM_URL="https://github.com/yujian0815/fnmedia-ext"
PY="${PYTHON:-python3}"
cd "$(git rev-parse --show-toplevel)"

git remote get-url upstream >/dev/null 2>&1 || git remote add upstream "$UPSTREAM_URL"
git config rerere.enabled true
git config rerere.autoupdate true
git config merge.conflictstyle diff3

AFTER=0
if [ "${1:-}" = "--after-rebase" ]; then AFTER=1; shift; fi

git fetch upstream --tags --prune

NEW_TAG="${1:-$(git tag -l 'v*' --sort=-v:refname --merged upstream/main | head -n1)}"
[ -n "$NEW_TAG" ] || { echo "找不到上游 tag" >&2; exit 1; }
NEW_BRANCH="custom/${NEW_TAG}"

run_compare() {
  echo "== 运行测试：上游 ${NEW_TAG} vs 本分支 ${NEW_BRANCH}"
  local tmp; tmp="$(mktemp -d)"
  git worktree add -q "$tmp/up" "$NEW_TAG"
  ( cd "$tmp/up" && $PY -m unittest discover -s tests -v >"$tmp/up.log" 2>&1 || true )
  ( $PY -m unittest discover -s tests -v >"$tmp/mine.log" 2>&1 || true )
  grep -E '\.\.\. (FAIL|ERROR)$' "$tmp/up.log"   | sort >"$tmp/up.fail"   || true
  grep -E '\.\.\. (FAIL|ERROR)$' "$tmp/mine.log" | sort >"$tmp/mine.fail" || true
  echo "上游自身失败: $(wc -l <"$tmp/up.fail")  本分支失败: $(wc -l <"$tmp/mine.fail")"
  echo "== 本分支新增的失败（需要处理）："
  comm -13 "$tmp/up.fail" "$tmp/mine.fail" || true
  echo "== 上游原版播放基线测试跑在本分支上："
  git show "${NEW_TAG}:tests/test_playback_baseline_242.py" >"$tmp/test_upstream_baseline.py"
  ( cd tests && cp "$tmp/test_upstream_baseline.py" ./_upstream_baseline_tmp.py && \
    $PY -m unittest _upstream_baseline_tmp 2>&1 | tail -4; rm -f _upstream_baseline_tmp.py ) || true
  git worktree remove --force "$tmp/up"
  echo "完整日志: $tmp/mine.log"
}

if [ "$AFTER" -eq 1 ]; then run_compare; exit 0; fi

git diff --quiet && git diff --cached --quiet || { echo "工作区有未提交修改，先提交或 stash" >&2; exit 1; }
git rev-parse -q --verify custom/main >/dev/null || { echo "缺少 custom/main 分支" >&2; exit 1; }

OLD_BASE="$(git merge-base custom/main "$NEW_TAG")"
OLD_TAG="$(git describe --tags --exact-match "$OLD_BASE" 2>/dev/null || echo "$OLD_BASE")"
echo "旧基线: $OLD_TAG   新基线: $NEW_TAG   自定义提交数: $(git rev-list --count "$OLD_BASE"..custom/main)"
if [ "$(git rev-parse "$OLD_BASE^{commit}")" = "$(git rev-parse "$NEW_TAG^{commit}")" ]; then
  echo "custom/main 已基于 $NEW_TAG，无需迁移。"; exit 0
fi

git checkout -B "$NEW_BRANCH" custom/main
if ! git rebase --onto "$NEW_TAG" "$OLD_BASE" "$NEW_BRANCH"; then
  cat <<EOF

!! rebase 出现冲突（rerere 已自动套用能复用的历史解决）。
   处理原则见 custom/README.md「冲突处理约定」：
     - 上游重写过的文件（如 admin_ui.py）以上游为准，再把本分支的块补回去；
     - 参数/路由清单类冲突两边合并；
     - 播放链路冲突先看 docs/PLAYBACK_BASELINE.md，再决定取舍。
   解决后：git add <文件> && git rebase --continue
   全部完成后：custom/rebase-upstream.sh --after-rebase $NEW_TAG
EOF
  exit 3
fi
run_compare
echo
echo "确认无误后："
echo "  git branch -f custom/main $NEW_BRANCH"
echo "  git push origin $NEW_BRANCH && git push -f origin custom/main"
echo "  python3 custom/build_local_fpk.py   # 生成本地安装包"
