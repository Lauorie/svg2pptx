# svg-to-pptx：SVG 转可编辑 PPTX

把 `gemini-nano-banana-3` 产出的分层 SVG 转成原生可编辑的 PPTX（每个 SVG 一页）。
转换核心是开源库 [svg2ooxml](https://github.com/BramAlkema/svg2ooxml) 0.8.2（**AGPL-3.0**，另有商业授权）；
本目录的 `svgpptx` 包只做两件事：转换前把 SVG 改写成它能正确处理的形式，转换后修掉它产物里的缺陷。

> 本文前半部分（"部署"到"上线前要知道的"）是给接入的后端看的；后半部分的两张表是给以后维护转换质量的人看的。

## 部署

### 1. 环境

| 项 | 要求 |
|---|---|
| Python | **3.13 及以上**（svg2ooxml 的硬性要求，3.12 装不上） |
| 系统 | Linux，纯 CPU，不需要 GPU，不需要联网（装依赖时除外） |
| 资源 | 重构为 `svgpptx` 包之前实测：单个转换进程峰值内存约 200 MB，单张 0.1–2 秒；新包未重测 |
| LibreOffice | **转换不需要**。只有 `svgpptx-check`（人工核对用）需要 `soffice` |

### 2. 安装

把整个 `svg-to-pptx/` 目录拷到服务器（不要拷 `.venv/`，在服务器上重建）：

```bash
cd svg-to-pptx
uv venv --python 3.13 .venv
uv pip install -p .venv/bin/python -r requirements.lock -e .   # 先装锁定的依赖版本，再装本包
```

没有 `uv` 时：`python3.13 -m venv .venv && .venv/bin/pip install -r requirements.lock -e .`。

`requirements.lock` 是验证时的精确版本；`pyproject.toml` 里是直接依赖的约束。
**`svg2ooxml` 必须是 0.8.2**（`pyproject.toml` 里写死 `==0.8.2`）：本包的修复都是针对这个版本的行为写的，换版本要重新逐张核对。
开发用的 `pytest`、`mypy`、`ruff` 在可选依赖 `dev` 里（`-e ".[dev]"`）。

### 3. 装完自检

```bash
.venv/bin/svgpptx /tmp/s2p_check path/to/any.svg
# 期望最后一行：converted 1, failed 0, skipped 0 -> /tmp/s2p_check/pptx
# 且第一行里 ConverterQuirks 的四项全为 True（说明装到的确实是 0.8.2）
```

也可以 `.venv/bin/python -m svgpptx ...`，等价；`.venv/bin/svgpptx --version` 看包版本。

### 4. 调用方式

**方式 A：进程内调用（推荐给常驻服务）**

```python
from pathlib import Path
from svgpptx import Converter

converter = Converter()                         # 进程启动时建一次（会先转一张自检 SVG）
result = converter.convert_file(Path("in/figure.svg"), Path("out/figure.pptx"))
if result.ok:
    ...   # out/figure.pptx 已写好；result.warnings 里有需要提示用户的事
else:
    ...   # result.error_code（ErrorCode 枚举）和 result.error_message 是原因；目标文件不会被创建或改动
```

- 已有 SVG 文本时用 `converter.convert_text(svg_text, Path("out/figure.pptx"), name="figure")`，其余同上。
- `Converter(ConverterConfig(pixels_per_unit=3.0, jpeg_quality=90, max_svg_bytes=256 * 1024 * 1024))`：三项都有默认值，可只改需要的。
- `convert_file()` / `convert_text()` **不会因为输入有问题而抛异常**，失败一律体现在 `result.ok == False`，原因在 `result.error_code`。
- 目标目录不存在会自动创建。写入是"先写临时文件再改名"，不会留下半个 PPTX；转换失败时已有的目标文件保持原样。
- 同一个 `Converter` 可以在多个线程间共享，但内部加锁，转换是**一个接一个**跑的。要真并发就开多个进程。
- `result.to_record()` 得到一个扁平、可 JSON 序列化的字典（命令行写进 `pptx_records.jsonl` 的就是它）。

**方式 B：命令行（批处理，或不想在服务进程里加载这些库）**

```bash
.venv/bin/svgpptx OUT_DIR SVG文件或目录 [更多...] [--force] [--pixels-per-unit 3] [--max-svg-mb 256]
```

- 输出：`OUT_DIR/pptx/<SVG 文件名去掉扩展名>.pptx`，并向 `OUT_DIR/pptx_records.jsonl` **追加**一行记录（重转同一文件会有多行，取最后一行）。
- 给目录时只取该目录下的 `*.svg`，不递归；不是 SVG 文件或目录的参数会被跳过并给出警告。
- 已存在的 `<name>.pptx` 会跳过，`--force` 覆盖。
- 退出码：`0` 全部成功；`1` 至少有一个文件失败（其余文件照常转完）；`2` 一个 SVG 文件都没找到。
- 每次启动有固定开销（加载库 + 转一张自检 SVG）。
- 同名文件会互相覆盖：不同来源的同名 SVG 要用不同的 `OUT_DIR`。

### 5. 结果字段（两种方式是同一份）

`ConversionResult` 的字段，`to_record()` 的键与之同名（`error_code` 与 `warnings` 在记录里是字符串）：

| 字段 | 含义 | 建议处理 |
|---|---|---|
| `ok` | 是否转换成功 | `False` 时向用户报错，不提供下载 |
| `error_code` / `error_message` | 失败原因（仅失败时有）；`error_code` 取值见下 | 记日志；按 `error_code` 给用户提示 |
| `warnings` | 成功但值得提示的事，取值见下 | 非空时建议记日志或提示"建议核对" |
| `name`、`source`、`target` | 文件名（不含扩展名）、输入路径（`convert_text` 时为空）、输出路径 | |
| `seconds` | 耗时 | 监控用 |
| `stats`（记录里直接展开为同级的键） | 产物大小与各项改写 / 修复的命中次数 | 监控；排查画面问题时才用得上 |

`stats` 里的键：`svg_bytes`、`prepared_bytes`、`pptx_bytes`；`shapes`、`pictures`、`text_shapes`（产物里的形状 / 图片 / 文本框数量）；
`images`、`images_cropped`、`images_shrunk`、`image_uses_inlined`、`images_baked`、`images_external_dropped`、`images_unreadable`；
`css_styled`、`markers_inherited`、`texts_split`、`texts_rotation_tagged`、`script_runs_marked`、`xml_recovered`、`root_rels_added`；
`line_ends_fixed`、`marker_shapes_removed`、`marker_shapes_kept`、`gradients_fixed`、`texts_rotated`、`script_runs`、`text_space_attributes_removed`、`text_runs_decoded`、`text_runs_planned`、`east_asian_runs`（文字修正，见下表）；
几何改写（按浏览器的画法处理形状与路径）：`shapes_removed`（浏览器不会画的形状，如负宽高、零尺寸、`points` 含坏记号，转换前已删掉）、`paths_truncated`（路径数据中途出错，只画到出错前，与浏览器一致；这是输入有问题的信号，想提示用户时看这个键）、`geometry_rewritten`、`rects_as_paths`（非等比缩放下的圆角矩形改写为带椭圆弧的路径）、`transforms_rewritten`（CSS `transform` / `transform-origin` 等折算成一个矩阵）、`transforms_ignored`（写法无效而被忽略的 `transform` 属性）、`shapes_invalid`（`shapes_removed` 中因值无效而删的部分，不含合法的零尺寸）、`unsupported_check_errors`（出错的不支持特性检测器个数；检测器报错不会让转换失败，但对应特性可能漏报）。

`error_code`（`svgpptx.ErrorCode`）：

| 取值 | 原因 |
|---|---|
| `input_not_found` | 文件不存在或读不了（命令行传入不存在的路径会在收集阶段被跳过，不会走到这里） |
| `input_too_large` | 超过 `max_svg_bytes`（命令行 `--max-svg-mb`，默认 256 MiB） |
| `not_utf8` | 文件不是 UTF-8 文本 |
| `invalid_svg` | 内容不是 SVG 文档（容错解析也解析不出 `<svg>` 根） |
| `empty_svg` | 没有可画的东西：空文件、被截断的 SVG、只有定义 |
| `output_not_writable` | 目标目录建不出来或写不进去 |
| `nesting_too_deep` | 元素嵌套太深：超过 2000 层，或合并无意义的包装 `<g>` 之后仍超过 200 层，或带 `clip-path` / `mask` / `filter` 等无法合并的 `<g>` 嵌套过深（svg2ooxml 的 `Group.bbox` 按 2^层数 递归，转换会卡住）。浏览器画得出来，但这样的输入不是正常的图 |
| `too_complex` | 图元太多，svg2ooxml 的耗时按图元数平方增长：元素超过 30 万个、绘制的图形超过 4000 个（`<use>` 引用的内容重复计数，防止「引用炸弹」）、或某个渐变超过 500 个色标。最大的开发集文件只有 570 个图形 |
| `conversion_failed` | 转换过程本身出错，详见 `error_message` |

`warnings`（`svgpptx.ConversionWarning`）：

| 取值 | 含义 |
|---|---|
| `xml_recovered` | SVG 不是合法 XML，按容错规则解析的；结果通常是完整的，但建议核对 |
| `external_images_dropped` | 有按路径 / URL 引用（非内嵌）的图片被去掉，画面会缺图 |
| `unreadable_bitmaps` | 有内嵌位图的数据已损坏或被截断，无法解码；这些位图一律被去掉（不画黑块、不画占位），其余内容照常转换。统计里 `images_unreadable` 是被去掉的张数；后端应提示用户这张图缺图 |
| `invalid_geometry` | 输入里有**无效**的几何值，画面有一部分被丢掉或没有按写的变换：路径数据中途出错（只画到出错前，`paths_truncated`）、形状因值无效被删（负宽高 / 负半径、`points` 或宽高里有坏记号，`shapes_invalid`）、`transform` 属性写法不合 SVG 语法而被忽略（如 `rotate(30deg)`，浏览器同样按没写处理，`transforms_ignored`）。合法的零尺寸、缺省宽高、零长度弧不触发（它们本来就不画，是正常的 SVG） |
| `external_fonts_dropped` | 转换**不联网、不下载**：`@font-face` 里指向网址 / 文件的字体来源、`@import` 的样式表（如 Google Fonts 的 CSS）、SVG `<font-face-uri>` 都被去掉，使用这些字体的文字改用别的字体（内嵌的 `data:` 字体照常保留并嵌入）。统计里 `external_fonts_dropped` 是被去掉的个数 |

### 6. 输入要求

- UTF-8 编码的 SVG（带 BOM 也可），每个 SVG 生成一页幻灯片，页面比例取 SVG 的 `viewBox`。
- 位图必须以 base64 内嵌（`data:image/...;base64,`）。指向路径、`file://`、`http://` 的图片会被**直接去掉**（`stats` 里 `images_external_dropped` 计数，同时出 `external_images_dropped` 警告）。
- 嵌套：12 层以内的 `<g>` 照原样变成 PPT 组；更深处没有 `clip-path` / `mask` / `filter` / `id` 被引用等实质内容的包装组会被合并进父级（`transform` 相乘、可继承属性下推、单子元素时 `opacity` 相乘），统计里 `groups_collapsed` 是合并个数。仍然太深的输入返回 `nesting_too_deep`。
- 数值：`NaN`、`inf`、写法不合法的数一律按浏览器的做法处理——属性无效被忽略（`transform` 无效即不变换，`tspan` 的坐标列表无效即忽略，宽高无效则该形状不画，路径画到出错处），出 `invalid_geometry` 警告（`numbers_invalid`）；单个长度溢出（`1e309`）视为极大，夹到 ±1e9（`numbers_clamped`）；`stdDeviation`/`numOctaves`/`order` 夹到 500/16/32（再大会让 svg2ooxml 耗尽内存）。画布宽高或 `viewBox` 为零得 `empty_svg`，为负或不合法则忽略；画布超过 5376 px（56 英寸，PowerPoint 的上限）时整体缩小（`canvas_scaled`）。包内超出 DrawingML 取值范围的整数被夹到范围内（`values_clamped`）。过密的 `stroke-dasharray`（一条描边超过 3000 段）改画实线（`dashes_dropped`）。
- 转换过程不访问网络、不在目标目录与临时目录之外写文件（含 `~/.cache`）；网络字体和 `@import` 会被去掉并出 `external_fonts_dropped` 警告。
- 文件大小上限默认 256 MiB（内嵌位图会先被降采样）。

## 上线前要知道的

- **没有在真 PowerPoint 里打开验证过。** 目前所有核对都是在 LibreOffice 里做的。上线前请用 PowerPoint（以及学生常用的 WPS）各打开几张确认。
- **许可证：svg2ooxml 是 AGPL-3.0。** 作为网络服务提供给用户时，要能向使用者提供本服务的对应源码（含本目录的改动）；不方便公开就需要购买它的商业授权。
- **字体**：SVG 里用的网络字体（Open Sans、Tinos、Playfair Display 等）在没装这些字体的电脑上会被替换，字宽会有出入。
- **输入来自不可信用户时**：解析 XML 时不解析外部实体、不联网；非内嵌的图片引用在转换前就被去掉（底层库否则会把服务器本地的图片文件读进产物）。
  上传大小请在接入层自己限制（包内 `max_svg_bytes` 只是兜底），单次转换的超时（建议 60 秒）包里没有，也要接入层自己加。

## 人工核对（可选）

```bash
# 用 LibreOffice 渲染 OUT_DIR/pptx/*.pptx，并和 OUT_DIR/render/ 或 OUT_DIR/preview/ 里的同名参考图并排
.venv/bin/svgpptx-check OUT_DIR      # 结果在 OUT_DIR/pptx_compare/，相似度在 OUT_DIR/pptx_render_scores.jsonl
```

可选参数：`--reference-dirs`（参考图所在的子目录，默认 `render preview`）、`--timeout`（LibreOffice 允许的秒数，默认 900）。
相似度只能发现大面积损坏，**不能代替看图**。需要 `soffice`。

## 转换前的改写（`svgpptx/prepare.py` 的 `prepare_svg()` 按下表顺序调用）

| 模块 | 改写 | 原因（svg2ooxml 0.8.2 的行为） |
|---|---|---|
| `lenient` | 非法 XML 按浏览器的 HTML5 规则容错解析（记录里 `xml_recovered: true`） | 模型写的 SVG 偶有 `&times;`、漏引号、标签不配对；libxml2 的容错会丢掉出错点之后的半张图 |
| `css` | `<style>` 规则和 `style` 属性按层叠规则写成普通属性；字重 600 写成 700 | 通过 CSS 给的 `text-anchor` 被忽略、父级 `font-size` 压过 tspan 自己的；600 不算粗体 |
| `text` | 按 SVG 规则折叠文字里的空白 | 源码换行缩进时，行内片段后的空格被吃掉（"Reasoning:Let"） |
| `tspans` | 把继承来的 `text-anchor` 写到每个 `<text>` 上 | 只认写在 `<text>` 自身上的 |
| `bitmaps` | 位图按矩形 `clip-path` 裁好；按 `preserveAspectRatio`（meet/slice 及各种对齐）裁切或缩框 | "裁剪 + 外层缩放"的位置算错；`preserveAspectRatio` 被忽略，直接拉伸 |
| `bitmaps` | 位图降采样到"每个显示单位 3 像素"（`--pixels-per-unit`） | 拒收超过 20MB 的 SVG |
| `bitmaps` | 展开引用位图的 `<use>` | 通过 `<use>` 摆放的位图被丢掉 |
| `bitmaps` | 旋转/斜切的位图把变换烤进像素（透明底） | 被拉伸进包围盒；PPT 的图片本身不支持斜切 |
| `markers` | 把继承来的 `marker-*` 写到每条线上；给每条带箭头的线一个唯一 `<title>` | 写在 `<g>` 上的箭头全部丢失；`<title>` 会被带到线和它的箭头轮廓上，后处理靠它认领轮廓 |
| `text` | `<tspan x dy>` 分行的文字拆成每行一个 `<text>`（行内可带样式片段） | 多行文字放错位置 |
| `tspans` | 嵌套 tspan 展平；`dx` 间距换成空格 | 公式一类的嵌套/位移片段丢失或跑位 |
| `text_baseline` | 上下标（`dy` / `baseline-shift`）去掉位移，位移量随文字段传到后处理（见下表“基线”一行） | 带 `dy` 的片段被拆成独立文本框并丢掉对齐 |
| `text` | 旋转文字改为"正放在锚点处"，角度记在 `<title>` 里 | 旋转丢失；旋转写在 `<text>` 上时还会把各片段的样式压平 |

## 转换后的修复（`package.py` 的 `repair_package()` → `slide_fixes.py`、`text_fixes.py`）

箭头和渐变几项由启动时转一张自检 SVG 决定，svg2ooxml 以后修好了会自动停用。

| 修复 | 原因 |
|---|---|
| 补 `_rels/.rels` | PyPI 上的 0.8.2 漏打了这个模板文件，产物任何软件都打不开 |
| 对调线的 `headEnd` / `tailEnd` | `marker-end` 被写到了线的起点，箭头全部反向 |
| 箭头轮廓识别成原生线端样式（三角/燕尾/开口/圆点/菱形 × 小中大）并删掉轮廓 | 工具另画一份箭头轮廓，而自带的类型和大小分类不准 |
| 认不出的自定义箭头（或颜色与线不同的）保留轮廓：终点端转回 180°，去掉误套的线条描边，取消原生线端 | 终点端轮廓方向相反；轮廓被套上线条的描边 |
| 线性渐变角度改为 `90° − 原值` | 角度写反（横向渐变条变竖向） |
| 文本框绕锚点旋转、删除漏进文字的记号并缩回宽度 | 配合预处理的旋转记号 |
| 文字段记号还原成原生上标/下标（`a:rPr baseline`） | 配合预处理记下的位移量 |
| 删掉 `a:t` 上的 `xml:space` 属性（空格留在文字里）；统计键 `text_space_attributes_removed` | svg2ooxml 给首尾带空格的文字段写了 `xml:space="preserve"`，ECMA-376 不允许 `a:t` 带属性，XSD 校验报错 |
| 含中日韩字符的文字段补写东亚字体 `a:ea`（保留 svg2ooxml 写的 `a:latin`）：优先取 SVG `font-family` 列表里第一个中日韩字体（如 SimSun、Microsoft YaHei、Noto Sans SC、思源系列或中文字体名），否则按文字和字体类别取默认值（汉字：衬线 SimSun、无衬线 Microsoft YaHei、等宽 SimHei、手写 KaiTi；假名 Yu Mincho / Yu Gothic；谚文 Batang / Malgun Gothic；完全没写 font-family 按衬线处理）；统计键 `east_asian_runs`。做法：预处理把 svg2ooxml 会丢的文字属性写成字符里的标记（Unicode 非字符 U+FDD0..U+FDD2，见 `text_marks.py`），转换后从幻灯片里读回并删掉；`text_runs_decoded` / `text_runs_planned` 是带标记 / 被修正的文字段数 | svg2ooxml 只把第一个字体写成 `a:latin`，主题里也没有东亚字体，PowerPoint 只能自己猜中文用什么字体 |
| 文字里的空白完全按浏览器（Chromium）的规则在预处理里算好（`text_space.py`）：默认折叠（跨 tspan、跨嵌套层级，首尾不留），`xml:space="preserve"` 和 CSS `white-space: pre / pre-wrap / break-spaces` 全部保留（换行、制表符各算一个空格，不换行）；`white-space` 声明优先于 `xml:space`，两者只认写在 `<text>` / `<tspan>` 上的（Chromium 如此）；U+00A0、U+2003 等 Unicode 空格是普通字符，逐个保留。算好的每个空格都以替身字符交给 svg2ooxml，转换后还原（计入 `text_runs_decoded`）；`<text>` 里的 `<title>` / `<desc>` 不再被当成文字 | svg2ooxml 自己的空白处理与浏览器不一致：缩进的源码里行内 tspan 后面的空格会丢，preserve 文本里的换行变成第二行，连续的不换行空格被并成一个，`<title>` 会混进文字 |
| 字距 `letter-spacing` 按浏览器的计算值写到每个文字段的 `a:rPr spc`（百分之一磅，px × 75）：`em` / `%` 按声明它的那个元素的字号，继承自 `<g>`，`<tspan>` 可以各有各的值，随变换缩放；行内 `<tspan dx>` 的间隔写成前一个字符的字距（不再用空格凑），文字最前面的 `dx` 平移整段，`dx` 列表也保持为一个文本框（`text_spacing.py`、`text_flow.py`） | svg2ooxml 只认写在 `<text>` 上的 `letter-spacing`，`em` 按固定字号算，`<g>` / `<tspan>` 上的被忽略；`dx` 之前用不换行空格近似，宽度不准 |
| 基线按浏览器实测值处理（`text_baseline.py`）：`dominant-baseline` / 写在 `<text>` 上的 `alignment-baseline`、`baseline-shift` 折算进文本框位置（central 0.35 em、middle 0.264 / 衬线 0.223 em、hanging 0.72 em、mathematical 0.45 em、text-before-edge 0.9 em…，等宽字体另有一组）；`<tspan>` 上的 `dy`、`baseline-shift`（sub / super / 长度 / em / %）、`alignment-baseline` 写成该文字段的 `a:rPr baseline`，位移量与 SVG 一致（不再统一成 −25 % / +30 %），`dy` 之后的文字保持下沉；转换器不再占用任何私用区字符 | svg2ooxml 只认三种基线且偏移量与浏览器不同，`text-top` / `text-bottom` 被误移，`alignment-baseline` 与 em 单位的 `baseline-shift` 被忽略；之前上下标的位移是固定值，U+E000 / U+E001 被当作内部记号吃掉 |
| 文字位置的单位先换算成用户单位（`text_position.py`）：`x` / `y` / `dx` / `dy` 的百分比按视口（有 viewBox 按 viewBox）、`em` 按所在元素自己的字号、pt / pc / in / cm / mm 按 CSS 换算；`<text>` 上单个 `dx` / `dy` 并入 `x` / `y` | svg2ooxml 把带单位的坐标当成裸数字（`50%` = 50 px、`2em` = 2 px） |
| 通过 `<use>` 画出的文字先展开成普通的组（`text_uses.py`）：目标是 `<text>` 或含文字的 `<g>` / 无 viewBox 的 `<symbol>` 时，写成 `transform` + `translate(x, y)` 包住目标副本 | svg2ooxml 丢掉 `<use>` 的 `x` / `y`，被引用的组里的文字整个丢失 |
| 文字样式按浏览器的计算值改写（`text_style.py`、`css_font.py`）：`font-size` 一律写成 px（缺省 16 px、关键字、em / %、larger / smaller）；CSS 的 `font` 简写、`font-variant-caps`、`text-decoration-line`、`text-transform` 在层叠时展开；小型大写、下划线 / 删除线（含线型与颜色、从 `<g>` 传下来的装饰）、`fill=none`、隐藏的 `<tspan>` 按文字段写进 `a:rPr`；`currentColor`、带 alpha 的颜色、`oblique <角度>`、`text-anchor=inherit` 先解析；`display:none` / `visibility:hidden` 的文字不输出；`text-transform` 直接改写字符 | svg2ooxml 不写缺省字号（PowerPoint 按 18 pt 画）、不认字号关键字与 `font` 简写，装饰和小型大写只认写在 `<text>` 上的，`fill=none` 的文字被画成黑色，隐藏的文字照样输出 |
| 逐字符定位的文字（`x` / `y` / `dx` / `dy` 列表）按 SVG 的 chunk 规则拆成普通文字（`text_chunks.py`）：每个带绝对坐标的字符起一个文本框并按 `text-anchor` 对齐，chunk 内的 `dx` 写成字距、`dy` 写成基线位移；已知字宽的字体（Arial / Times New Roman / Courier New 及其等宽度替代，`text_metrics.py`）里只是重述笔位的坐标（PDF 导出的 SVG）合并成一个文本框；把笔往回拉过前一个字符的 `dx`（上标下面再排下标）另起一个文本框，位置按字宽表算出 | svg2ooxml 每个字形一个左对齐的文本框，`text-anchor` 被忽略；负的字距在 LibreOffice 里不能把笔往回拉 |
| `textLength`（写在 `<text>` 或 `<tspan>` 上）换算成字距（`text_length.py`）：（指定长度 − 自然宽度）÷（字符数 − 1），加在除最后一个字符以外的每个字符后面，与已有的 `letter-spacing` 相加；`lengthAdjust="spacingAndGlyphs"` 也按字距处理（长度一致，字形不拉伸）。自然宽度取自字宽表，未收录的字体有误差 | svg2ooxml 把字距写成千分之一 px（应为百分之一磅），字符被拉开十几倍 |
| 竖排文字（`writing-mode` 为 `tb` / `vertical-rl` / `vertical-lr` / `sideways-*`）是一个自上而下的文本框（`text_encode.paragraph_plan` + `text_runs._stand_up`）：宽 1.5 em、以 x 居中、从 y 开始（`text-anchor` 沿列方向生效），`a:bodyPr vert="eaVert"`（拉丁字母顺时针转 90°，汉字直立）；`text-orientation: upright` 写成 `wordArtVert`，`sideways` 写成 `vert` | svg2ooxml 的文本框仍是横排的位置和尺寸，`vertical-lr` 被写成自下而上（`vert270`） |
| 希伯来文 / 阿拉伯文只按 `text-anchor` 和 `direction` 对齐（`text_encode.paragraph_plan`）：文档方向为 ltr 时 start 左边缘在 x、end 右边缘在 x，不加 `rtl`；`direction="rtl"`（可继承自 `<g>`）时对齐方向镜像并写 `rtl="1"` | svg2ooxml 见到这些文字就标成从右到左并把对齐方向反过来，文本框却按从左到右放置，文字偏出一个文本框的宽度 |
| 沿直线路径的文字（`<textPath>` 引用的路径是一条直线）改写成普通文字（`text_path.py`）：放在 `startOffset` 指定的点上，按路径方向旋转，按 `text-anchor` 对齐，保留 `<tspan>` 和样式。沿曲线的文字（`text_path_pieces.py`）切成若干段直的文字：每段尽量长，只要它的基线（该段下面的弦）离曲线不超过 0.08 em；每段是一个普通的可编辑文本框，从它第一个字符在路径上的位置开始，按弦的方向旋转。平缓的曲线只有一两段，很紧的圆弧每两三个字母一段；字符在路径上的位置按字宽表计算 | svg2ooxml 生成一个位于幻灯片原点的艺术字文本框，远离路径 |

转换时传的策略：`image.colorspace_normalization=skip`（默认会丢位图透明通道）；
`geometry.simplify_paths=False`、`detect_preset_shapes=False`（默认会把 16 段以上的折线按 1–1.5px 容差拟合成曲线，小图标走形）。

## 核对方式与现状

- **没有在真 PowerPoint 里打开验证过**，核对只在 LibreOffice 里做。
- 字体：SVG 用的网络字体（Open Sans、Tinos、Playfair Display 等）在没装这些字体的电脑上会被替换，字宽会有出入。
- 每项特性"做到什么程度、怎么验证、哪些是已知近似"不在本文里列举，统一记在特性表 `acceptance/features.toml`
  （由后续任务创建，目前尚不存在），验收阈值见已冻结的 `acceptance/thresholds.toml`。
- 上游 SVG 自身的问题不在本工具范围：内嵌位图 base64 损坏、模型把图画错等。
