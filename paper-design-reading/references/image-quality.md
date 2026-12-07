# 图片清晰度：源图、裁片与放映尺寸

制作或修改含图片的 PPT 时读取；阅读讲图出现模糊时也适用。复用 [图片来源登记](image-sources.md) 的素材身份，检测记录放在本篇 `report/`，不把论文专属路径、页数或例外写进工具。

## 四层检查

1. **源图**：识别 PDF 内的矢量、位图和混合内容。位图记录真实像素及裁框内保留区域；混合图逐个位图区域检查，不能用旁边的矢量文字或最大图片替整个区域背书。DPI、PNG 尺寸不等于原始细节；原始 JPEG 压缩和光学模糊仍需目视判断。
2. **裁片**：从已查看的源文件裁取完整比较单元，保留比例、坐标、单位、对照和图例。记录源文件哈希、实际页码、显示页左上 PDF 点裁框、输出图片哈希与尺寸、源图采样信息。定位预览不能直接充当最终素材，避免截图再截图、反复缩放和 JPEG 重编码。
3. **页面**：按实际放置尺寸分别检查源位图和输出 PNG 采样。未指定设备时默认全页按比例适配 1920×1080，非 16:9 留边，记录该假设；实际用于 4K 时改为 3840×2160。以目标屏幕像素比较，不把打印 PPI 当作唯一标准。
4. **成品**：核对最终 PPT 内实际图片、裁切和组合缩放，按目标显示大小查看最小必要标签。小缩略图、低于目标尺寸的预览、来源哈希或采样检测通过，都不能代替视觉验收。

## 工具与记录

`crop_pdf.py` 自动在同名 JSON 中保存 `image_sha256` 和 `source_quality`。保留原有裁图接口；分析失败时仍可出图，但记为 `unknown`。PDF 分析使用已有 `pypdf`，裁图使用已有 PyMuPDF，图片尺寸检测使用 Pillow；不默认安装依赖，依赖缺失不能当作质量通过。

已有裁片或其他工具产物，在核对源页与裁框后可补元数据，无需重渲染：

```text
python "<skill>/scripts/image_quality.py" inspect --image report/assets/panel.png --pdf paper.pdf --page 4 --clip 40 120 550 420 --out report/assets/panel.json
```

坐标仅示范语法。非 PDF 原始位图，只有核实原始来源且未经上采样，才能使用 `inspect --image original.png --original-raster --basis "已核对原始来源及未放大处理的依据" --out original.json`。不能把 PDF 渲染图、截图或插值裁片登记成原始位图以消除警告。

来源登记 `assets[].path` 指向实际图片，默认读取同名 `.json`；若另存可加 `assets[].quality_path`，相对路径以登记文件所在目录为准。侧车须绑定当前图片哈希，源 PDF 哈希改变后重新分析。已有素材明确登记 `source_pdf`、`source_pdf_sha256`、`source_pdf_page`、`crop_box` 及 `crop_box_units: "displayed_pdf_points_top_left"` 时，最终检查可现场分析源图；兼容 `PDF points from top-left (x0,y0,x1,y1)`，不能猜测其他坐标系。

通用 `source_quality` 示例：

```json
{
  "schema_version": 1,
  "source_kind": "raster",
  "regions": [{
    "box_fraction": [0.25, 0, 0.5, 1],
    "native_pixels": [300, 400],
    "effective_crop_pixels": [600, 400]
  }],
  "issues": []
}
```

`box_fraction` 为位图交集在完整裁片中的相对左、上、宽、高；`native_pixels` 为交集内真实像素；`effective_crop_pixels` 是按该区域密度换算的**整裁片等效像素**，不是输出 PNG 像素。各轴满足 `native_pixels = effective_crop_pixels × box_fraction 的宽/高`。`source_kind` 可为 `raster/vector/mixed/unknown`；矢量源导出成 PNG 后仍受输出像素限制。几何估计不证明光学清晰。

使用 [排版组件](report-components.md) 时，将侧车的 `source_quality` 传入图片参数 `quality`，得到放置时预警。其他导出器也须对最终文件运行：

```text
python "<skill>/scripts/image_quality.py" check --pptx report/final.pptx --manifest report/image-sources.json --display 1920 1080 --out report/image-quality-check.json
```

默认不覆盖，重跑同名报告显式加 `--overwrite`，输出不能替换输入。返回码 `0` 只代表采样检查没有待处理项，**不代表视觉验收通过**；`1` 表示有放大风险、未知来源/几何或其他待复核项；`2` 表示输入/执行错误。读取 `status`、逐图 `issues` 和 `native_regions`，不能把生成报告当作通过。

放大超过 `1.25×` 默认提示复核，达到 `1.5×` 为高风险；`--warn-scale/--high-scale` 可按真实场景调整。这是排查阈值，不是清晰度标准；低于阈值也可能有 JPEG 损失、小字或光学模糊。不能为使报告通过而提高阈值。复杂 PDF 变换/剪切/透明效果，PPT 图像填充、旋转或备用表示等无法可靠估算时保留待复核；矢量文件中可能嵌有低清位图，不能凭扩展名免检。

## 低清图片的处理

- **输出采样不足、源图足够**：从源文件重新渲染到所需尺寸，或在宿主支持且渲染一致时保留矢量；不要放大旧裁片充当重取原图。
- **源位图细节不足**：定向查出版社单图下载、正式正文 PDF、官方补充材料、作者原始文件或仓库。核对面板、版本和数据一致后替换，同步来源登记。仅提高 DPI 不会恢复缺失细节，其他相似结果图也不能替代。
- **未取得更清晰来源**：在制作记录写清尝试来源、受限页面/图片和处理结果。可调整布局或拆页，但单纯缩小会使标签更难读，须按目标尺寸查看。辅助文字只能解释已核实标签，不能覆盖或改写原始证据。
- **关键证据仍不可辨**：保留机器报告中的风险，不得把“已知源图低清”或“来源正确”写成质量合格。交付说明简要指出受限页及影响，其余内容继续完成，不静默删去关键实验。目视处置记录须对应当前 PPT 哈希、图片位置和显示目标，不能沿用旧稿的通过结论。

实验图不得通过 AI 超分辨率、生成式锐化、补纹理或重绘伪造缺失细节。背景教学示意的生成许可按原有用途边界执行，并登记来源。

工具不能证明裁框对应所声明的面板，仍须核对科学内容。来源、裁片、放置尺寸或显示目标变化后只更新受影响的分析；素材和目标未变时复用缓存，不反复下载、裁图或扫描全文。
