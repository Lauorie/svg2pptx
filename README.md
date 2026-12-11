# svg-to-pptx：SVG 转可编辑 PPTX

把 `gemini-nano-banana-3` 产出的分层 SVG 转成原生可编辑的 PPTX（每个 SVG 一页）。
转换核心是开源库 [svg2ooxml](https://github.com/BramAlkema/svg2ooxml) 0.8.2（**AGPL-3.0**，另有商业授权）；
本目录的代码只做两件事：转换前把 SVG 改写成它能正确处理的形式，转换后修掉它产物里的缺陷。

> 本文前半部分（"部署"到"上线前要知道的"）是给接入的后端看的；后半部分的两张表是给以后维护转换质量的人看的。

## 部署

### 1. 环境

| 项 | 要求 |
|---|---|
| Python | **3.13 及以上**（svg2ooxml 的硬性要求，3.12 装不上） |
| 系统 | Linux，纯 CPU，不需要 GPU，不需要联网（装依赖时除外） |
| 资源 | 单个转换进程峰值内存约 200 MB（实测 45 MB 的 SVG）；单张 0.1–2 秒 |
| LibreOffice | **转换不需要**。只有 `render_check.py`（人工核对用）需要 `soffice` |

### 2. 安装

把整个 `svg-to-pptx/` 目录拷到服务器（不要拷 `.venv/`，在服务器上重建）：

```bash
cd svg-to-pptx
uv venv --python 3.13 .venv
uv pip install -p .venv/bin/python -r requirements.lock   # 锁定版本，和验证过的环境一致
```

没有 `uv` 时：`python3.13 -m venv .venv && .venv/bin/pip install -r requirements.lock`。

`requirements.lock` 是验证时的精确版本；`requirements.txt` 是直接依赖的范围。
**`svg2ooxml` 必须是 0.8.2**：本目录的修复都是针对这个版本的行为写的，换版本要重新逐张核对。

### 3. 装完自检

```bash
.venv/bin/python svg_to_pptx.py /tmp/s2p_check path/to/any.svg
# 期望最后一行：converted 1, failed 0 -> /tmp/s2p_check/pptx
# 且第一行的 converter quirks 四项全为 True（说明装到的确实是 0.8.2）
```

### 4. 调用方式

**方式 A：进程内调用（推荐给常驻服务）**

```python
import sys
sys.path.insert(0, "/path/to/svg-to-pptx")     # 模块是平铺的脚本，不是安装包
from pathlib import Path
from converter import Converter

converter = Converter()                         # 进程启动时建一次，约 0.4 秒
record = converter.convert(Path("in/figure.svg"), Path("out/figure.pptx"))
if record["ok"]:
    ...   # out/figure.pptx 已写好
else:
    ...   # record["error"] 是原因；out/figure.pptx 不会被创建或改动
```

- `convert()` **不会因为输入文件有问题而抛异常**，失败一律体现在 `record["ok"] == False`。
- 目标目录不存在会自动创建。写入是"先写临时文件再改名"，不会留下半个 PPTX。
- **一个 `Converter` 不要多线程并发调用**（底层库是否线程安全没有验证过）：每个工作进程建一个，或者加锁串行。
  要并发就开多个进程，每个进程约 200 MB 内存。

**方式 B：命令行（批处理，或不想在服务进程里加载这些库）**

```bash
.venv/bin/python svg_to_pptx.py OUT_DIR SVG文件或目录 [更多...] [--force] [--pixels-per-unit 3]
```

- 输出：`OUT_DIR/pptx/<SVG 文件名>.pptx`，并向 `OUT_DIR/pptx_records.jsonl` **追加**一行记录（重转同一文件会有多行，取最后一行）。
- 已存在的 `<name>.pptx` 会跳过，`--force` 覆盖。
- 退出码：全部成功为 `0`，**只要有一个文件失败就是 `1`**（其余文件照常转完）。
- 每次启动有约 1–2 秒的固定开销（加载库 + 自检）。
- 同名文件会互相覆盖：不同来源的同名 SVG 要用不同的 `OUT_DIR`。

### 5. 记录字段（两种方式返回的是同一份）

后端只需要关心这几个：

| 字段 | 含义 | 建议处理 |
|---|---|---|
| `ok` | 是否转换成功 | `false` 时向用户报错，不提供下载 |
| `error` | 失败原因（仅失败时有） | 记日志。常见值见下 |
| `xml_recovered` | SVG 不是合法 XML，按容错规则解析的 | `true` 时结果通常是完整的，但建议记日志或提示"建议核对" |
| `images_external_dropped` | 被去掉的非内嵌图片数 | 大于 0 说明画面会缺图，建议记日志 |
| `seconds`、`pptx_bytes` | 耗时、产物大小 | 监控用 |
| `shapes`、`pictures`、`text_shapes` | 产物里的形状 / 图片 / 文本框数量 | 监控用 |

其余字段（`images_cropped`、`line_ends_fixed`、`texts_rotated` 等）是各项修复的命中次数，排查画面问题时才用得上。

常见 `error`：

| `error` 里的内容 | 原因 |
|---|---|
| `the SVG has nothing to draw` | 空文件、被截断的 SVG、根本不是 SVG |
| `SVG could not be parsed even leniently` | 内容完全不是 XML |
| `FileNotFoundError` / `UnicodeDecodeError` | 路径不对 / 文件不是 UTF-8 |

### 6. 输入要求

- UTF-8 编码的 SVG，每个 SVG 生成一页幻灯片，页面比例取 SVG 的 `viewBox`。
- 位图必须以 base64 内嵌（`data:image/...;base64,`）。指向路径、`file://`、`http://` 的图片会被**直接去掉**（记录里 `images_external_dropped` 计数）。
- 文件大小没有硬限制（内嵌位图会先被降采样），实测到 45 MB。

## 上线前要知道的

- **没有在真 PowerPoint 里打开验证过。** 50 张测试图都是在 LibreOffice 里核对的。上线前请用 PowerPoint（以及学生常用的 WPS）各打开几张确认。
- **许可证：svg2ooxml 是 AGPL-3.0。** 作为网络服务提供给用户时，要能向使用者提供本服务的对应源码（含本目录的改动）；不方便公开就需要购买它的商业授权。
- **字体**：SVG 里用的网络字体（Open Sans、Tinos、Playfair Display 等）在没装这些字体的电脑上会被替换，字宽会有出入。
- **输入来自不可信用户时**：外部实体不会被解析，非内嵌的图片引用在转换前就被去掉（底层库否则会把服务器本地的图片文件读进产物），这两点实测过。上传大小和单次转换的超时（建议 60 秒）请在接入层自己限制。

## 人工核对（可选）

```bash
# 用 LibreOffice 渲染 OUT_DIR/pptx/*.pptx，并和 OUT_DIR/render/ 或 OUT_DIR/preview/ 里的同名参考图并排
.venv/bin/python render_check.py OUT_DIR      # 结果在 OUT_DIR/pptx_compare/
```

## 转换前的改写（`svg_prepare.py` 按下表顺序调用）

| 模块 | 改写 | 原因（svg2ooxml 0.8.2 的行为） |
|---|---|---|
| `svg_lenient` | 非法 XML 按浏览器的 HTML5 规则容错解析（记录里 `xml_recovered: true`） | 模型写的 SVG 偶有 `&times;`、漏引号、标签不配对；libxml2 的容错会丢掉出错点之后的半张图 |
| `svg_css` | `<style>` 规则和 `style` 属性按层叠规则写成普通属性；字重 600 写成 700 | 通过 CSS 给的 `text-anchor` 被忽略、父级 `font-size` 压过 tspan 自己的；600 不算粗体 |
| `svg_text` | 按 SVG 规则折叠文字里的空白 | 源码换行缩进时，行内片段后的空格被吃掉（"Reasoning:Let"） |
| `svg_tspans` | 把继承来的 `text-anchor` 写到每个 `<text>` 上 | 只认写在 `<text>` 自身上的 |
| `svg_bitmaps` | 位图按矩形 `clip-path` 裁好；按 `preserveAspectRatio`（meet/slice 及各种对齐）裁切或缩框 | "裁剪 + 外层缩放"的位置算错；`preserveAspectRatio` 被忽略，直接拉伸 |
| `svg_bitmaps` | 位图降采样到"每个显示单位 3 像素"（`--pixels-per-unit`） | 拒收超过 20MB 的 SVG |
| `svg_bitmaps` | 展开引用位图的 `<use>` | 通过 `<use>` 摆放的位图被丢掉 |
| `svg_bitmaps` | 旋转/斜切的位图把变换烤进像素（透明底） | 被拉伸进包围盒；PPT 的图片本身不支持斜切 |
| `svg_markers` | 把继承来的 `marker-*` 写到每条线上；给每条带箭头的线一个唯一 `<title>` | 写在 `<g>` 上的箭头全部丢失；`<title>` 会被带到线和它的箭头轮廓上，后处理靠它认领轮廓 |
| `svg_text` | `<tspan x dy>` 分行的文字拆成每行一个 `<text>`（行内可带样式片段） | 多行文字放错位置 |
| `svg_tspans` | 嵌套 tspan 展平；`dx` 间距换成空格 | 公式一类的嵌套/位移片段丢失或跑位 |
| `svg_text` | 上下标（`dy` / `baseline-shift`）去掉位移，用私有字符做记号 | 带 `dy` 的片段被拆成独立文本框并丢掉对齐 |
| `svg_text` | 旋转文字改为"正放在锚点处"，角度记在 `<title>` 里 | 旋转丢失；旋转写在 `<text>` 上时还会把各片段的样式压平 |

## 转换后的修复（`pptx_package.py` → `pptx_slide_fixes.py`、`pptx_text_fixes.py`）

箭头和渐变几项由启动时转一张自检 SVG 决定，svg2ooxml 以后修好了会自动停用。

| 修复 | 原因 |
|---|---|
| 补 `_rels/.rels` | PyPI 上的 0.8.2 漏打了这个模板文件，产物任何软件都打不开 |
| 对调线的 `headEnd` / `tailEnd` | `marker-end` 被写到了线的起点，箭头全部反向 |
| 箭头轮廓识别成原生线端样式（三角/燕尾/开口/圆点/菱形 × 小中大）并删掉轮廓 | 工具另画一份箭头轮廓，而自带的类型和大小分类不准 |
| 认不出的自定义箭头（或颜色与线不同的）保留轮廓：终点端转回 180°，去掉误套的线条描边，取消原生线端 | 终点端轮廓方向相反；轮廓被套上线条的描边 |
| 线性渐变角度改为 `90° − 原值` | 角度写反（横向渐变条变竖向） |
| 文本框绕锚点旋转、删除漏进文字的记号并缩回宽度 | 配合预处理的旋转记号 |
| 记号字符改成原生上标/下标 | 配合预处理的上下标记号 |

转换时传的策略：`image.colorspace_normalization=skip`（默认会丢位图透明通道）；
`geometry.simplify_paths=False`、`detect_preset_shapes=False`（默认会把 16 段以上的折线按 1–1.5px 容差拟合成曲线，小图标走形）。

## 核对方式与现状

- 50 张现有 SVG 全部转换成功，逐张对照过 LibreOffice 渲染图。`render_check.py` 的相似度只能发现大面积损坏，**不能代替看图**。
- **没有在真 PowerPoint 里打开验证过**，核对只在 LibreOffice 里做。
- 字体：SVG 用的网络字体（Open Sans、Tinos、Playfair Display 等）在没装这些字体的电脑上会被替换，字宽会有出入。
- PPT 表达不了的东西做了近似：上标里的上标压成一层；同时带上下标的符号按先后排开；
  对角线性渐变在非正方形上角度可能略有出入；`marker-mid` 的轮廓原样保留为独立形状。
- 上游 SVG 自身的问题不在本工具范围：内嵌位图 base64 损坏、模型把图画错等。
