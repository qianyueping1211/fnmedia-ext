# fnmedia-ext 自定义分支说明（qianyueping1211）

本目录只属于自定义分支，不进安装包（`custom/build_local_fpk.py` 打包时排除）。
功能代码按上游原有目录结构放在 `proxy/` 与 `tests/` 中，迁移历史与设计说明见
`custom/docs/1.0.30-功能修改与迁移说明.md`。

## 1. 分支模型

| 分支 / 引用 | 含义 |
|---|---|
| `upstream/*`、上游 tag `vX.Y.Z` | yujian0815/fnmedia-ext 原版，只读，不在上面提交 |
| `custom/v1.0.0` | 1.0.30 本地包的功能，按 v1.0.0 公开源码整理成的 4 个提交（历史参考，不再维护） |
| `custom/v1.4.1-beta.1` | 同一批功能迁移到上游 v1.4.1-beta.1 后的版本（custom.3–32，保留可回退） |
| `custom/v1.4.1` | 以上游 **1.4.1 正式版**为基础合并全部自定义功能（custom.33 起）；另移植上游 beta.27–30 的后台任务强引用修复与订阅导入 500 修复 |
| `custom/v1.4.10` | 以上游 **1.4.10 正式版**为基础合并全部自定义功能（custom.89 起），其余同 `custom/v1.4.2` |
| `custom/v1.4.11` | 以上游 **1.4.11 正式版**为基础合并全部自定义功能（custom.90 起）；修复上游公开构建 `_resolve_if_needed` 孤立 `elif` 语法错误；其余同 `custom/v1.4.2` |
| `custom/v1.4.15` | 以上游 **1.4.15 正式版**为基础合并全部自定义功能（custom.91 起）；继续修复上游公开构建孤立 `elif`；上游「翻页即预热」线路墙预绑定默认关闭，列表深翻预取限 1 窗；其余同 `custom/v1.4.2` |
| `custom/v1.4.16` | 以上游 **1.4.16 正式版**为基础合并全部自定义功能（custom.92 起），其余同 `custom/v1.4.15` |
| `custom/v1.4.20` | 以上游 **1.4.20 正式版**为基础合并全部自定义功能（custom.93 起），其余同 `custom/v1.4.15` |
| `custom/v1.4.36` | 以上游 **1.4.36 正式版**为基础合并全部自定义功能（custom.94 起）；线路墙测速探测默认关闭（待授权）；分片预取自 custom.95 起按用户授权默认开启；其余同 `custom/v1.4.15` |
| `custom/v1.4.46` | 以上游 **1.4.46 正式版**为基础合并全部自定义功能（custom.96 起）；合入竞速内已验活 VOD 清单复用、iOS relay 首个 Range 冷启动等待修复、TS PMT PID 修复、慢图床负缓存与内存峰值治理，海报分域信号量移入单飞内部避免并发重复回源；线路墙测速探测仍默认关闭；其余同 `custom/v1.4.36` |
| `custom/v1.4.73` | 以上游 **1.4.73 正式版**为基础合并全部自定义功能（custom.97 起）；合入安装生命周期等待与日志修复（#168）、固定线路自动下一集（#172）、清缓存搜索信封与片名海报兜底（#173）、红果 iOS relay/设备轮换/低配 NAS 不杀转码与 30s 冷启动（#143）、iOS MKV relay 拖动进度条与边缘等待（#175/#108）、综艺标题季号与固定线路自身集列表修复、`store` 增量索引；上游 1.4.47–1.4.73 新增的详情/墙预热、下一集预取、网页竞速早停、列表页海报预热与 `posterstore` 默认关闭（待授权）；custom.98 起海量库严格按「年份降序 → 热门/影片得分降序」排序、大类聚合优先近两年活跃新源并自动作废旧快照、年份筛选增加 6s 超时保护避免骨架屏无返回；其余同 `custom/v1.4.46` |
| `custom/v1.4.95` | 以上游 **1.4.95 正式版**为基础合并全部自定义功能（custom.103 起）；合入点击海报卡顿与自更新应用中心状态同步（#176）、移动端虚拟库空白与严格卡片修复、红果详情空 data 自动轮换 `device_id`（内核 `1.4.2+fnmedia.1`）、弹幕按展示集号匹配（#151）、新版 iOS App（`com.trim.app.ios`）元数据等待真实时长与大小（#143）、iOS relay/ffprobe HLS 关闭 `extension_picky` 修复 `.jpeg` 伪装分片 502、连接池化与性能索引优化；上游新增的非直放线预解析（`wall_preresolve_enabled`）默认关闭（待授权）；完整保留海量库年份+得分排序、大类活跃新源优先、筛选面板「类型」高段整型 ID 字典注入、综艺选集同日期去重、管理页局域网免登录写鉴权与本地海报缓存；其余同 `custom/v1.4.73` |
| `custom/v1.4.98` | 以上游 **1.4.98 正式版**为基础合并全部自定义功能（custom.104 起）；合入收藏列表在缓存裁剪时回退 `marks.json` 恢复展示（#180）、红果内核检查文案优化（#181）、iOS 中继 Void-padding 阈值放宽（已知真实时长放宽至 75%，兜底时长 35%）与冷启动元数据等待 2s→8s 及就绪播放列表时长回写（#143）；未触碰播放策略，完整保留全部定制功能；其余同 `custom/v1.4.95` |
| `custom/v1.4.8` | 以上游 **1.4.8 正式版**为基础合并全部自定义功能（custom.87 起），其余同 `custom/v1.4.2` |
| `custom/v1.4.7` | 以上游 **1.4.7 正式版**为基础合并全部自定义功能（custom.85 起），其余同 `custom/v1.4.2` |
| `custom/v1.4.6` | 以上游 **1.4.6 正式版**为基础合并全部自定义功能（custom.71 起），其余同 `custom/v1.4.2` |
| `custom/v1.4.5` | 以上游 **1.4.5 正式版**为基础合并全部自定义功能（custom.69 起），其余同 `custom/v1.4.2` |
| `custom/v1.4.2` | 以上游 **1.4.2 正式版**为基础合并全部自定义功能（custom.67 起），含作者 1.4.91 安装包移植的修复与红果短剧（Web 容器，GitHub 公开源码未包含）；保留管理台写操作鉴权（管理员 / 局域网免登录） |
| `custom/main` | 指向「当前在用」的自定义分支，打包和下一次迁移都从这里出发 |

