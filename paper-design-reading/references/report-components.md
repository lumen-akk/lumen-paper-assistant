# 可复用 PPT 排版组件

`scripts/report_layout.mjs` 是给当前宿主 artifact-tool 使用的轻量模块，不是导出器。它不读取环境、文件或论文，不裁图、不生成图片、不改数据；论文内容、已读取的图片字节和宿主 slide 由调用方传入。没有固定页数和固定双列模板，内容不适合公共组件时可直接使用宿主 API。`header` 是汇报的可选组件；自学课件按自身内容组织，不因引入模块就强套章节大标题／主题小副标题。

## 统一设计接口

所有坐标、字号与尺寸使用 **CSS px**，`leading` 是行高倍数。字体先由宿主检查可用性，再把实际字体填入配置；模块不能证明字体已安装。

具体视觉版式由 [独立模块](ppt-styles.md) 初始化并在项目冻结；此组件始终只接收实际 `plan.design`，不根据版式 ID 写条件分支。额外配色可由调用方从 `plan.design.colors` 取用并显式绘制，模块不会自动创建背景、分隔线或整页构图；这些决定保存在项目的页面安排中。

```js
import path from 'node:path';
import {pathToFileURL} from 'node:url';
// skillDirectory、plan、page、section、slide 和已读取素材由调用方提供。
const modulePath = path.join(skillDirectory, 'scripts', 'report_layout.mjs');
const {createReportLayout} = await import(pathToFileURL(modulePath).href);
const design = plan.design; // 同一份已经过宿主字体核验及计划校验的设计配置。
const warnings = [];
const layout = createReportLayout(design, {
  onWarning: item => warnings.push(item),
  displayPixels: {width: 1920, height: 1080}, // 全页放映目标；4K 改为 3840×2160。
});
// 裁图脚本的 JSON sidecar 已由调用方读取；不从输出 PNG 的像素数推断原生清晰度。
const sourceQuality = cropSidecar.source_quality;
const heading = layout.header(slide, {chapter: section.title, topic: page.title});
layout.evidence(slide, {
  box: [design.margin, heading.contentTop,
        design.canvas.width - 2 * design.margin,
        design.canvas.height - design.margin - heading.contentTop],
  image: {blob: imageBytes, contentType: 'image/png', alt: asset.description,
          source: {width: asset.pixelWidth, height: asset.pixelHeight}, quality: sourceQuality},
  caption: page.conclusion,
});
```

`plan.design` 使用 `canvas:{width,height}`、`margin`、`gap`、`font_family`、`colors:{ink,accent,muted}` 及 `text_roles:{chapter,topic,body,caption}`；每个文字角色保存 `{size,leading}`。颜色接受 `#RRGGBB` 或 `#RRGGBBAA`；margin/gap 非负且应保留有效画布，gap 小于扣去两侧 margin 后的最短边；主角色字号严格大于次角色；新正式展示显式采用 topic 为主，未声明的旧计划继续章节为主。不要为组件再手填第二份配置。`source.width/height` 是实际传入素材的尺寸：PNG 使用输出位图的像素尺寸，SVG 使用其视口尺寸；不能拿目标框或原始 PDF 内图片尺寸冒充。真实源图信息另放 `quality`，不得把插值后的大 PNG 当成高分辨率原图。图片按完整原图比例居中 `contain` 放置；不裁剪、不拉伸、不调整分组色，比较尺度和图内标签仍需人工确认。

新稿另外在 `design.cover_text_roles` 保存 `english/chinese/publication` 三组 `{size,leading,font_family?}`，封面英文原题字号严格大于中文译名；英文未指定字体时使用 Times New Roman，其余使用 `design.font_family`。封面参数独立于正文的 chapter/topic 层级，因此修改章节导航字号不会反转封面。旧设计没有此字段时，`cover()` 继续采用原来的 chapter/topic/body 默认值，已有覆盖参数也保留；不能因升级模块自动改旧稿。

## 提供的接口

