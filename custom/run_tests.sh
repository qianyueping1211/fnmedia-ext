#!/usr/bin/env bash
# custom 分支两级测试门禁。
#   第 1 级：custom 重点测试不得出现白名单外失败，且不得出现未 await 协程 / 未消费任务异常；
#   第 2 级：全量测试的失败只允许出现在 custom/test-allowlist.txt 中，出现新失败即阻断。
# 用法：PYTHON=.venv/bin/python custom/run_tests.sh   （需要 Python 3.11 + wheelhouse 依赖）
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"
PY="${PYTHON:-python3}"
OUT="$(mktemp -d)"
FOCUS=(test_playback_baseline_242 test_priority_playback test_local_playback test_source_choice_virtual
       test_vod_line_folders test_cold_stream_list test_resource_state test_detail_preview
       test_title_metadata test_tmdb_binding test_episode_art test_episode_display_cache
       test_tmdb_series_seasons test_description_display test_art_settings test_updater_custom
       test_season_play_button test_search_counts test_chart_presentation test_chart_discovery
       test_resource_read_retry test_visit_sources test_poster_layout
       test_ios_relay_failover test_ios_relay_prefilter test_ios_relay_audio_fix test_single_line_quality test_history_delete_show test_chart_movie_kind test_episode_still_fallback test_artwork_concurrency test_hidden_titles test_admin_probe test_agg_cache_negative test_variety_main_only test_source_choice_alias test_hot_lib_no_categories test_admin_lan_bypass test_ext_episodes test_variety_dated_episodes test_resource_shape test_metadata_local_reuse test_hot_first_sort test_ethics_per_account test_exec_bits test_decade_filter test_douban_hot test_catalog_cold_play_kick test_appcenter_upgrade test_cms_compat test_hongguo_port test_fine_poster_kick test_catalog_title_dedupe test_poster_local_cache test_catalog_fetch_fill test_catalog_page_refresh test_fill_play_meta test_supervise_recover test_audit_fixes_custom test_catalog_coarse_latest test_custom_1415_merge test_web_episode_type_store test_custom_1436_gates test_custom_1473_gates test_chart_discovery test_description_display test_search_counts)

echo "== 环境"
echo "commit:   $(git rev-parse --short HEAD) ($(git describe --tags --abbrev=0 2>/dev/null || echo '?') 基线)"
"$PY" - <<'PY'
import sys, importlib.metadata as m
print("python:  ", sys.version.split()[0])
for name in ("fastapi", "starlette", "httpx", "pydantic", "uvicorn"):
    try: print(f"{name:9s}", m.version(name))
    except Exception: print(f"{name:9s} (未安装)")
PY

status=0
echo "== 第 1 级：custom 重点测试（不得出现白名单外失败）"
mods=(); for t in "${FOCUS[@]}"; do mods+=("tests.$t"); done
FNM_STATE_DIR="$(mktemp -d)" PYTHONUTF8=1 "$PY" -X dev -W default -m unittest "${mods[@]}" >"$OUT/focus.log" 2>&1
focus_rc=$?
tail -3 "$OUT/focus.log"
# test_admin_ui_features 中的私有页面用例按白名单放行，其余必须通过
focus_fail="$(grep -E '\.\.\. (FAIL|ERROR)$|^(FAIL|ERROR): ' "$OUT/focus.log" | sed -E 's/^(FAIL|ERROR): //; s/ \.\.\. (FAIL|ERROR)$//' | sort -u)"
allowed="$(cat <(cut -d'|' -f1 custom/test-allowlist.txt) custom/upstream-baseline-fails.txt | grep -v '^#' | sed -E 's/[[:space:]]+$//; s/\(test_/(tests.test_/' | sort -u)"
unexpected="$(comm -23 <(echo "$focus_fail" | sed '/^$/d') <(echo "$allowed"))"
if [ -n "$unexpected" ]; then echo "!! 重点测试失败："; echo "$unexpected"; status=1; fi
if grep -qE "never awaited|Task exception was never retrieved" "$OUT/focus.log"; then
  echo "!! 重点测试出现未 await 协程或未消费任务异常："
  grep -E "never awaited|Task exception was never retrieved" "$OUT/focus.log" | sort | uniq -c
  status=1
fi
[ $focus_rc -ne 0 ] && [ -z "$unexpected" ] && echo "（重点测试中仅有白名单内的私有页面用例失败）"

echo "== 白名单复核日期"
"$PY" - <<'PY'
import datetime
today = datetime.date.today()
old = []
for line in open("custom/test-allowlist.txt", encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    parts = [p.strip() for p in line.split("|")]
    try:
        when = datetime.date.fromisoformat(parts[3])
    except (IndexError, ValueError):
        old.append(("缺少日期", parts[0][:80])); continue
    if (today - when).days > 90:
        old.append((parts[3], parts[0][:80]))
if old:
    print("提醒：以下白名单项超过 90 天未复核：")
    for when, name in old: print(" ", when, name)
else:
    print("白名单均在 90 天内复核过")
PY

echo "== 第 2 级：全量测试 vs 白名单 + 上游基线"
FNM_STATE_DIR="$(mktemp -d)" TMPDIR="$(mktemp -d)" PYTHONUTF8=1 "$PY" -m unittest discover -s tests -v >"$OUT/full.log" 2>&1
tail -3 "$OUT/full.log"
# 用结尾汇总里的 "FAIL: <id>" 行（带 docstring 的用例在 -v 行内只显示 docstring）
grep -E '^(FAIL|ERROR): ' "$OUT/full.log" | sed -E 's/^(FAIL|ERROR): //; s/[[:space:]]+$//' | sort -u >"$OUT/full.fail"
cat <(cut -d'|' -f1 custom/test-allowlist.txt) custom/upstream-baseline-fails.txt | grep -v '^#' | sed -E 's/[[:space:]]+$//' | sed '/^$/d' | sort -u >"$OUT/allow"
new="$(comm -23 "$OUT/full.fail" "$OUT/allow")"
stale="$(comm -13 "$OUT/full.fail" "$OUT/allow")"
echo "失败 $(wc -l <"$OUT/full.fail") 项，白名单 $(wc -l <"$OUT/allow") 项"
if [ -n "$new" ]; then echo "!! 白名单之外的新失败："; echo "$new"; status=1; fi
if [ -n "$stale" ]; then echo "提示：以下白名单项已通过，可从白名单移除："; echo "$stale"; fi
echo "日志目录：$OUT"
[ $status -eq 0 ] && echo "== 门禁通过" || echo "== 门禁未通过"
exit $status