每次上游发版都新建一个 `custom/<上游tag>`，旧分支保留，出问题可随时回到上一版。

自定义提交保持「少而按层次分组」，便于以后 rebase 时定位冲突：

1. `custom: 新增独立功能模块与测试` — 只新增文件，几乎不会冲突；
2. `custom: 接入既有模块` — providers / store / inject / history / charts / client / t4 的小改动；
3. `custom: app 路由与管理页接入` — `app.py`、`admin_ui.py`，冲突主要集中在这里；
4. `custom: 适配既有测试`；
5. `custom: 适配上游 vX` — 每次迁移时为兼容上游新行为追加的修正；
6. `custom: 分支维护工具` — 本目录。

## 2. 发布与插件内更新

插件「关于与更新 → 版本更新」检查的是 **本仓库（qianyueping1211/fnmedia-ext）的 Release**：

- 版本号 `上游版本-custom.N`，比较规则：`1.4.1-beta.1 < …-custom.1 < …-custom.2 < 1.4.1-beta.2`；
- 飞牛应用中心只比较 manifest 版本（三段数字），打包时编码为 `主.次.(补丁×1000+N)`，如
  `1.4.1-beta.1-custom.5` → `1.4.1005`。**N（`custom/REVISION`）是全局递增计数器，迁移上游
  版本时也不归零**，否则飞牛会提示“已有相同/更高版本”；
- 原作者仓库出了新版时只显示黄色提示「需先迁移」，不提供安装按钮，避免被原版覆盖；
- **发布（自动）**：把 `custom/REVISION` 加 1，提交并推送到 `custom/main`。
  GitHub Actions（`.github/workflows/custom-release.yml`）会自动打包、创建 tag 与 Release，
  上传 `.fpk` 和 `.sha256`，约 1 分钟后插件内即可检测到；
- **两个通道**：`custom/RELEASE_CHANNEL` 为 `beta`（默认）时发成**预发布**，只有插件里
  「更新通道」选「测试版」才能检测到；为 `stable` 时直接发正式版；
- **测试版转正式**：把已测好的 tag（如 `v1.4.1-beta.1-custom.9`）写进 `custom/PROMOTE`
  推送，`custom-promote.yml` 会把该预发布改成正式版并设为 Latest（不重新打包，装的就是测过的包）；
- 也可在本地用 `custom/publish_release.sh "更新说明"` 发布（需要 gh 已登录）；
- 上游的 `moo-json.yml` 已限定只在原作者仓库运行，自定义发布不会改写你的 `main`。

