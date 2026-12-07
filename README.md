# Lumen Paper Assistant

面向中文论文阅读与文献汇报的 Codex 技能：结合论文原图讲清研究问题、设计思路和证据，并在宿主工具支持时制作可编辑的 PPTX。

本项目包含技能指令、参考指南和辅助脚本，需在支持本地技能、文件读取与相应工具的宿主中使用。它不是独立桌面应用，也不自带大模型、PPT 生成引擎或预览服务。

| 项目 | 名称 |
| --- | --- |
| 项目品牌 / 仓库名 | Lumen Paper Assistant / `lumen-paper-assistant` |
| 内部技能 ID / 安装文件夹 | `paper-design-reading` |
| 技能版本 | `4.20` |
| 界面显示名称 | 文献阅读与汇报 PPT |

仓库名与技能 ID 用途不同。安装时保留 `paper-design-reading` 文件夹名称，调用时使用对应技能。

## 能做什么

| 模式 | 适合的需求 | 主要交付 |
| --- | --- | --- |
| 标准模式 | 想循序渐进读懂一篇论文 | 先建立全文主线，再按研究逻辑结合原图分阶段讲解 |
| 精简模式 | 想快速掌握核心内容 | 通读后一次概括研究问题、思路、结果、创新和不足，通常约 2000 中文字 |
| 详细模式 | 想结合补充材料与代码深入理解 | 梳理可取得的正文、附件、数据与实现，核对跨来源证据，再沿主线深入讲解 |

另外支持：

- 保留阅读进度、已核实结论和追问记录，续读或切换模式时复用已有工作。
- 制作文献汇报 PPT；也可明确要求适合独立阅读的自学课件。
- 登记原图来源、检查图片采样质量，并辅助核验 PPT 中的文字、图片与可编辑对象。

详细模式中的代码阅读以静态分析为范围，不自动运行论文仓库、安装其依赖、训练模型或复现实验。制作 PPT 需明确提出；普通阅读不会自动扩展成整份幻灯片。

## 开始前准备

- 能使用本地技能的 Codex 环境，以及读取论文文件所需的工具权限。
- 待阅读的论文 PDF；需要详细模式时，可同时提供补充材料和代码位置。
- 运行本项目附带的 Python 脚本时，使用 **Python 3.11 或更新版本**。具体依赖见下文。
- 制作 PPT 时，宿主需提供实际的 PPTX 生成、导出和逐页渲染 / 查看能力。

本项目不要求单独配置 OpenAI API key；模型使用与登录方式由你正在使用的宿主决定。

## 手动安装技能

