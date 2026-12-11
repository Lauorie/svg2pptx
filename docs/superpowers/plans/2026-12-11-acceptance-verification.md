# svg-to-pptx 上线验收 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用外部工具和留出数据证明 `svgpptx` 的产物在真 PowerPoint / WPS 里是对的；一条命令产出把三类证据分开列的验收报告。

**Architecture:** 转换器 `src/svgpptx/` 不加功能。新增一个不随产品发布的验收包 `acceptance/`（校验、渲染、度量、报告），一个只在 Windows 上运行的子包 `acceptance/win/`（驱动真 PowerPoint 和 WPS），以及按特性表组织的测试。所有门槛只从 `acceptance/thresholds.toml` 读取。

**Tech Stack:** Python 3.13、pytest、hypothesis、coverage.py、mutmut、Playwright(Chromium headless shell)、scikit-image、lxml(XSD)、.NET SDK + DocumentFormat.OpenXml（用户目录安装，不需要 root）、strace；Windows 侧 pywin32 + pywinauto。

**Spec:** `docs/superpowers/specs/2026-12-11-acceptance-spec.md`（用户 2026-12-11 给的 15 条原文，Task 0 落盘）

## Global Constraints

- 目标是加深验证，不是增加功能。没有证据支持的"已完成"不算完成。
- 阈值见 `acceptance/thresholds.toml`；`frozen = true` 之后不许为了通过而改。
- LibreOffice 的结果永远只进"只在 LibreOffice 里看过"一栏，不得计入任何门槛。
- 现有 50 张只当开发集；成绩只认留出集；留出集被看过并据此修过之后作废，换新一批复验。
- 并行不超过 8 进程；重任务 `nice -n 10 ionice -c2 -n7`，可能吃内存的加 `systemd-run --user --scope -p MemoryMax=`；启动前看 `free -g`。超过 20 分钟的任务定时查看并汇报。
- 发现的问题修到底，不列成已知限制。"不支持"的特性必须有显式告警和证明告警存在的测试，不允许静默丢内容。
- 变异 / 关修复一律在源码副本上做，绝不原地改 `src/`（2026-12-11 已出过一次：变异脚本被中断，`prepare.py` 少了一行留在了工作区）。
- 代码规范按 `~/.claude/rules/coding-style.md`：单文件 ≤ 400 行、类型标注、logger 不用 print、frozen dataclass。
- 对外动作（向上游提 issue、公开仓库）只起草，等用户确认后再发。

## Review Focus

规格没点名、但最可能让学生踩到的五类情况，各自钉在所属任务的测试里：

1. **学生电脑上没有 SVG 用的字体** → 文字换行、溢出、压住别的对象。Task 7 在 Windows 上记录每个文本框实际生效的字体，并在"缺字体"条件下再导出一轮，文本框 IoU 门槛同样适用。
2. **尺寸和单位的边界**：没有 `viewBox`、`width="100%"`、mm/pt 单位、极大或极小画布、负坐标。Task 2 的特性表有"画布与单位"一组，每格一条测试，断言幻灯片尺寸和对象位置。
3. **中日韩、组合字符、emoji、从右到左文字** 的召回率归一规则。Task 6 的 `text_recall` 单元测试含这四类。
4. **不同版本的 Office / WPS / Mac 版 PowerPoint**。Task 7 把版本号写进结果；报告的"已用外部工具证实"一栏必须写明是哪个版本证实的，其余版本列入"未验证"。
5. **目标目录的异常**：只读、磁盘满、两个进程写同一个目标。Task 9 的性质测试覆盖，断言返回 `OUTPUT_NOT_WRITABLE` 且无残留。

---

### Task 0: 基线、版本控制、文档对齐

**Files:** Create `.gitignore`、`docs/superpowers/specs/2026-12-11-acceptance-spec.md`；Modify `README.md`

- [ ] `git init`（仅 `svg-to-pptx/` 内），`.gitignore` 排除 `.venv/ reports/ corpora/ samples/*.pptx __pycache__/ .pytest_cache/ .dotnet/`，提交基线。需要用户同意（见文末问题 4）。
- [ ] 把用户的 15 条原文原样存成 spec。
- [ ] README 仍在讲重构前的 `svg_to_pptx.py` / `converter.py` / `record["ok"]`，改成现在的 `svgpptx` 包接口（`Converter.convert_file`、`ConversionResult`、`svgpptx` 命令）。删掉"核对方式与现状"里的近似清单，改为指向特性表。
- [ ] Run: `.venv/bin/python -m pytest -q` → `69 passed`（2026-12-11 17:53 恢复变异残留后实测）。