## 3. 上游更新后的迁移步骤

```bash
# 一次性：在你本地的 fnmedia-ext 仓库里
git remote add upstream https://github.com/yujian0815/fnmedia-ext   # 已有可跳过

# 每次上游发布新版本后
custom/rebase-upstream.sh            # 默认迁移到上游最新 tag；也可指定：custom/rebase-upstream.sh v1.5.0
#   ↳ 冲突时会停下，按提示解决后：git add … && git rebase --continue
#   ↳ 然后：custom/rebase-upstream.sh --after-rebase v1.5.0   （只跑测试对比）
git branch -f custom/main custom/v1.5.0
echo $(( $(cat custom/REVISION) + 1 )) > custom/REVISION && git commit -am 'custom: 迁移到 v1.5.0'   # 修订号只增不减
git push origin custom/main          # Actions 自动发布 v1.5.0-custom.1，插件内即可更新
```

脚本做的事：拉上游 → 找出 `custom/main` 当前基于哪个上游 tag → 用
`git rebase --onto <新tag> <旧tag>` 只搬运自定义提交 → 打开 `git rerere`（同样的冲突
第二次会自动套用上次的解决方式）→ 跑全量测试并与上游自身测试结果对比，只列出
「本分支新增」的失败 → 额外用**上游原版**的 `test_playback_baseline_242.py` 跑一遍。

测试依赖可直接用仓库内离线 wheelhouse 安装（需要 Python 3.11，与 wheel 匹配）：

```bash
python3.11 -m venv .venv && .venv/bin/pip install --no-index --find-links wheelhouse fastapi httpx uvicorn pillow
PYTHON=.venv/bin/python custom/rebase-upstream.sh
```

> 测试门禁：`PYTHON=.venv/bin/python custom/run_tests.sh`。第 1 级 custom 重点测试必须全绿、
> 无未 await 协程；第 2 级全量测试的失败只能出现在 `custom/test-allowlist.txt`（自定义行为与上游
> 用例冲突的项，每项写明原因与移出条件）或 `custom/upstream-baseline-fails.txt`（上游公开源码
> 原样运行就失败的用例，迁移上游版本时按文件头命令重新生成），出现新失败即阻断。

### 冲突处理约定

- **上游整体重写过的文件**（例如 v1.1 重做了 `admin_ui.py`）：以上游为准，再把本分支的
  TMDb 设置卡片、CSS、JS 函数块补回去。本分支在这些文件里的改动都带 `custom:` 注释或
  `artwork` / `tmdb-artwork` 前缀，便于搜索。
- **函数参数 / 路由前缀清单**（`_aggregate_briefs`、`search_all`、用户解析路径列表等）：
  两边参数合并，不二选一。
- **上游已有同类功能**：同一路由只保留一个入口。上游实现作为兜底，本分支的实现作为
  优先分支挂在入口最前面、拿不到可靠数据时返回 `None` 交回上游（例：
  `person_list` → `_custom_person_list`）。
- **上游新增的契约测试**与本分支行为冲突时，优先保持上游契约，把本分支行为收窄到
  需要的客户端（例：合成季 `can_play` 默认 `None`，只在 Web 详情写入）。
- **播放链路**（`main/preset/seg`、竞速、默认线、故障切换）：先读
  `docs/PLAYBACK_BASELINE.md`，见下文第 4 节的已知偏离。

## 4. 功能对照：哪些上游后来也做了

对比基准：本分支 1.0.30 功能 vs 上游 v1.0.0 → v1.4.1-beta.1（2026-11-24）的代码。

### 3.1 上游已实现（同类功能，实现方式不同）