- `validateDesign(design)`：检查画幅、边距、颜色及字体角色，按 `design.title_hierarchy`（见逐页计划接口）要求声明的主标题角色字号严格大于另一角色；未声明时保持章节大于页主题的旧默认，返回独立副本。
- `checkedBox([x,y,width,height], canvas, label)`：检查正尺寸和画布边界，返回宿主 `position`。
- `estimateText(text, {width,size,leading,safety})`：估算中英混排和显式换行的行宽、行数、行高；默认安全余量为 1.12。长英文连续词保留完整并报告宽度风险。
- `containImageBox({width,height}, box, canvas)`：计算保留整图比例的实际放置框。
- `validateImageQuality(quality)`：校验可选的版本 1 清晰度元数据。未提供时保持旧接口兼容，提供了错误结构则明确报错，不把损坏数据当成通过。
- `estimateImageQuality({source,position,canvas,contentType,quality?,displayPixels?,name?})`：纯函数，按实际放置框和放映目标估算输出位图、源位图各区域的采样放大倍率，返回目标假设、测量值与警告；不读图、不改图，也不判定科学内容正确或清晰度合格。
- `layout.text(slide, {text,box,role,name,size?,leading?,fontFamily?,fill?,bold?,align?})`：原生文字框；`role` 为 `chapter/topic/body/caption`。返回对象、估算和警告；始终 `autoFit: 'none'`，不缩字、不删字。
- `layout.header(slide, {chapter,topic,box?})`：章节与页主题两级标题，角色不互换，字号读取共享设计；显式主题为主时章节成为较小导航。不附进度条。按估算留出高度，返回 `contentTop`；指定框不足时明确报错。
- `layout.image(slide, {blob,contentType,alt,source,box,quality?})`：放置完整原图，返回宿主图片对象、实际框与 `quality` 估算；警告同时汇入 `layout.warnings` / `onWarning`。`evidence` 和 `comparison` 中的图片参数同样支持 `quality`。缺少元数据只预警，不阻断旧稿构建；错误结构会报错。
- `layout.evidence(slide, {image,caption?,box,captionHeight?,name?})`：完整图片加对应图下解释。默认按文字估算预留解释高度，若图片没有空间则报错；可显式提供解释高度并检查警告。
- `layout.comparison(slide, {items,box,direction?,weights?,captionHeight?,name?})`：把区域分给两项或多项证据，横向或纵向均可，权重可不同；各 item 采用 evidence 参数。横向比较默认按最长解释的估算高度统一小结基线；可给共同 `captionHeight`，或给单项覆盖。不同图片内部绘图区和坐标轴的对齐仍需实际查看。这只是比较布局助手，不代表所有页都应并列。
- `layout.cover(slide, {englishTitle,chineseTitle,publication,overrides?})`：白底、英文衬线加粗居中、中文无衬线居中、期刊年份右下。存在 `design.cover_text_roles` 时读取独立封面参数，并检查覆盖后的英文仍大于中文；未声明此字段的旧稿保持原默认行为。`overrides` 可提供 `background` 以及 `english/chinese/publication` 三组 text 参数；实际论文文字不会被 override 替换。封面覆盖字体同样需宿主验证。新稿全文契约分别添加 `cover_role: english/chinese/publication`，其原文字 `role` 保持 chapter/topic/body；按 [封面契约](report-plan.md#最终可见文字契约与数据保全) 核对原题、字量、字号与字体，不能把两种标题角色互换来避开检查。

## 估算与实际验收

图片检查默认把完整幻灯片按比例放入 **1920×1080 像素视口**，非 16:9 画布保留黑边；不是把每张图片都强行算成全屏。`createReportLayout(design, {displayPixels:{width,height}})` 可指定 4K 等实际目标，`layout.displayPixels` 保存配置，每次图片估算和警告的 `display_assumption` 记录视口、幻灯片实际像素、留边与缩放。配置表示检查假设，组件不会自动检测投影设备。

`quality` 接受裁图 sidecar 的 `source_quality`，结构如下。`box_fraction` 是源位图区域在**最终裁片**中的 `[左,上,宽,高]` 占比，不能沿用裁切前坐标；`native_pixels` 是该区域与裁框交集保留下来的真实原生像素，`effective_crop_pixels` 是按该区域采样密度换算的**整张裁片等效像素**，均可为小数。两者满足 `native_pixels[0] = effective_crop_pixels[0] × box_fraction[2]`、`native_pixels[1] = effective_crop_pixels[1] × box_fraction[3]`。校验整裁片等效像素时，与 Python 工具一致允许 1.5% 相对误差或 1 像素绝对误差，以容纳坐标取整；这些仍是几何采样估计，不是视觉清晰度验证。多张位图分别记录，混合图不要用平均分辨率掩盖最糊的区域。

```js
const quality = {
  schema_version: 1,
  source_kind: 'raster', // raster / vector / mixed / unknown
  regions: [{
    box_fraction: [0, 0, 0.5, 1],
    native_pixels: [180, 351],
    effective_crop_pixels: [360, 351],
  }],
  issues: [], // 非空字符串，或具有 code 与 message 的对象。
};
// 位图只占裁片左半边，保留 180×351 个原生像素，整裁片等效为 360×351。
// 实际导出为 743×717 的 PNG，也不能把 effective_crop_pixels 改成 743×717。
```

组件分别检查最终 PNG 的采样量与每个源位图区域的原生采样量。区域放大比按 `整裁片显示像素 × 区域宽高占比 ÷ native_pixels` 计算，等价于 `整裁片显示像素 ÷ effective_crop_pixels`；不能拿局部区域的显示像素除以整裁片等效像素。任一轴放大超过 **1.25 倍**产生预警，达到 **1.5 倍**为强预警；这是定位风险的工程阈值，不是清晰度或实验图真实性的科学判据。已知矢量源导出为低像素 PNG 时仍会检查 PNG；SVG 等格式另外提示检查嵌入位图和最终 PPTX 的回退图，不能凭扩展名宣称全程纯矢量。未知来源、缺少位图区域或源检查留下的问题均单独预警；没有放大预警不等于文字可读，JPEG 压缩、原图失焦、小字号、失真的缩放和观众观看距离仍需人工核验。完整流程见 [图片清晰度检查](image-quality.md)。

文字估算使用字符类别和安全余量，**不是真实字体度量，也不是自动排版通过证明**。中文标点、连字、特殊符号、字体替换及实际渲染都可能与估算不同。估算会保留输入文本，`layout.warnings` / `onWarning` 提示可能超框；先调整空间、拆页或构图，不自动压字。组件也不会发现文字语义错误、原图标签过小、科学比较尺度不当或所有对象间的遮挡。

先用最长文本和最密集证据等代表页校准，再展开整稿；按宿主 presentations 的导出、包结构、字体、几何与最终文件核验流程执行，渲染实际最终 PPTX 的每页。另做图片来源与科学内容核验。API mock 测试只验证组件参数和规则，不代表 PowerPoint 成品已通过验收。

标题组件在 topic 为主时采用正文墨色与突出字重，章节导航减重；未声明的新旧接口仍保持章节为主的原样式。全文／实际运行字号检查另见 report_delivery.py，不从文字估算推定实际字体或换行。