### Task 1: 冻结阈值

**Files:** `acceptance/thresholds.toml`（已起草）、Create `acceptance/thresholds.py`、`acceptance/threshold_changes.md`、`tests/acceptance/test_thresholds.py`

**Interfaces — Produces:** `load_thresholds(path: Path) -> Thresholds`（frozen dataclass，字段与 toml 的节一一对应）；`thresholds_digest(path: Path) -> str`（sha256 前 12 位）。

- [ ] 测试：`load_thresholds` 遇到未知键或缺键抛 `ValueError`；`frozen = false` 时 `acceptance run` 的结论只能是 `PROVISIONAL`，不能是 `PASS`。
- [ ] 测试：`grep` 式元测试——`acceptance/` 下除 `thresholds.py` 外没有任何数值门槛字面量参与 gate 判定（所有 gate 调用都传 `Thresholds` 字段）。
- [ ] 用户确认数值后置 `frozen = true` 并提交；报告打印 digest 与提交号。

### Task 2: SVG 特性支持表

**Files:** Create `acceptance/features.toml`、`acceptance/features.py`、`tests/features/test_<组名>.py`（每组一个文件）、`tests/test_feature_matrix.py`；Modify `src/svgpptx/api.py`（只加告警枚举值，见下）

**Interfaces — Produces:** `load_features() -> tuple[Feature, ...]`，`Feature(id: str, group: str, status: Literal["supported","approximate","unsupported"], tests: tuple[str, ...], note: str)`。

行的来源（不凭印象列）：SVG 1.1 元素索引与属性索引全表，加上开发集实际出现的元素统计（2026-12-11 实测：text 1786、rect 1774、path 1116、line 956、circle 617、polygon 501、tspan 372、ellipse 220、use 110、marker 74、linearGradient 63、image 31、style 26、filter 15、clipPath 15、polyline 10、radialGradient 3、textPath 2）。分组：画布与单位、基本形状、路径命令（逐个命令含弧）、变换、描边（宽度/虚线/帽/连接/miter）、填充（纯色/线性/径向/pattern/fill-rule/opacity）、标记、文字（anchor/baseline/tspan 定位/字体属性/装饰/间距/writing-mode/旋转/上下标/textPath/CJK）、位图（格式/透明/preserveAspectRatio/clip/变换）、结构（g/use/symbol/defs/switch/a/嵌套 svg）、裁剪与蒙版、滤镜（逐个原语）、CSS（选择器种类/层叠/继承）、容错解析、不渲染项（display/visibility/动画/foreignObject/script）。

每格的测试要求：
- `supported`：断言 DrawingML 结构**和**几何数值（位置、尺寸、角度、颜色），不是只断言"转换成功"。
- `approximate`：断言用了哪种近似，并断言误差上界（写在测试里）。
- `unsupported`：断言结果带 `ConversionWarning.UNSUPPORTED_FEATURE` 且 `stats["unsupported"]` 含该特性 id；断言其余内容完好；断言没有栅格化。

- [ ] 写 `tests/test_feature_matrix.py`：`test_every_cell_names_an_existing_test`（用 `pytest --collect-only -q` 的 node id 集合比对）、`test_status_values`、`test_every_feature_test_is_listed_in_a_cell`（反向，防孤儿测试）。先跑到红。
- [ ] 逐组写测试并如实填 `status`。写测试时发现的静默丢失（filter、textPath、radialGradient 目前的行为未知，README 没提）按 superpowers:systematic-debugging 处理：能用现有 DrawingML 正确表达的属于缺陷，修；确实表达不了的走 `unsupported` + 告警。
- [ ] 提交。

### Task 3: 一手材料——ECMA-376 XSD 与 PowerPoint 样本

**Files:** Create `acceptance/schemas/`（XSD 原件 + `SOURCE.md` 记下载地址、版次、sha256）、`docs/drawingml-evidence.md`、`tests/test_against_samples.py`；`docs/powerpoint-samples-request.md`（已写，等用户做文件）