| 你的功能 | 上游对应实现（版本） | 合并处理 |
|---|---|---|
| TMDb 电影/剧集简介、评分、类型、背景图 | `proxy/tmdb.py` + `proxy/douban.py`：豆瓣为主、TMDB 补图与兜底，仅热门/海量八库（1.2 系列） | 两套并存；本分支已**取消独立 TMDb 设置卡**，剧照/背景/演员统一读取上游「影视元数据（豆瓣 + TMDB）」的开关、API Key 和资源站代理 |
| 演职人员列表 `person/list` | 上游同名路由，豆瓣/TMDB 演员表前 12 人 | 本分支（TMDb credits/aggregate credits，带人物详情 guid）优先，无数据回退上游 |
| 继续观看横版图 | 上游 `inject._backdrop`：TMDB backdrop 或竖海报中心裁 16:9（`posterbadge.landscape`） | 剧集优先本分支单集剧照，其次上游 backdrop，再次上游裁切 |
| TMDb 设置入口 | 上游「关于」页：启用开关 + 豆瓣开关 + API Key + 测试 | 采用上游；旧卡片中的 API 密钥启动时自动迁入上游配置（上游 Key 为空时），读访问令牌不再使用 |
| 缓存管理 | 上游「数据与维护 → 运行缓存管理」 | 本分支剧照/元数据 SQLite 缓存并入该卡片（「TMDB 剧照与元数据」一项），清除不重启、不影响设置与播放记录 |
| 播放记录保存影片/集上下文 | 上游历史快照 `snapshot`（1.0.1-beta.2 精准续播） | 两者都写入：快照 + 本分支 title/year/season/episode 字段 |
| 热榜冷片首次进入无资源、需刷新 | 上游 1.0.1-beta.2：冷片 genres 修正、约 1 秒自动刷出线路；`fast_soft_timeout` + 后台全源兜底 | 本分支「首批严格匹配先展示、慢源继续收集」接在上游快源绑定流程上 |
| Web 季卡不显示集数 / 选集入口 | 上游 season/list 对 Web 补 `can_play=1` 与真实集数 | 合并：Web 端本季无可播集时改为置灰（`can_play=0`） |

### 3.2 上游尚未实现（只有本分支有）

| 功能 | 主要文件 |
|---|---|
| TMDb **单集剧照**（片名+年份+季+集严格匹配），缩略图/高清两档，缓存就绪后卡片自动替换 | `episodeart.py`、`/online/episode-still*`、`/v/api/ext/episode-art/ready` |
| 有界 SQLite 剧照/元数据缓存、独立磁盘线程、清缓存 generation 隔离 | `artcache.py` |
| 剧照请求代理失败退避 + 直连回退（代理取自上游资源站代理） | `episodeart.py` |
| 演员详情页 `person/{guid}`、`person/item/list` | `titlemeta.py` |
| 「第X季」/末尾数字的 TMDb 季名回退匹配（季号 + 播出年份双校验） | `tmdbseries.py` |
| 简介 HTML 标签 / `&nbsp;` / 连续空白清洗（PC 与手机端） | `displaytext.py`、`client.py` |
| **本地飞牛影视资源优先播放**（同账号、同名同年、季集校验，缺集回退在线） | `localplay.py`、`nativeauth.py` |
| 继续观看中本地条目与在线条目去重 | `app.py` `_dedupe_native_continue` |
| 资源站停用后立刻从线路菜单/默认线/竞速中剔除；访问详情时按启用源重新核对 | `sourcechoice.py`、`schedule_visit_source_refresh` |
| 网页自动起播（无显式 line）每次对当前启用源重新竞速、失败按质量顺序回退 | `app.py` `_serve_priority_episode` |
| 热榜卡片「共几季 / 共几集」、`episode_number=0` 不再显示「第 0 集」 | `app.py` `chart_card`、`inject.py` |
| 季播放按钮：有资源至少第 1 集、无资源置灰，季续播取本季最近观看集 | `inject.season_resume/season_play_info` |
| 只读资源状态 `resource-state`、详情只读预览 `detail-preview` | `app.py` |
| 搜索精确标题优先（完整中文片名不再被挤掉） | `app.py` `_search_title_rank` |
| 「动漫新番」改名「热门动漫」 | `charts.py`、`admin_ui.py` |
| 原生 Web 页适配：默认数字选集、背景裁切、2 秒超时单次重试、路由切换取消旧请求（fail-open） | `webdisplay.py` |

## 5. 已知偏离与风险（迁移时请重点看）

0. 本分支移除了「关于与更新」页的「支持项目」打赏卡片（相应修改了上游测试
   `test_about_page_order_without_donation_card`）。上游若调整该卡片，rebase 时这里会冲突，保持删除即可。


1. **播放基线**：已恢复。`line + auto=1` 与手动 `line` 都按 v0.2.42 基线先用该线、不竞速；
   本分支的「按启用源/质量优先级自动选源」只接管**无显式 line** 的网页自动起播。
   `tests/test_playback_baseline_242.py` 与上游原版一致，不得再改测试期望。
2. **一级卡片不再是「线路文件夹」**：本分支把 `_vod_directory_card` 改为直接返回影片卡
   （原实现改名为 `_legacy_vod_directory_card`，只在文件夹详情里使用）。上游 v1.0.0 起的
   「TVBox 式二级线路海报墙」在一级入口因此不出现。
