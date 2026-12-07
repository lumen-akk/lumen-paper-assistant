# PPT 图片来源登记与核验

制作或修改 PPT 时使用本指南。工具位于 `scripts/image_sources.py`，只需 Python 标准库及同目录的 `pptx_inventory.py`；使用当前宿主实际可用的 Python，不复制某次任务的运行时路径。工具读取 PPTX，生成登记草稿、核验报告和来源索引，**不会制作或修改 PPT 页面**。

来源必须先经实际阅读核实。文件名、备注中的引用、图片外观和哈希都不能证明图片属于哪篇论文；工具检查的是登记与成品是否一致，以及声明的用途是否符合规则。原生重排对象是否漏记、裁图是否完整、科学解释是否正确，仍需人工检查。

## 一份登记，按成品生成索引

将 `image-sources.json` 保存到本篇项目的 `report/`，与素材和版本文件一起管理。不要手工维护另一套逐页分类表，也不要在脚本里固定论文名、页数、图号或“本稿无 AI”等结论。

登记格式为 `schema_version: 1`，主要有两组记录：

- `assets`：一份实际嵌入的图片只登记一次。`id` 为资产身份，`sha256` 对应包内图片字节，`kind` 为已核实的来源类别，`processing` 说明裁剪、排版、生成或其他加工。可记录 `path`；相对路径按登记文件所在目录解析。若本地文件与嵌入字节不同，应分别保存经确认的 `file_sha256` 和 `sha256`，不能用路径相似替代核查。
- `slides`：以工具获取的 `slide_id` 关联成品，不以旧页码关联。每页声明 `role`、可选 `title`，并在 `images` 中逐实例保存 `instance_id`、`asset_id`、`usage`、清楚的 `label`、`representations` 和已有的 `placement_signature`。同图重复使用要保留每个实例；同页多种来源分别登记。最终页码由 PPT 实际页序生成。

`role` 可为 `cover`、`background`、`outline`、`research`、`summary`、`sources`、`other`；`usage` 可为 `evidence`、`teaching`、`research_workflow`、`decoration`。初始化的 `unknown` 是待核实状态，不能直接作为完成结果。

| `kind` | 来源记录 |
|---|---|
| `main_article`、`supplementary_information`、`extended_data`、`other_article` | `citation` 保存完整出处；`locator` 写图号、面板、表格或其他可定位位置。不要因备注引用附件就把正文图片改成补图。 |
| `ai_generated` | `generator` 写实际工具，`evidence_basis` 写已核查的教学或思路依据；另保留提示词记录和素材路径。依据来自正文，图片类别仍是 AI。 |
| `redrawn` | `citation`、`locator` 指向重排依据，不能登记成原图截图。 |
| `original_diagram` | `evidence_basis` 说明自行绘制的依据。 |
| `decorative` | `citation` 说明装饰素材出处；不能借此省略科研图片的登记。 |
| `mixed` | 用至少两个 `components` 逐区域登记，每项包含 `region` 和该类来源字段，不嵌套 `mixed`。用于已经合成在一张图片内的不同来源；分开的图片对象仍逐图登记。 |

`short_citation` 可提供精简的可见出处，完整 `citation` 继续保留。图号可出现在图片来源说明中，不改变标准阅读模式正文不添加图片编号的规则。

可编辑重排表格、原生图表和自行绘制流程使用每页的 `native_items`，逐项保存唯一 `id`、`label`、`kind`（`redrawn` 或 `original_diagram`）、相应来源字段及明确的 `shape_ids`。一个对象不能重复归入不同记录。普通文本框、连接线和组合是否属于需登记的科学示意，仍由制作人判断；标题和装饰不必全部登记。流程图必须选全步骤文字、形状、箭头和连接关系，或选择包含它们的完整组合，不能只选其中一个文本框。

原生对象须保存以下逐对象签名；`inventory` 同时提供对象 ID、所在页部件和形状身份，用于确认对象归属：

