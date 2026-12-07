# 验证记录

验证日期：2026-12-07。技能代码版本：4.20。

本记录说明发布整理时实际检查的范围，不代表所有宿主、操作系统、依赖版本和论文内容均已验证。此次未修改技能脚本。

## 环境与依赖

基础验证使用 Windows 上已有的以下环境：

| 项目 | 实际版本 | 用途 |
|---|---|---|
| Python | 3.14.7 | Python 工具运行 |
| Node.js | 24.22.3 | JavaScript 语法检查 |
| PyMuPDF | 1.28.2 | 合成 PDF 创建及实际裁图 |
| Pillow | 12.3.0 | 图片尺寸和原始像素信息检查 |
| pypdf | 未安装 | 验证缺失时的显式降级行为 |
| python-pptx | 1.0.2 | 仅用于生成测试 PPTX，不是项目运行依赖 |

脚本使用 `hashlib.file_digest`，因此要求 **Python 3.11+**；这里实际运行验证的是 Python 3.14.7，没有验证所有中间版本。

`requirements.txt` 列出基础功能的 PyMuPDF 和 Pillow；`requirements-pdf-analysis.txt` 另外包含可选的 pypdf。基础清单不限制版本，`requirements-tested.txt` 记录已经验证的直接依赖版本快照，不能据此推断其他版本均可用，也不锁定传递依赖。

另外在仓库外新建的独立虚拟环境中安装并验证了以下版本，没有改动系统 Python 的依赖：

| 项目 | 实际版本 | 验证用途 |
|---|---|---|
| Python | 3.14.7 | 独立虚拟环境 |
| PyMuPDF | 2.2 | 实际 PDF 裁图 |
| Pillow | 13.0.0 | 图片尺寸读取 |
| pypdf | 7.3.0 | PDF 原生像素分析 |
| PyYAML | 6.0.4 | 技能结构验证器使用；本项目脚本不直接导入它 |

该环境完成依赖安装，`pip check` 未发现损坏或冲突的依赖，并补测裁图和 PDF 图片分析两个实际命令。按 `requirements-pdf-analysis.txt` 执行安装命令也成功，已安装包满足清单要求。`requirements-tested.txt` 采用该环境的 PyMuPDF、Pillow、pypdf 三包精确版本；PyYAML 未列为本项目的直接依赖，但 PyMuPDF 2.2 也会间接安装它。基础环境的 21 次检查没有在新环境中全部重复执行。

## 静态检查

- 11 个 Python 文件通过 AST 语法解析。
- 1 个 JavaScript 模块通过 `node --check`。
- 2 个 JSON 文件可以解析。
- Markdown 中指向包内文件的相对链接均有对应文件。
- Python 本地模块引用均有对应文件。
- `skill-creator` 提供的 `scripts/quick_validate.py` 技能结构验证通过；在独立虚拟环境中使用 `python -X utf8 -B` 运行，以显式指定 UTF-8，避免验证器受 Windows 默认文本编码影响。

## 命令行启动

以下 10 个命令行入口均通过 `python -B <脚本> --help`，退出码为 0：

`crop_pdf.py`、`image_quality.py`、`image_sources.py`、`pptx_inventory.py`、`reader_bridge.py`、`reading_insights.py`、`reading_state.py`、`report_delivery.py`、`report_plan.py`、`report_style.py`。

`pdf_image_quality.py` 是库模块，没有命令行入口。启动检查仅证明参数解析和对应导入可用，不代表全部子命令均已行为验证。

## 合成输入行为检查

全部输入均为专门生成的合成 PDF、PNG 和 PPTX，没有使用真实论文、个人阅读记录或私有材料。测试输出位于仓库外；通过 `-B` 禁止生成字节码，测试前后脚本文件的 SHA256 一致。

| 检查 | 结果 |
|---|---|
| PDF 实际裁图 | 指定 200×100 PDF 点的区域、144 DPI，输出 PNG 为 400×200 像素；元数据中的图片 SHA256 与实际文件一致。 |
| 覆盖保护 | 同一输出再次裁图且未指定 `--overwrite` 时返回失败，原输出哈希不变。 |
| pypdf 缺失 | 裁图成功；原生像素分析显式记录 `source_kind=unknown` 和 `MISSING_DEPENDENCY`。 |
| 原始 PNG 检查 | 识别合成原始位图为 320×200 像素，记录的哈希与实际文件一致。 |
| 阅读会话 | 初始化成功；切换为标准模式后修订号递增且阅读位置不变；过期修订号被拒绝，当前状态保留。 |
| 追问台账与 PPT 桥接 | 创建空台账并生成阅读摘要准备文件成功；未把空台账当作已覆盖真实追问。 |
| PPTX 盘点 | 正确读取合成 PPTX 的 1 页、原生文本和 1 张图片，没有报告错误级问题。 |
| 版式资源 | 版式注册表和随包模块读取成功，默认模块 `01-editorial-research` 可用。 |

基础验证共执行 21 次脚本命令，包括 10 次启动检查及上述行为检查；拒绝覆盖和修订冲突的非零退出码属于预期结果。

独立虚拟环境中另外执行 2 次命令：`crop_pdf.py` 实际裁图，以及 `image_quality.py inspect --pdf`。两者均返回 0，PDF 分析均为 `source_kind=raster`、`analysis_complete=true`，没有记录分析问题。合成输入的裁片包含 320×180 个原生像素，换算整裁片有效像素为 400×200，与已知的图像放置与裁切几何一致；输出图片的 SHA256 与元数据一致，裁图字节与基础环境结果相同。

## 未覆盖的范围

- 没有运行从真实论文输入到 AI 讲解、逐页编排、宿主 PPTX 导出及视觉验收的完整流程。
- 没有验证实际 PowerPoint/LibreOffice 打开效果、字体替换或跨宿主 Artifact Tool 接口兼容性。
- 没有覆盖全部 CLI 子命令、复杂 PDF/PPTX、异常输入或所有安全边界。
- PDF 原生像素分析只验证了上述合成单例，不能外推为复杂透明度、旋转、遮罩或所有 PDF 的分析均可靠。
- 没有验证 Linux、macOS 或所有 Python/Node/第三方库版本。
- 当前 PyMuPDF 对 `fitz` 导入给出弃用提示；该导入在已测版本正常工作，未来版本兼容性需要继续验证。

该项目应按“AI 宿主技能与辅助工具”说明和发布，不能据此声称是可独立运行或已全面验证的一键论文/PPT 应用。