3. `webdisplay.py` 依赖飞牛原生前端 bundle 的代码形态，无法在本地测试环境验证，需要实机看
   PC / 手机浏览器 / fnOS 内嵌窗口。
4. 上游 GitHub 源码是公开剥离版（`features.py` 中 DDUO/ADULT/CATVOD/DRPY/GUARD 全为 False，
   夸克/UC/阿里网盘转存、PanSou、DRPY 等模块文件不在仓库里）。1.0.30 是基于 1.0.0-full 私有完整包
   做的，所以用本分支源码打出的包**不含这些私有能力**；上游 v1.0.1-beta.3 起也已移除 Android/Guard 运行时。
5. 插件内置更新器看到上游新版本时会提示升级；直接点更新会被官方包覆盖、丢失本分支功能。
   请先按第 2 节迁移再安装本地包。
6. **iOS relay 自动换线（custom.6–7）**：上游 relay 没有故障切换。本分支只在自动起播
   （`auto=1`，或换线重定向带的 `af=1`）时：
   - 零成本前置跳过：当前线在坏线记忆中、或其资源站已熔断，就不先启动 ffmpeg，直接按优先级找可用线；
   - 分享/播放页（`/share/<id>` 等）即使记录缺 `resolve` 标记也先解析，解析不出就不交给 ffmpeg，直接换线；
   - ffmpeg 加 `-rw_timeout 10s`，死源尽快失败；等待中失败（还没交付真实字节）当场 302 到新线路，
     并把 play/record 会话改绑到新任务代际；
   - `_find_playable` 改为最多 4 路并发探测，但仍按优先级取第一条可用（不是测速竞速）；
   - `sourcehealth`：连接级失败（DNS/拒连/连接超时）连续 2 次即熔断 3 分钟（普通失败仍是 5 次）。
     这会影响网页端竞速候选排序（死源沉底，不排除）。
   - iOS 自动起播选线时，默认线若是分享/播放页且同资源站有 m3u8 直链线（如 `lzi::liangzi` →
     `lzi::lzm3u8`），从 play/info、stream 起就用直链线（`_ios_direct_sibling`），避免元数据与
     实际文件不一致导致 iOS 收到数据即退出；只影响 iOS，Web/TV 与固定线路卡不变。
   - 音频规格：relay 启动后读本地文件头，若音频是 iPhone 不支持的 AAC 规格（LTP/Main/SSR，
     如量子片源的 AAC-LTP），按资源站记入 `proxy/state/relay_audio_fix.json`，并在未交付真实字节时
     以同一代际重启为“视频直拷 + 音频转 AAC-LC 192k”；之后该资源站一律音频转码。
   手动选线（无 auto/af）不换线，行为与上游一致。测试：`tests/test_ios_relay_failover.py`、
   `tests/test_ios_relay_prefilter.py`。

7. **迁移到上游 1.4.1 正式版（custom.33）的取舍**：
   - 搜索聚合改用上游新流水线（单一 producer + 代际提交，不完整结果只缓存 0.25s）。本分支原来的
     `search_rank` 排序与「空结果不缓存 / 快源按软超时分桶」被上游的「年份+片名精确 > 片名精确 >
     模糊」排序与完整结果缓存取代，相关用例已删除。
   - 榜单绑定保留「精确同名同年先发布」：`_aggregate_briefs(on_progress=…)` 每次快照回调；快源阶段
     传 `wait_complete=True`，在软超时内等齐快源把其余线路并入（上游默认精确命中即返回）。
   - 线路墙仍关闭（`_vod_directory_card` 恒等）；上游新增的在线媒体库「视频分类」目录保留。
   - 停用/删除资源站过滤（`sourcechoice.line_enabled`）识别上游显示名前缀线（红果 Web 容器等），
     按显示名映射回源 id 再判断启用。
   - iOS relay：ffmpeg stderr 改用上游管道收集（`j["stderr_tail"]`），`_relay_err_tail` 优先读它；
     `_spawn_relay_prewarm` 转调上游 `_relay_spawn_background`（失败壳落地清理）；小雅/盘搜手动占位线
     不参与停用源过滤；音频 AAC-LTP 修复仅在上游编码参数为纯 `-c copy` 时追加 `-c:a aac`。
   - 详情访问的「来源复查」：搜索 producer 完整提交后视为已复查，避免刚搜完又扇出一次。
   - 另移植上游 beta.27–30：后台任务强引用 `_bg_task`（app/catalog）、订阅 URL 导入 500 修复。