| 对象 | 登记字段 | 核验内容 |
|---|---|---|
| 原生表格 | `table_signatures[shape_id]` | `content_signature` 覆盖单元格文字和合并结构；`placement_signature` 覆盖位置及行列尺寸。 |
| 支持的经典原生图表 | `chart_signatures[shape_id]` | `content_signature` 覆盖图表 XML、关联和内嵌工作簿；`data_signature` 覆盖缓存、字面数据和数据引用公式；`workbook_signature` 覆盖内嵌 XLSX 的路径及完整字节；`placement_signature` 覆盖对象归属、图表部件和位置。 |
| 普通原生形状、连接线、组合 | `shape_signatures[shape_id]` | `content_signature` 覆盖文字、形状、箭头、连接端点、组合子对象及相关属性；`placement_signature` 覆盖本身及祖先组合的位置。 |

先核对出处、数据、图意和渲染效果，再从本次 `inventory` 对应记录抄入签名。签名改变不一定代表科学内容改变，例如重新保存工作簿也会改变字节；但不能自动批准。`init` 会自动发现表格及支持的图表，生成 `kind: unknown` 的待核查条目；普通流程图由制作人选定对象并登记。新增表格或图表漏登会报错。

普通原生形状的内容签名排除已知 Office `creationId` 节点上的合法创建 GUID；同内容重新导出时，这个随机标识不应被视作科学内容变化。其余扩展、文字、连接、对象身份与位置仍参与核验，图片、图表和工作簿签名不受影响。此前登记使用旧签名时会要求一次复核；查看现稿与来源后更新签名，保留旧登记，不自动批准变化。

继续使用 `schema_version: 1`：原来的图片和表格登记兼容；旧流程图若只有 `shape_ids`，会提示缺少 `shape_signatures`，必须检查后补齐。`refresh` 保留旧签名或原先缺失状态，既不批准变化，也不替旧记录自动签字。对象被替换成另一类型，即使 ID 不变，也不能沿用旧签名。

### 原生图表的明确支持边界

支持 Transitional OOXML 中的经典 `c:chartSpace`（常见柱状、折线、饼图、散点、面积等类型及其经典组合），每个序列须具有数值缓存或字面数值。可使用包内唯一关联的 `.xlsx`；也可只有缓存而没有工作簿。盘点保留 `chart_part`、`chart_sha256`、`workbooks` 和所属对象，图表数据变化、工作簿变化和页面位置变化分别提示复核。

以下情况明确报错：外部图表数据或关系、损坏/缺失部件、图表内图片填充、扩展内容、额外样式/绘图等未支持关联、SmartArt、新式扩展图表、继承自母版/版式的图表，以及没有可核对数值缓存的图表。不要通过删除登记、伪装对象类型或转成截图来规避来源问题；应保留问题并选择能够完整核验的表达方式。

内嵌 XLSX 只做有界包检查：拒绝外部关系、常见外部引用公式和非 XML 的不透明资源，检查工作簿及工作表能否关联，并记录整体字节签名。**不执行公式，不计算数据，不证明图表缓存与工作表值一致，也不承诺识别 Excel 所有动态数据来源。**工作簿限 5,000 个部件、64 MiB 解压总量；不支持宏/媒体/OLE 等资源。实际数值、单位、筛选范围和来源仍须阅读核对，最终仍需逐页渲染。

## 实际工作流