以下位置依据 [OpenAI 官方技能指南](https://developers.openai.com/codex/skills)。本文说明本地手动安装方式；本仓库尚未打包成插件目录中的可安装插件。

1. 在 GitHub 仓库中选择 **Code → Download ZIP**，或取得本项目提供的 `lumen-paper-assistant-v4.20-github.zip`，然后解压。
2. 打开解压后的仓库根目录，找到 **直接包含 `SKILL.md` 的 `paper-design-reading` 文件夹**。
3. 选择下表中的一个安装范围，把整个 `paper-design-reading` 文件夹复制进去。只复制技能文件夹，不把整个仓库目录当作技能安装。

| 安装范围 | 安装后的路径 | 适合情况 |
| --- | --- | --- |
| 当前项目 | `<你的论文工作目录>/.agents/skills/paper-design-reading/SKILL.md` | 推荐首次尝试，只在该项目中使用 |
| 当前用户 | `~/.agents/skills/paper-design-reading/SKILL.md` | 希望在多个项目中使用 |

Windows 中 `~` 指你的用户主目录，例如 `C:\Users\你的用户名`；可在文件管理器中用 `%USERPROFILE%` 打开它。项目级安装后，在对应论文工作目录中打开 Codex。

**若目标位置已有同名技能，不要直接合并或覆盖。** 先检查已有版本；决定更新时，先将旧版备份到技能搜索目录之外，再替换。不同搜索位置中的同名技能不会自动合并，可能同时出现在选择器中。

4. 检查目录层级，确保不是 `.../paper-design-reading/paper-design-reading/SKILL.md`。技能目录应类似：

```text
.agents/skills/
└── paper-design-reading/
    ├── SKILL.md
    ├── agents/
    ├── references/
    └── scripts/
```

5. Codex 会自动发现技能变化。若技能仍未出现，重启 Codex 后再检查技能列表；同时确认打开的工作目录和安装路径正确。

源码 ZIP 解压后还包含 README、许可证和依赖清单等仓库文件。保留这份源码目录，以便查看说明、安装依赖及后续更新。

## 安装脚本依赖

以下命令均在**解压后的仓库根目录**执行，也就是能看到 `requirements.txt` 的目录。虚拟环境保存在这里，不放进技能安装目录。

先运行 `python --version`，确认版本至少为 3.11。Windows PowerShell 示例：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`requirements.txt` 提供 PDF 裁图和图片检查使用的 PyMuPDF、Pillow。若还需要分析 PDF 内嵌位图的原生像素与采样质量，安装可选依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-pdf-analysis.txt
```

macOS / Linux 使用对应的 Python 命令和虚拟环境路径：

```bash
python3 --version
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
# 可选：PDF 内嵌位图分析
./.venv/bin/python -m pip install -r requirements-pdf-analysis.txt
```

可选 PDF 分析依赖为 `pypdf`。缺失时，相关源图分析会记录未知或不可用，不能据此认定图片质量已经通过。

若希望使用本次发布在 Windows / Python 3.14.7 下验证过的依赖版本，可用 `python -m pip install -r requirements-tested.txt` 安装版本快照（包含可选 PDF 分析依赖），并将命令中的 `python` 替换为上面的虚拟环境解释器。快照及验证范围见 [验证说明](VALIDATION.md)，它不代表所有系统或 Python 版本均已验证。

**安装依赖不会自动让宿主切换 Python。** 请把虚拟环境解释器的实际绝对路径告诉 Codex，并要求运行本技能脚本时使用它，例如仓库中的 `.venv/Scripts/python.exe`（Windows）或 `.venv/bin/python`（macOS / Linux）。如果宿主只能使用自己的运行环境，需要在宿主支持的环境中提供这些依赖。

只有使用 `scripts/report_layout.mjs` 排版组件时才涉及 JavaScript / Node.js。该模块供兼容的宿主 `artifact-tool` 接口调用，不是独立 PPT 导出器，也没有 `npm start` 启动步骤；宿主需自行提供相应运行时和接口。常规阅读无需为这个组件额外安装 Node.js。

## 调用示例

Codex CLI / IDE 可输入 `$` 选择技能，也可通过 `/skills` 查找。支持技能选择的桌面界面可用 `@` 或技能列表选择“文献阅读与汇报 PPT”。以下示例采用 `$paper-design-reading` 写法；在界面中已选中技能时，直接输入后面的需求即可。

上传论文或提供宿主可读取的文件路径后，可以这样开始：

```text
使用 $paper-design-reading，按标准模式带我读这篇论文。先说明研究问题和全文主线，再逐步结合原图讲解。
```

```text
使用 $paper-design-reading，按精简模式总结这篇论文，说明设计思路、关键结果、创新和不足。
```

```text
使用 $paper-design-reading，按详细模式阅读这篇论文及补充材料，并静态核查我提供的代码。先说明可取得的资源与实际缺口。
```

```text
使用 $paper-design-reading，为这篇论文制作一份面向课题组的文献汇报 PPT，时长约 15 分钟，使用论文原图，并交付可编辑的 PPTX。
```

后续可以说“继续”，或说明“从当前位置切换为详细模式”。制作 PPT 时补充汇报对象、时长、语言和重点；需要自学课件时明确写“适合独立阅读的自学课件”。

## 输出与使用边界

- 阅读状态、追问和素材缓存默认保存在论文工作目录的 `paper-reading-cache/<paper-id>/` 中，用于后续恢复；不应写进技能安装目录。
- 生成与预览 PPT 依赖宿主工具。安装 Python 图片依赖并不意味着已经具备 PPT 生成功能；缺少导出或渲染工具时，只能完成当前环境支持的部分。
- “可编辑 PPTX”主要指标题、说明、表格和自行绘制的流程等原生对象。论文原图可以作为位图保留，其内部数据与文字不会因此自动变成可编辑对象。
- 图片采样、来源哈希与对象检查各有范围，不能替代对论文内容和最终页面的实际查看。
- 本项目不附带论文、商业模板、字体或示例实验素材；使用时保留实际资料的来源与适用授权。

## 项目文件

```text
lumen-paper-assistant/
├── README.md
├── LICENSE
├── NOTICE.md
├── CHANGELOG.md
├── VALIDATION.md
├── requirements.txt
├── requirements-pdf-analysis.txt
├── requirements-tested.txt
└── paper-design-reading/
    ├── SKILL.md
    ├── agents/openai.yaml
    ├── references/
    └── scripts/
```

- [技能入口](paper-design-reading/SKILL.md)：具体阅读与汇报流程。
- [版本说明](CHANGELOG.md)：本次发布内容和版本记录。
- [验证说明](VALIDATION.md)：实际检查范围及尚未验证的能力。
- [来源与致谢](NOTICE.md)：设计方法、参考来源与第三方说明。
- [MIT 许可证](LICENSE)：Copyright © 2026 Lumen（路明）。本项目代码与文档采用 MIT；第三方依赖与资料遵循各自许可，具体说明见 [NOTICE.md](NOTICE.md)。

反馈问题时，请提供所用技能版本、宿主与系统、触发步骤、错误信息或预期结果。涉及论文和个人文件时，尽量提供可公开的最小示例。
