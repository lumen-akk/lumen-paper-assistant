# 参考来源与第三方材料说明

本文件汇总核心技能文档已经记录的设计参考。它不替代第三方的使用条款，也不表示这些来源的当前许可已经核实。本仓库的软件许可不授予第三方模板、照片或其他素材的使用与再分发权利。

## PPT Master

[paper-design-reading/references/ppt-layout.md](paper-design-reading/references/ppt-layout.md) 记录了以下设计方法参考：

- [PPT Master：规划原则](https://github.com/hugohe3/ppt-master/blob/main/skills/ppt-master/references/plan-core.md)
- [PPT Master：页面设计](https://github.com/hugohe3/ppt-master/blob/main/skills/ppt-master/references/executor-base.md)
- [PPT Master：视觉审查](https://github.com/hugohe3/ppt-master/blob/main/skills/ppt-master/references/visual-review.md)

原文说明已经提炼本技能需要的规则，使用本技能无需安装该项目、运行其脚本或重新阅读这些外部文档。本次发布整理保留上述引用，不引入或另行声明 PPT Master 的许可证。

## 汇报样式参考

以下内容来自 [01-editorial-research/style.json](paper-design-reading/references/ppt-styles/01-editorial-research/style.json) 中已有的 `sources` 声明：

| 来源 | 已记录的参考范围 | 原有材料与使用边界 |
| --- | --- | --- |
| [Gridline / NewCoral](https://graphicriver.net/item/gridline-design-case-study-powerpoint-template/63541307) | 模块网格、细线与视觉层级、中央大图配两侧解释的关系 | 付费源文件未购买、未打包；模块只记录一般设计原则与自定参数。使用原模板需另按官方渠道取得许可。 |
| [Clean Minimal / SlidesCarnival / 44606](https://www.slidescarnival.com/template/clean-minimal/44606) | 整齐分栏、章节与子主题的网格组织、图文对照 | 模块不包含源 PPTX 或照片。若实际采用官方模板，需按 [SlidesCarnival 使用条款](https://www.slidescarnival.com/terms-of-use) 保留所需署名与素材说明。 |
| [Glide / Slidor](https://www.slidor.fr/glide) | 统一边距、大图与解释的比例、单一强调色 | 源模板未打包；如需实际套用，通过官方渠道获取，并遵守其使用与再分发条件。 |

本次整理没有把这些外部模板、照片或许可证文件加入发布包；上述链接用于保留可追溯的参考来源。

## Python 依赖

以下许可信息取自本次独立验证环境中安装的软件包元数据；完整条款以对应项目发布的许可文件为准。

| 依赖 | 本次独立验证版本 | 元数据声明的许可 |
| --- | --- | --- |
| [PyMuPDF](https://pypi.org/project/PyMuPDF/) | 2.2 | GNU Affero GPL 3.0 或 Artifex 商业许可（双重许可） |
| [Pillow](https://pypi.org/project/Pillow/) | 13.0.0 | MIT-CMU |
| [pypdf](https://pypi.org/project/pypdf/) | 7.3.0 | BSD-3-Clause |

本项目采用 MIT，不改变这些依赖自身的许可条件，尤其不把 PyMuPDF 的许可改为 MIT。发布压缩包只包含本项目源码和依赖清单，不包含这些第三方软件包。本项目脚本不直接导入 PyYAML；技能结构验证器会用到它，部分版本的第三方依赖也会间接安装它。