- [ ] 从 ecma-international.org 下载 ECMA-376 官方压缩包（本机可达，已测 200）。用哪一套 XSD（Strict / Transitional）不凭记忆定：以 PowerPoint 样本文件里实际出现的命名空间 URI 为准去匹配。
- [ ] 清点我们写出或改写的每一种 DrawingML 结构（`slide_fixes.py`、`text_fixes.py`、`package.py` 里构造的元素/属性，加上开发集产物里出现的全部元素名去重）。`docs/drawingml-evidence.md` 每行：结构 → XSD 类型与所在文件行 → 样本文件第几页的 XPath → 是否一致。
- [ ] `tests/test_against_samples.py`：对每一行，取样本里 PowerPoint 的写法和我们对等输入的写法，断言子元素顺序相同、属性取值落在 XSD 枚举内、角度/EMU 的单位约定相同（例如渐变角、`headEnd`/`tailEnd` 朝向）。样本没到之前这些测试 `skip` 并在报告里计入"未验证"。
- [ ] 现有的"`90° − 原值`"渐变修正和"对调 head/tail"两项，必须各有一条以样本为准的测试，而不是以 LibreOffice 观感为准。

### Task 4: svg2ooxml 缺陷定位与处置

**Files:** Create `docs/svg2ooxml-defects.md`、`tests/upstream/repro/<id>.svg`、`tests/upstream/test_upstream_defects.py`、`docs/upstream-issues/<id>.md`

源码在 `.venv/lib/python3.13/site-packages/svg2ooxml/`（749 个文件，10.9 万行）。README 两张表里的每一项（约 25 项）各做：

- [ ] 最小复现 SVG；`test_upstream_defects.py` 直接调 `SvgToPptxExporter`（不经我们的外层），断言缺陷**存在**——上游修好时这条测试变红，提醒我们撤掉绕过。
- [ ] 定位到 `文件:行`，并用补丁实验证实：在源码副本上改那一处，复现用例变对。只从输出反推的不算定位。
- [ ] 按事先写死的准则定处置：
  - **提给上游**：每一项都提（起草在 `docs/upstream-issues/`，用户确认后发）。
  - **fork 修复**：根因是局部的（改动 ≤ 约 30 行），且外层绕过是有损或靠启发式的（例如靠 `<title>` 当带内通道认领箭头轮廓、从轮廓形状反推箭头类型）。
  - **外层绕过**：语义中性的输入规范化（CSS 下放成属性、空白折叠），或库里要动架构才能修的。
  - 选 fork 的代价要写明：fork 也是 AGPL，要随服务公开（与 Task 13 一并决定）；升级上游要 rebase。
- [ ] `PyPI 0.8.2 漏打 _rels/.rels` 单独核对：对比 sdist 与 wheel 的 `RECORD`，确认是打包问题还是模板问题。

### Task 5: 模式校验（Linux 可做，证据等级：外部工具）

**Files:** Create `acceptance/validate_xsd.py`、`acceptance/validate_opc.py`、`acceptance/validate_sdk.py`、`tools/oxml-validate/{Program.cs,oxml-validate.csproj}`、`tests/acceptance/test_validators.py`、`tests/acceptance/controls/invalid_*.pptx`

**Interfaces — Produces:** 三个函数同一签名 `validate(pptx: Path) -> list[Finding]`，`Finding(tool: str, part: str, path: str, message: str)`。

- [ ] .NET SDK 用官方 `dotnet-install.sh` 装到 `svg-to-pptx/.dotnet/`（不需要 root；docker 在本机无权限，已测）。`tools/oxml-validate` 用 `DocumentFormat.OpenXml` 的 `OpenXmlValidator`，对 Office2016、Office2019、Microsoft365 三档各跑一次，输出 JSON 行。NuGet 包版本锁死并记录。
- [ ] 先写**阴性对照**测试到红：3 个故意做坏的 PPTX（子元素顺序错、枚举值非法、关系指向不存在的部件）必须分别被 SDK、XSD、OPC 校验器报出；一个 PowerPoint 样本文件必须 0 报错。对照不过，校验器本身不可信。
- [ ] 对开发集 50 个产物全量跑，报错按 systematic-debugging 逐类修到 0。

### Task 6: 参考渲染与度量

**Files:** Create `acceptance/render_chromium.py`、`acceptance/metrics_image.py`、`acceptance/metrics_text.py`、`acceptance/pptx_inventory.py`、对应 `tests/acceptance/test_*.py`

