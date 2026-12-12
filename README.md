# svg2pptx

把 SVG 转成 PowerPoint 里**可以直接编辑**的幻灯片：矩形、线条、箭头、渐变、文字都是原生对象，不是一张截图。

设计用途是接在图像模型（如 `gemini-nano-banana-3` 的分层 SVG 输出）后面，组成「图片 → SVG → PPTX」的流程。本仓库只负责后一步。

转换核心是开源库 [svg2ooxml](https://github.com/BramAlkema/svg2ooxml) 0.8.2。本项目不修改它，只在它前后各加一层：转换前把 SVG 改写成它能正确处理的形式，转换后修正它输出里的缺陷；并把每次转换放进有时间和内存上限的子进程，使服务可以安全地处理不可信的上传文件。

## 快速开始

需要 Linux 和 Python 3.13 及以上（svg2ooxml 的要求）。

```bash
git clone https://github.com/Lauorie/svg2pptx.git
cd svg2pptx
uv venv --python 3.13 .venv
uv pip install -p .venv/bin/python -r requirements.lock -e .

.venv/bin/svgpptx out examples/demo.svg
# 最后一行应为：converted 1, failed 0, skipped 0 -> out/pptx
```

没有 `uv` 时：`python3.13 -m venv .venv && .venv/bin/pip install -r requirements.lock -e .`

用 PowerPoint 打开 `out/pptx/demo.pptx`，里面的每个形状和每段文字都可以单独选中、修改。

## 使用

### 在服务里调用

```python
from pathlib import Path
from svgpptx import Converter

converter = Converter()          # 进程启动时创建一次，可在多个线程间共用

result = converter.convert_file(Path("figure.svg"), Path("figure.pptx"))
if result.ok:
    print(result.warnings)       # 成功，但可能有需要提示用户的事
else:
    print(result.error_code, result.error_message)

converter.close()                # 服务退出时调用
```

- 输入有问题时不抛异常，一律通过 `result.ok` 和 `result.error_code` 返回；失败时不会创建或改动目标文件。
- 已有 SVG 文本时用 `converter.convert_text(svg_text, Path("figure.pptx"))`。
- 使用 gunicorn 等会 fork 的服务器时，在每个工作进程里各创建一个 `Converter`。

### 命令行

```bash
.venv/bin/svgpptx OUT_DIR 文件或目录... [--force]
```

结果写到 `OUT_DIR/pptx/`，每个文件的转换记录追加到 `OUT_DIR/pptx_records.jsonl`。退出码 `0` 表示全部成功，`1` 表示有文件失败，`2` 表示没有找到 SVG。

## 资源与并发

每次转换都在预先启动的子进程里进行，超时或超内存时子进程被终止，调用方得到明确的错误码，其他请求不受影响。

| 配置项（`IsolationConfig`） | 默认值 | 含义 |
|---|---|---|
| `workers` | 2 | 子进程个数，即同时进行的转换数 |
| `deadline_seconds` | 30 | 一次调用的总时间上限，含排队 |
| `queue_seconds` | 10 | 排队等待空闲子进程的上限，超过返回 `busy` |
| `memory_bytes` | 2 GiB | 单次转换的内存上限 |

实测参考（开发机，默认配置）：普通图单张中位数约 0.3 秒、95 分位约 1.5 秒，子进程峰值约 300 MB；100 MB 的 SVG 约 6.5 秒、480 MB。建议为服务预留 4 GB 以上内存。输入文件上限默认 256 MiB（`ConverterConfig.max_svg_bytes`）。

## 错误码

`result.error_code` 的全部取值：

| 取值 | 含义 | 建议给用户的提示 |
|---|---|---|
| `input_not_found` | 输入文件不存在或不可读 | 上传失败，请重试 |
| `input_too_large` | 文件超过大小上限 | 文件过大 |
| `not_utf8` | 文件不是 UTF-8 文本 | 文件格式不正确 |
| `invalid_svg` | 内容不是 SVG | 文件格式不正确 |
| `empty_svg` | SVG 里没有可画的内容 | 图片为空 |
| `nesting_too_deep` | 嵌套层数过深 | 图片过于复杂 |
| `too_complex` | 图形数量超过上限（消息里有实测值和上限） | 图片过于复杂 |
| `busy` | 所有子进程都在忙 | 稍后重试（可返回 503） |
| `timeout` | 超过时间上限 | 图片过于复杂 |
| `out_of_memory` | 超过内存上限 | 图片过于复杂 |
| `output_not_writable` | 目标位置无法写入 | 服务端错误 |
| `conversion_failed` | 转换过程出错，详见 `error_message` | 转换失败 |

## 警告

转换成功但结果可能与原图有出入时，`result.warnings` 里会有以下取值，建议提示用户核对：

| 取值 | 含义 |
|---|---|
| `xml_recovered` | SVG 不是合法 XML，按容错规则解析 |
| `external_images_dropped` | 以路径或网址引用的图片被去掉（只支持 base64 内嵌图片） |
| `unreadable_bitmaps` | 有内嵌图片数据损坏，已去掉 |
| `invalid_geometry` | 有无效的几何数值，部分图形未画出 |
| `text_clipped` | 沿路径排列的文字超出路径长度，超出部分未画出 |
| `unsupported_feature` | 用到了不支持的 SVG 特性，名单在 `result.stats["unsupported"]` |

## 安全

面向不可信输入设计：

- 转换过程不访问网络，不解析 XML 外部实体，不读取 SVG 引用的本地文件。
- 只在目标路径和私有临时目录里写文件，任何退出路径下都会清理临时文件。
- 时间、内存、文件大小、图形数量都有上限；限制无法生效时（如非 Linux 平台）拒绝启动，不会悄悄降级。

## 验证情况与已知限制

- 输出通过 ECMA-376 XSD、OPC 结构和 Open XML SDK 三种校验。
- 文字内容与无头 Chromium 渲染的 SVG 逐字对照。
- 画面对比目前只在 LibreOffice 渲染下做过，**没有做 PowerPoint 和 WPS 的自动化验证**，只有人工抽查。
- SVG 特性支持情况记录在 [`acceptance/features.toml`](acceptance/features.toml)，共 249 项：支持 87、近似 27、不支持 14，其余 121 项尚未逐项核对。常见的未覆盖情况包括图案填充、偏心的径向渐变、`display:none`、滤镜效果。
- SVG 中引用的网络字体在未安装该字体的电脑上会被替换，字宽会有差异。

## 文档

- [技术参考](docs/reference.md)：全部配置项与结果字段、隔离机制的实现、转换前后每项改写与修复及其原因。
- [许可证说明](docs/licensing.md)：以网络服务形式部署时的 AGPL 义务。
- [特性清单](docs/feature-inventory.md)

## 开发

```bash
uv pip install -p .venv/bin/python -e ".[dev]"
bin/capped -m 4G .venv/bin/python -m pytest -q
```

测试必须通过 `bin/capped` 运行，它为进程设置内存上限（依赖 systemd）；不带上限时测试会拒绝启动。部分测试需要 Chromium 和 LibreOffice。

## 许可证

[AGPL-3.0-only](LICENSE)，由 svg2ooxml 的许可证决定。以网络服务形式提供给他人使用时，需要让使用者能够获得本服务对应的源码。
