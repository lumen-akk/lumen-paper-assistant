#!/usr/bin/env python3
"""按 PDF 点坐标裁图：python crop_pdf.py paper.pdf --page 3 --out panel.png --clip 40 80 320 260。

页码从 1 开始；不传 --clip 时渲染整页供人工定位。裁图需要 Python 3 和 PyMuPDF；
可选 pypdf 用于记录源图真实像素，分析缺失不会自动安装依赖或阻止裁图。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, help="源 PDF，相对路径以当前工作目录为准")
    parser.add_argument("--page", required=True, type=int, help="PDF 文件页码，从 1 开始")
    parser.add_argument("--out", required=True, type=Path, help="输出 PNG 文件路径")
    parser.add_argument("--label", help="人工指定的面板名，仅记录，不自动识别或核验")
    parser.add_argument(
        "--clip", nargs=4, type=float, metavar=("X0", "Y0", "X1", "Y1"),
        help="裁框，单位为 PDF 点（1/72 英寸）；原点为显示页面左上角，x 向右、y 向下",
    )
    parser.add_argument("--dpi", type=float, default=200, help="输出分辨率，默认 200")
    parser.add_argument("--overwrite", action="store_true", help="显式允许覆盖已有 PNG 和同名 JSON")
    return parser.parse_args(argv)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def present(path):
    return path.exists() or path.is_symlink()


def save_pair(image_path, png_bytes, metadata_path, metadata, overwrite):
    """默认排他创建；任一新文件写入失败时清理本次新建的文件。"""
    created = []
    mode = "wb" if overwrite else "xb"
    payloads = (
        (image_path, png_bytes),
        (metadata_path, (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode("utf-8")),
    )
    try:
        for path, data in payloads:
            existed = present(path)
            with path.open(mode) as handle:
                if not existed:
                    created.append(path)
                handle.write(data)
    except Exception:
        for path in reversed(created):
            try:
                path.unlink()
            except OSError:
                pass
        raise


def run(args):
    source = args.pdf.expanduser().resolve()
    image_path = args.out.expanduser().resolve()
    metadata_path = image_path.with_suffix(".json")
    if not source.is_file():
        raise ValueError("源 PDF 不存在或不是文件：{}".format(source))
    if image_path.suffix.lower() != ".png":
        raise ValueError("--out 必须使用 .png 扩展名")
    if source in (image_path, metadata_path):
        raise ValueError("输出路径不能与源 PDF 相同")
    if args.page < 1:
        raise ValueError("--page 必须为从 1 开始的 PDF 页码")
    if not math.isfinite(args.dpi) or args.dpi <= 0:
        raise ValueError("--dpi 必须为大于 0 的有限数值")
    if args.clip is not None:
        x0, y0, x1, y1 = args.clip
        if not all(math.isfinite(value) for value in args.clip):
            raise ValueError("--clip 的四个坐标必须都是有限数值")
        if x0 >= x1 or y0 >= y1:
            raise ValueError("裁框退化或方向错误：必须满足 X0 < X1 且 Y0 < Y1")
    for output in (image_path, metadata_path):
        if present(output):
            if not output.is_file():
                raise ValueError("输出路径已存在且不是普通文件：{}".format(output))
            if not args.overwrite:
                raise ValueError("输出文件已存在，未覆盖；如需覆盖请加 --overwrite：{}".format(output))

    try:
        import fitz
    except ImportError:
        raise RuntimeError("当前 Python 环境缺少 PyMuPDF（fitz）；请使用已有 PyMuPDF 的 Python 环境") from None
    if not hasattr(fitz, "open") or not hasattr(fitz, "Matrix"):
        raise RuntimeError("当前 fitz 模块不是可用的 PyMuPDF")

    source_sha256 = sha256_file(source)
    with fitz.open(str(source)) as document:
        if not document.is_pdf:
            raise ValueError("源文件不是 PDF：{}".format(source))
        if document.needs_pass:
            raise ValueError("源 PDF 需要密码，请先提供可读取的 PDF")
        if args.page > document.page_count:
            raise ValueError("页码 {} 超出范围；PDF 共 {} 页".format(args.page, document.page_count))
        page = document.load_page(args.page - 1)
        bounds = page.rect
        if bounds.is_empty or bounds.is_infinite:
            raise ValueError("PDF 页面边界无效")
        crop = fitz.Rect(args.clip) if args.clip is not None else fitz.Rect(bounds)
        # Explicitly reject out-of-page coordinates: get_pixmap itself silently intersects.
        if (crop.x0 < bounds.x0 or crop.y0 < bounds.y0
                or crop.x1 > bounds.x1 or crop.y1 > bounds.y1):
            raise ValueError(
                "裁框超出页面边界 {}；不会自动裁边，请修正 --clip".format(list(bounds))
            )
        scale = args.dpi / 72.0
        pixmap = page.get_pixmap(
            matrix=fitz.Matrix(scale, scale), clip=crop, colorspace=fitz.csRGB, alpha=False,
        )
        if pixmap.width <= 0 or pixmap.height <= 0:
            raise ValueError("裁框在当前 DPI 下没有可输出的像素")
        # PNG stores integer resolution; metadata below preserves the requested DPI.
        pixmap.set_dpi(max(1, round(args.dpi)), max(1, round(args.dpi)))
        metadata = {
            "source_pdf": str(source),
            "source_sha256": source_sha256,
            "page": args.page,
            "page_numbering": "1-based PDF file page",
            "label": args.label,
            "crop": {"x0": crop.x0, "y0": crop.y0, "x1": crop.x1, "y1": crop.y1},
            "crop_mode": "manual_clip" if args.clip is not None else "full_page",
            "coordinate_system": "PDF points (1/72 inch); displayed page top-left; x right, y down",
            "page_bounds": {"x0": bounds.x0, "y0": bounds.y0, "x1": bounds.x1, "y1": bounds.y1},
            "page_rotation_degrees": page.rotation,
            "dpi": args.dpi,
            "image_size": {"width": pixmap.width, "height": pixmap.height},
            "image_path": str(image_path),
            "review_required": True,
            "review_note": "需人工核对指定面板、面板标签和图像内容是否完整；本工具不自动识别面板或检查标签。",
        }
        png_bytes = pixmap.tobytes("png")

    metadata["image_sha256"] = hashlib.sha256(png_bytes).hexdigest()
    quality_clip = [crop.x0, crop.y0, crop.x1, crop.y1]
    try:
        from pdf_image_quality import inspect_pdf_crop
        metadata["source_quality"] = inspect_pdf_crop(source, args.page, quality_clip)
    except Exception as error:
        metadata["source_quality"] = {
            "schema_version": 1, "source_kind": "unknown", "source_pdf": str(source),
            "source_sha256": source_sha256, "page": args.page, "clip": quality_clip,
            "regions": [], "analysis_complete": False,
            "issues": [{"code": "ANALYSIS_UNAVAILABLE", "message": str(error)}],
        }

    image_path.parent.mkdir(parents=True, exist_ok=True)
    save_pair(image_path, png_bytes, metadata_path, metadata, args.overwrite)
    print("已保存 PNG：{}".format(image_path))
    print("已保存元数据：{}".format(metadata_path))
    print("需要人工复核裁图和面板标签（review_required=true）。")
    if metadata["source_quality"].get("source_kind") == "unknown":
        print("源图有效分辨率尚未确定（source_quality=unknown）；渲染 DPI 不代表原始清晰度，请复核来源。")
    return 0


def main(argv=None):
    args = parse_args(argv)
    try:
        return run(args)
    except Exception as error:
        print("错误：{}".format(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