**Interfaces — Produces:**
- `render_svg(svg: Path, out_png: Path, long_edge: int) -> SvgFacts`；`SvgFacts(texts: tuple[TextFact, ...], images_rendered: int, fonts_requested: tuple[str, ...], fonts_used: tuple[str, ...])`，`TextFact(text: str, bbox: tuple[float, float, float, float])`（bbox 取自 DOM，按画布归一到 0–1）。
- `ssim_report(reference: Path, candidate: Path, t: Thresholds) -> SsimReport(score: float, tile_min: float, heatmap: Path)`。
- `text_recall(svg_texts: Sequence[str], pptx_texts: Sequence[str]) -> float`；`box_iou(a, b) -> float`；`match_boxes(svg: Sequence[TextFact], pptx: Sequence[TextFact]) -> list[float]`。
- `inventory(pptx: Path) -> Inventory(native_shapes: int, pictures: int, text_boxes: tuple[TextFact, ...])`。

- [ ] Playwright 装进 `[verify]` 依赖组，用已缓存的 `chromium_headless_shell-1248`。
- [ ] 单元测试（先红）：同图 SSIM = 1.0；右半涂白的图 `tile_min` 低于 `t.ssim.tile_min`（这正是以前"相似度 0.95 但右半张丢了"的情形）；文本框平移半个宽度 IoU = 1/3；召回率对 CJK、组合字符、emoji、RTL、连字各一例；多出一张图片时 `extra_pictures = 1`。
- [ ] 热图：`1 − SSIM` 局部图叠在参考图上，最差分块画框。
- [ ] 原始 PNG 的端到端对比用同一个 `ssim_report`，结果只报告不设门槛。

### Task 7: 真 PowerPoint 和 WPS（这台 Linux 做不了）

**Files:** Create `acceptance/win/{run.py,powerpoint.py,wps.py,dialogs.py,README.md}`、`acceptance/win/controls/`（故意损坏的对照 PPTX）、`acceptance/win_bundle.py`（Linux 侧打包与回收）

**需要的机器和权限（用户提供）：** Windows 10/11；装有学生在用的那个版本的桌面版 PowerPoint（已激活）和 WPS Office；一个能**交互登录桌面**的账号（Office 的 COM 自动化和弹窗检测都需要真实桌面会话，服务会话不行）；能装 Python 3.13 和 Chromium。传输二选一：这台 Linux 能 SSH 到它（首选，可进一条命令）；或者我打包 `win_bundle.zip`，在那台机器上双击 `run.bat`，把生成的 `win_results.zip` 拿回来。

**Interfaces — Produces:** `win_results/<corpus>/<name>.json`：`{app, app_version, opened, repair_prompt, dialog_titles, export_png, text_boxes:[{text,bbox,font_used}], reference_png}`，外加 `controls.json`。

- [ ] 打开方式：像学生一样经 shell 关联打开文件（不是只走 COM 的 `Open`），用 UI Automation 轮询弹窗并截图存证；再经 COM 取每个形状的文字、文字墨迹范围、实际字体，并导出与参考图同尺寸的 PNG。COM 对"需要修复的文件"到底是报错、弹窗还是静默修复，**不凭记忆假定**，由下一步的对照实验决定检测逻辑。
- [ ] **阳性对照**：`controls/` 里放若干已知会触发修复提示的 PPTX（其中一个就是没补 `_rels/.rels` 的 svg2ooxml 原始产物）和一个 PowerPoint 自己保存的干净文件。每轮先跑对照：坏的必须 100% 被检出、干净的必须 0 误报，否则本轮结果整体作废。WPS 同样。
- [ ] 参考图在**同一台 Windows** 上用 Chromium 渲染（字体集合一致，SSIM 才不被字体差异污染）。
- [ ] 再跑一轮"缺字体"条件（临时禁用 SVG 用到的非系统字体），记录回退字体和文本框 IoU。
- [ ] Linux 侧 `acceptance run --win-results DIR` 读入结果；缺失时相关门槛一律记"未验证"，总结论不能是 PASS。

### Task 8: 证明测试有效

**Files:** Create `acceptance/fix_ledger.toml`、`acceptance/fix_ledger.py`、`acceptance/mutation.py`、`tests/acceptance/test_fix_ledger.py`

**Interfaces — Produces:** `run_fix_ledger(workers: int) -> list[LedgerRow(fix: str, caught_by: tuple[str, ...])]`；`run_mutation(workers: int) -> MutationReport(killed: int, survived: int, timeout: int, survivors: tuple[Mutant, ...])`。