1. **临时导出。** 完成页面内容后导出待核验 PPTX；完整汇报可先留出封面后的来源页，减少后续页码变化。样张不因此增加页面。
2. **盘点并登记。** 首次运行 `init`，填写真实来源、页面角色、图片用途与位置标签；需要查看对象身份时运行 `inventory`。已有登记则用 `refresh` 另存更新草稿，再实际检查变更，不重复初始化而丢失来源。
3. **生成索引。** 运行 `check`，修正来源、对象或用途错误；读取报告中的 `ok`、`errors`、`warnings`。即使核验失败，工具也可能写出索引，不能把“生成了文件”当作通过。
4. **制作可见来源说明。** 从本次索引 JSON 的 `lines` 直接生成来源页文字。完整汇报默认单页；若无法保持可读性，可分块或续页，不靠缩成小字强塞。每个索引文本框命名为 `image-sources-` 开头；页面标题、完整引用及其他说明放在不带此前缀的框中。来源页登记 `role: sources`。
5. **最终核验。** 导出后运行 `check --check-disclosure`，并渲染查看来源页。新增来源页或调整页序后，重新生成索引并更新可见页码，再核验最终文件。

以下命令中的 `<skill>` 替换为当前 skill 实际目录，项目路径按本次任务替换：

```text
python "<skill>/scripts/image_sources.py" inventory --pptx report/draft.pptx --out report/inventory.json
python "<skill>/scripts/image_sources.py" init --pptx report/draft.pptx --out report/image-sources.json
python "<skill>/scripts/image_sources.py" check --pptx report/draft.pptx --manifest report/image-sources.json --out report/source-check.json --index-json report/source-index.json --index-md report/source-index.md
python "<skill>/scripts/image_sources.py" check --pptx report/final.pptx --manifest report/image-sources.json --out report/final-source-check.json --index-json report/final-source-index.json --check-disclosure
```

输出默认不覆盖；重新生成已有输出需显式加 `--overwrite`，且输出不能与输入 PPTX、登记文件重名。续作时使用 `refresh --pptx report/revised.pptx --manifest report/image-sources.json --out report/image-sources-refreshed.json`，检查后将新稿作为下一次输入登记。

`--check-disclosure` 将最终页序中 `role: sources` 页面上、名称以 `image-sources-` 开头的文本框内容拼接，去掉空白后与 `index.lines` 严格比较整串。分块时保持对象读取顺序与 `lines` 顺序一致；数字后缀不会替代实际对象顺序。不能自行省略、改写或合并索引行后仍宣称这项检查通过。

## 变更与核验边界

- `refresh` 保留仍能关联的旧来源与旧检查签名，新图片、表格和图表回到待核实；它不是批准变更。图片裁剪/位置/备用表示，表格内容，图表缓存/工作簿，以及流程文字/箭头/连接关系改变后，需查看成品与来源再更新相应签名。
- `slide_id` 和对象 ID 适合同一稿件续作，不是跨导出器的永久身份。换工具或从头重建 PPT 后，重新确认页面角色与对象对应，不能因数字相同就沿用旧登记。`refresh` 另存到不同目录时会重定位 `asset.path`；提示词等辅助记录的相对路径仍需随项目检查。
- 工具默认精确核对嵌入字节，不做模糊图片匹配。即使认为只是无损重编码，也要确认实际内容与出处后再更新 SHA 登记，不能遇到哈希不同就自动接受。
- AI 背景图只可用于教学或研究思路；在研究、总览和总结部分，AI 图只允许登记为 `research_workflow`。实验结果、显微图、数据图不能以 AI 生成或替代；混合图中的 AI 成分同样受约束。用途字段是声明，不能替代对图意的检查。
- 外部链接、损坏关系或不支持的对象以工具报告为准；遇到错误先解决，不能从索引中删掉对应记录来绕过。隐藏页仍有实际页码，索引会标明隐藏状态。
- 未加 `--check-disclosure` 时，可见来源页状态是 `not_checked`。样张没有单独来源页时可以只核对素材与登记，并在样张或交付说明中明确素材来源及核验范围；不能声称可见来源页已经验证。
- 哈希通过不证明出处声明真实或图片清晰，文本检查通过不证明来源页可读。另按 [图片清晰度检查](image-quality.md) 保存原生像素、实际放大幅度及待处理项；可在现有素材记录加 `quality_path` 指向绑定图片哈希的检测侧车，无需另建一套来源索引。保留阅读核查与最终渲染检查，不用自动报告替代它们。
