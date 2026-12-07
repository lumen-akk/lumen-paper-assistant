# 逐页计划与核验

完整汇报在排版前保存一份可续作的逐页计划，供生成器直接读取章节、内容与设计参数。已有自然语言计划就在原处补齐必要决定；需要运行结构检查或复用生成代码时，将相应记录渐进迁移到 JSON，保留原笔记链接，不再手写第二份重复提纲。局部修改或样张只记录受影响页面与理解它们所需的上下文，不强制补齐全稿。

## 最小接口

`report-plan.json` 使用 `schema_version: 1`，各 ID 在同类记录内唯一，页序以 `slides` 数组为准。

| 字段 | 内容 |
|---|---|
| `audience` | `known_concepts`：观众已经理解的概念 ID 列表；`goal`：本次报告希望达成的理解目标。陌生概念不能因讲者熟悉就加入已有基础。 |
| `scope` | 可省略，默认 `{"kind":"full"}`；样张／局部计划用 `kind: "partial"`。`external_concepts` 可写为 `{"concept-id":"在现有稿件某页已经解释，或本次样张的明确前提"}`，不能用来掩盖完整报告缺少必要背景。 |
| `sections` | `[{"id":"design","title":"方案设计"}]`，章节 ID 与标题一一对应。背景不必属于研究章节；总览与页眉直接读取此映射。 |
| `assets` | 准备使用的证据定位，形如 `[{"id":"comparison","source":"正文完整出处或已核实文献索引","locator":"结果段／图面板／附件位置／代码路径与版本"}]`。正文段落也可作证据，必要时附 `path`、`kind`。这不是最终图片来源登记。 |
| `slides` | 顺序页面记录，见下例。`cover`、`sources` 只需 `id`、`role`、`title`；其他内容页记录问题、理解目标、概念、证据、结论、限定和衔接。 |
| `reader_context`、`reader_coverage` | 有本篇阅读问题台账时，按 [自补充机制](reader-to-ppt.md#计划映射与成品检查) 绑定台账版本、关注取舍及重要问题的实际页面解释。已解决问题仍可必需，不能只采纳未解问题。 |
| `style` | 使用版式模块的新稿记录 `id/version/lock_path/lock_sha256/adjustments`，按 [版式模块与回溯](ppt-styles.md) 冻结完整规则与参数。旧计划没有此字段保持兼容，不因新默认而换版式。 |

内容页示例（字段是内部规划，不印成固定页面栏目）：

```json
{
  "id": "compare-options",
  "role": "research",
  "title": "候选方案的比较",
  "section_id": "design",
  "question": "哪种改动在相同条件下改善目标指标？",
  "understanding_goal": "理解比较依据，以及为什么继续验证该方案。",
  "requires": ["measurement-meaning"],
  "teaches": ["comparison-baseline"],
  "evidence": ["comparison"],
  "conclusion": "填写经正文和图注核查、带实际比较基准的结论。",
  "limitations": ["填写会改变结论理解的条件；确实无须补充时使用空列表。"],
  "next": "下一页解释为什么还需要检验另一项性能。"
}
```

`role` 使用 `cover/background/outline/research/summary/sources/other`。研究页必须有有效 `section_id` 与至少一条证据引用；其他页不强制归入研究章节。`requires`、`teaches`、`evidence`、`limitations` 没有适用项时保留 `[]`；`next` 在计划末页可为 `""`。概念 ID 按含义稳定复用；`requires` 应能由受众基础、已解释的前页、外部已讲上下文或本页的 `teaches` 满足。同页解释必须实际安排在使用前，工具不能判断解释是否充分。

共享 `design` 接口供生成器与排版辅助工具使用，单位为 CSS px，`leading` 是行高倍数。画布、字号、行高为正数，边距和间距可为零但不能占满可用区域；色值使用 `#RRGGBB` 或 `#RRGGBBAA`。未声明 `design.title_hierarchy` 时保持旧默认：章节标题字号大于本页主题字号。新正式展示以本页主题为主，记录 `"title_hierarchy": {"primary": "topic", "basis": "当前正式展示采用小章节导航和突出的本页主题；旧稿沿用已冻结层级"}`；主标题字号仍必须严格大于另一个标题角色，字段只允许 `primary`（chapter/topic）与非空 `basis`。生成器读取同一配置，不改标题含义或互换角色来骗过检查。数值按当前任务设置，下面仅为旧默认示例：

```json
{
  "canvas": {"width": 1600, "height": 900},
  "margin": 64,
  "gap": 24,
  "font_family": "Microsoft YaHei",
  "colors": {"ink": "#16343E", "accent": "#00858C", "muted": "#60727A"},
  "text_roles": {
    "chapter": {"size": 48, "leading": 1.15},
    "topic": {"size": 32, "leading": 1.2},
    "body": {"size": 28, "leading": 1.35},
    "caption": {"size": 24, "leading": 1.3}
  }
}
```

可增加封面等文字角色和布局、讲稿等字段；不用删掉已有计划的额外信息。生成器应从此接口读取样式，不能维护另一份章名和字号常量。工具不规定论文、页数、汉字数或所有页面的固定构图。

使用模块时，`design` 从快照参数初始化，再保留本篇最终实际值；与初始参数不同的原因记在 `style.adjustments`。页内构图可在现有 `slides` 条目添加 `layout_variant`，不改变内容字段。`report_plan.py check` 有 `style` 才核对快照身份、完整性及调整记录，整个检查不读取安装目录中的当前版式；清除或升级模块不会使旧计划依赖失效。

封面使用独立的 `design.cover_text_roles`，包含 `english/chinese/publication` 三组 `{size,leading,font_family?}`。字号和行高为有限正数，英文原题字号严格大于中文译名；英文字体省略时取 Times New Roman，中文和期刊省略时取实际 `design.font_family`。新稿在选定版式中保存这三组参数，不能从正文小章节／大页主题的字号反推封面。旧设计没有此字段保持原封面行为，已有页内覆盖不丢失。封面例子如下，实际字号按完整论文标题校准：

```json
{
  "cover_text_roles": {
    "english": {"size": 52, "leading": 1.1, "font_family": "Times New Roman"},
    "chinese": {"size": 30, "leading": 1.2},
    "publication": {"size": 24, "leading": 1.2}
  }
}
```

## 检查与小范围续作

```text
python "<skill>/scripts/report_plan.py" check --plan report/report-plan.json --out report/plan-check.json
python "<skill>/scripts/report_plan.py" check --plan report/report-plan.json --slides compare-options --out report/changed-plan-check.json
python "<skill>/scripts/report_plan.py" check --plan report/report-plan.json --roster report/rendered-roster.json --out report/final-plan-check.json
python "<skill>/scripts/report_plan.py" check --plan report/report-plan.json --reader-ledger "<session>/reader-insights.json" --out report/reader-plan-check.json
```

`--slides` 只校验列出的页面内容，共享章节、设计和素材注册仍检查；保留计划中更早页面的已讲概念作为上下文。只做一页样张时也可直接提交仅含该页的 `partial` 计划，并声明外部已讲概念。未检查部分不能称为已通过。

`--roster` 为生成器实际使用的页面清单（JSON 数组，每项 `id/title/section_id`；非研究页可无章节），用于检查页序、多页／漏页和标题／章节映射。样张计划同样严格匹配整份样张的页清单，只有显式 `--slides` 局部核对才过滤范围外页面。可带 `section_title` 以核对可见章名。应由真实生成步骤导出，不能为通过检查把计划原样另存冒充成品清单；它仍不代替对最终 PPT 的渲染核对。

输出包含 `ok/errors/warnings/checked_slide_ids/plan_sha256`，失败退出码非零；读取 `ok`，不能以生成报告文件代表通过。没有 `--roster` 时会提示尚未检查实际页清单。输出默认不覆盖，更新已有报告须加 `--overwrite`；即使加此选项也禁止覆盖输入。支持 UTF-8 BOM。

标题层级配置只改变两个标题角色的主次比较。必要标题、正文语义字段、知识顺序、证据引用、台账与成品文字核验继续执行；不跳过整个计划或 bridge 检查。它本身不核对实际 PPT 字号或未映射正文；新稿通过下方全文契约核对，仍不代替最终逐页渲染。

检查发现重复 ID、章节或素材引用失效、前置概念使用早于解释、研究证据缺失、必要字段缺失和明显无效的设计数值。通过仅证明声明结构相容，**不证明背景讲清、前置知识确实已教会、证据来源真实或结论正确**。仍须结合正文、图注及必要补充材料核查语义，并实际检查代表页和最终页面。

有关联阅读台账时，另核对本篇身份、台账哈希及重要问题的安排。旧计划没有关联历史时保持兼容并提示尚未核查，不能据此宣称阅读重点已经进入成品。最终用 `reader_bridge.py check --pptx` 核对解释要点是否落在实际可见页面，并人工检查内容充分性；只填写 `reader_coverage` 不等于成品已经讲清。

## 最终可见文字契约与数据保全

新稿生成前在每页冻结 `visible_texts`，每项为 `{name,text,role,size_css_px?,font_family?,cover_role?}`；名字唯一，角色为 chapter/topic/body/caption。覆盖页眉、全部正文、必要限定和脚注；正文唯一 topic 的 text 等于本页 title。字号、字体默认取 design，可显式记录页内覆盖值。章节序号和章名保存为同页 `navigation_text`，并读取 sections 映射；生成器与契约使用同一输入，不能事后将成品抄回契约。

新版封面单独声明三个 `cover_role`：英文原题 `english`（原 role 为 chapter）、中文译名 `chinese`（原 role 为 topic）、期刊年份 `publication`（原 role 为 body），每种唯一。封面计划的 `title` 等于完整英文原题，中文译名不是本页主题标题。其默认字号／字体按 `design.cover_text_roles` 解析，显式的页内字号与字体覆盖仍优先；检查完整原题、三组可见文字、实际英文大于中文和最终运行字体／字号。正文 chapter/topic 主次不应用于封面，也不互换原文字角色以骗过检查。没有新封面参数与 `cover_role` 的旧契约沿用原标题映射及字体解析；其普通文字与最终导出核验仍执行。

```text
python "<skill>/scripts/report_delivery.py" check --plan report/report-plan.json --pptx output/final.pptx --review report/actual-review.json --out report/delivery-check.json
python "<skill>/scripts/report_delivery.py" compare --baseline input/original.pptx --pptx output/final.pptx --out report/data-preservation.json
```

修改或导入已有 PPT 时，check 也可带 `--baseline`。图表缓存、公式、工作簿绑定及原生表格对照输入；合法的无工作簿缓存图仍可通过。输入有工作簿而输出丢失、缓存变化、断链等不得静默交付。工作簿字节或绑定改变但仍存在时需复核，不能只凭缓存一致判定数据可编辑性保全。本检查不修复渲染器，也不执行 Excel 公式；有意更换数据或对象页序须重新建立经核查的基线，不能用范围开关掩盖差异。

`actual-review.json` 绑定最终 pptx_sha256，pages 按最终页序记录 page、png_path、png_sha256、viewport_pixels，以及实际检查后的 text_readable、conditions_readable、images_readable、no_unintended_occlusion、semantics_checked 布尔值。必须实际打开对应尺寸的每页后填写，不能由生成代码自动置真。程序只验证记录和身份，遮挡、图中小字及语义由人工检查。

运行属性字号以百分之一磅解析（CSS px × 75），主题／继承字体解析不确定、表格字体及不支持对象明确留待检查。旧计划没有 visible_texts 保持原接口兼容，并提示未核对全部正文／实际字号。status 为 passed／review_required／failed；只有 passed 退出 0。来源和图片采样检查继续各自执行，全文契约不能读取图片内文字或代替原文核对。输出只新建，不覆盖输入、状态或现有报告。