- [ ] 修复台账：README 两张表 + `POLICY_OVERRIDES` + 资源清理 + 大小限制，每项一条（上个会话的 27 条清单是起点，需补齐到全表）。每条 = 文件、原文片段、关掉后的片段。执行时把 `src/` 复制到临时目录，在副本上改，`PYTHONPATH` 指向副本跑 pytest。`pattern not found` 和"无测试变红"都算失败。
- [ ] 元测试：台账条目数 ≥ `drawingml-evidence.md` 和 `svg2ooxml-defects.md` 里标为"外层绕过/后处理修复"的条目数（防漏登记）。
- [ ] `coverage run --branch -m pytest`，报告分支覆盖率，未覆盖分支逐条补测试或删死代码。
- [ ] mutmut 跑在副本上，8 个 worker、`nice -n 10 ionice -c2 -n7`，先 2 个观察 1–2 分钟再加。幸存变异逐个归因写进报告。预计超过 20 分钟，按长程任务定时汇报。

### Task 9: 模糊测试与性质测试

**Files:** Create `tests/property/strategies.py`、`tests/property/test_properties.py`、`acceptance/fuzz.py`、`acceptance/sandbox_trace.py`、`tests/acceptance/test_sandbox_trace.py`

**Interfaces — Produces:** `svg_documents() -> SearchStrategy[str]`（结构化生成：随机元素树、属性取值含非法值、深嵌套、超长属性、外部引用）；`mutate_bytes(data: bytes, rng: Random) -> bytes`；`trace_conversion(svg: Path, target: Path) -> TraceReport(writes_outside: tuple[str, ...], reads_outside: tuple[str, ...], network: tuple[str, ...], leftovers: tuple[str, ...], exit: int, seconds: float)`。

性质（对任意输入，含任意字节串）：
- [ ] 不崩溃：`convert_text` / `convert_file` 只返回 `ConversionResult`；子进程不被信号杀死；不超过 `deadline_seconds`。
- [ ] 二选一：`ok` 且目标文件通过 Task 5 三个校验器；或 `not ok` 且目标路径不存在（已存在的旧文件原样保留）。
- [ ] 不留临时文件：`TMPDIR` 指向专用空目录，转换后为空；目标目录只多出目标文件。
- [ ] 不越界读写：`strace -f -e trace=%file,%network` 跑子进程，写类调用只允许落在目标目录和 `TMPDIR`；读只允许输入文件、解释器与 site-packages、系统字体与 locale；无 `connect`。Python 审计钩子看不到 libxml2 等 C 库的文件访问，所以必须用 strace。先用一个故意越界的假转换器把追踪器测到红。
- [ ] 专门的恶意用例：XXE、`xi:include`、`<image href="file:///etc/passwd">`、`<use href="http://…">`、CSS `@import` / `url()`、zip 炸弹式超大 base64、十亿笑。
- [ ] 目标目录异常（Review Focus 5）：只读目录、`ENOSPC`（小 tmpfs）、两个进程同写一个目标。
- [ ] 语料变异模糊：对开发集 SVG 做字节级和结构级变异，固定种子，总数 ≥ `fuzz_cases_min`，≤ 8 进程。崩溃用例最小化后进回归测试。

### Task 10: 性能与并发长跑

**Files:** Create `acceptance/perf.py`、`tests/acceptance/test_perf_stats.py`

**Interfaces — Produces:** `measure(corpus: Path) -> PerfReport(p50: float, p95: float, peak_rss_mb: float, per_file: ...)`；`soak(corpus: Path, workers: int, minutes: int) -> SoakReport(failures: int, rss_growth: float, fd_growth: int, nondeterministic: tuple[str, ...])`。

- [ ] 单次耗时与峰值内存：每个文件在全新子进程里转，取墙钟和 `ru_maxrss`；另测常驻进程连续转换的耗时（服务的真实形态）。
- [ ] 长跑：8 进程 × 30 分钟循环转开发集，`systemd-run --user --scope -p MemoryMax=6G`，降优先级，先 2 进程观察再加压。每分钟采样各进程 RSS、fd 数；同一输入多次产物解包后逐部件比对。每 5 分钟汇报一次。
- [ ] 多线程共用一个 `Converter`（README 声称安全）：8 线程 × 5 分钟，结果与串行逐部件相同。

### Task 11: 一条命令与验收报告

**Files:** Create `acceptance/__main__.py`、`acceptance/runner.py`、`acceptance/report.py`、`acceptance/report.html.j2`、`tests/acceptance/test_report.py`

命令：`.venv/bin/python -m acceptance run --corpus corpora/dev [--win-results DIR]` → `reports/<corpus>_<YYYYmmdd_HHMMSS>/{index.html,summary.json,per_image.jsonl,heatmaps/,requirements.txt}`。退出码 0 = PASS，1 = FAIL，2 = PROVISIONAL / 有未验证门槛。

**Interfaces:** 每个检查返回 `Check(id: str, gate: str | None, value: float | None, passed: bool | None, evidence: Literal["external","libreoffice","unverified"], detail: str)`。

- [ ] 报告首屏：结论；阈值 digest 与提交号；代码提交号；语料名、图数与语料哈希；PowerPoint / WPS / Chromium / SDK 版本。
- [ ] 三栏严格分开：**已用外部工具证实**（写明是哪个工具、哪个版本）、**只在 LibreOffice 里看过**、**未验证**。测试（先红）：给 `report` 喂一个 `evidence="libreoffice"` 且 `passed=True` 的检查，它不得出现在第一栏，且总结论不得为 PASS。
- [ ] 逐图表：SSIM、最差分块、文字召回率、文本框 IoU（中位数/最差）、原生形状数、图片数、多出的图片数、端到端 SSIM；每行可展开参考图 / PowerPoint 图 / WPS 图 / 热图。按最差排序。
- [ ] 汇总：SSIM 最小值与 5 分位、各门槛实测值对阈值；分支覆盖率、变异得分、修复台账；模糊测试用例数与结果；p50 / p95 / 峰值内存 / 长跑。
- [ ] 报告是单个自包含 HTML（图片内嵌缩略图 + 相对路径原图）。

### Task 12: 留出集规程

**Files:** Create `acceptance/holdout.py`、`acceptance/holdout_ledger.jsonl`、`corpora/README.md`、`tests/acceptance/test_holdout.py`

- [ ] 目录：`corpora/dev/`（现有 50 张的 SVG + 原始 PNG）、`corpora/holdout-NN/{png,svg}/`。
- [ ] `acceptance run --corpus corpora/holdout-NN` 的前置检查：git 工作区干净、阈值已冻结、该批次在台账里没有记录。首跑结果（代码提交号、阈值 digest、语料哈希、全部门槛实测值）追加进台账，只追加不修改。
- [ ] 一旦某批留出集的逐图结果被打开看过并据此改了代码，该批在台账里标 `burned`，并入 `corpora/dev/`；它之后的重跑只算回归，不算成绩。测试：对 `burned` 批次请求成绩时命令拒绝。
- [ ] 留出图转 SVG 时不看图、不挑图，全量进入。

### Task 13: AGPL 处置建议

**Files:** Create `docs/licensing.md`

- [ ] 依据只用原文：AGPL-3.0 全文（gnu.org，引用第 5、13 条原句）、svg2ooxml 随包的 `LICENSE` 与 `LICENSE-COMMERCIAL.md`（已读，关键句见文末）。写明我不是律师，最终由学校法务确认。
- [ ] 给出明确建议、备选方案、各自的触发条件和要做的具体动作（源码放哪、服务页面放什么链接、fork 怎么处理、上游 png→svg 服务如何保持独立进程）。

### Task 14: 修到底

- [ ] 开发集上每个未过的门槛：systematic-debugging 找根因 → 先写变红的测试 → 修 → 修复台账加一条 → 全量重跑 `acceptance run`。循环到开发集全过。
- [ ] 留出集 01 首跑记成绩 → 修 → 标 `burned` → 向用户要 02 → 复验。直到某一批**首跑**即全过，才算完成。

---

## 需要用户提供 / 决定

1. 确认 `acceptance/thresholds.toml` 的数值（确认后冻结）。
2. Windows 机器（Task 7）及 PowerPoint、WPS 的具体版本。
3. 按 `docs/powerpoint-samples-request.md` 做两个样本文件。
4. 是否同意在 `svg-to-pptx/` 里 `git init` 并按任务提交。
5. 留出集：第一批何时给、多少张（建议每批 ≥ 100 张，5 分位数才有意义；50 张时 5 分位基本就是倒数第 3 张）、给 PNG 还是 PNG+SVG。
6. 执行方式：Subagent-driven 还是 Native。
