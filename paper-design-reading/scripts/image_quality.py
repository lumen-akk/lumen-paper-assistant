#!/usr/bin/env python3
"""Read-only native-image sampling audit. Pixel adequacy is NOT visual approval.

inspect: bind a PDF crop analysis (or explicitly verified original raster) to an
image SHA. check: compare actual PPTX placements with embedded and native pixels.
Uses existing image-sources assets; never changes a PPTX or scientific image.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import zipfile
from xml.etree import ElementTree as ET

from image_sources import load_json
from pptx_inventory import inventory, MAX_MEDIA_BYTES

KINDS = {"raster", "vector", "mixed", "unknown"}
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def pair(value, name):
    if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(positive(x) for x in value):
        raise ValueError(f"{name} must contain two finite positive numbers")
    return list(value)


def validate_quality(q):
    if not isinstance(q, dict) or q.get("schema_version") != 1 or q.get("source_kind") not in KINDS:
        raise ValueError("Invalid source_quality schema/version/kind")
    regions = q.get("regions")
    if not isinstance(regions, list) or not isinstance(q.get("issues", []), list):
        raise ValueError("source_quality regions/issues must be arrays")
    if q["source_kind"] in {"raster", "mixed"} and not regions:
        raise ValueError("Raster/mixed source needs native raster regions")
    if q["source_kind"] == "vector" and regions:
        raise ValueError("Vector source cannot contain raster regions")
    for r in regions:
        box = r.get("box_fraction")
        if (not isinstance(box, list) or len(box) != 4
                or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) for v in box)
                or min(box[:2]) < -1e-6 or min(box[2:]) <= 0
                or box[0] + box[2] > 1.000001 or box[1] + box[3] > 1.000001):
            raise ValueError("Invalid native region box_fraction")
        n = pair(r.get("native_pixels"), "native_pixels")
        effective = pair(r.get("effective_crop_pixels"), "effective_crop_pixels")
        if any(not math.isclose(n[i] / box[i + 2], effective[i], rel_tol=0.015, abs_tol=1) for i in (0, 1)):
            raise ValueError("Native pixels disagree with region density")
    return q


def unknown(message):
    return dict(schema_version=1, source_kind="unknown", regions=[],
                issues=[dict(code="SOURCE_UNKNOWN", message=message)])


def pixels(raw):
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as im:
        return list(im.size)


def resolve(path, base):
    p = Path(path).expanduser()
    return (p if p.is_absolute() else base / p).resolve()


def quality_for_asset(asset, base, expected_sha, source_cache, protected=None):
    """Sidecar is bound to exact crop bytes; legacy source coordinates are explicit."""
    raw_path = asset.get("path")
    image_path = resolve(raw_path, base) if raw_path else None
    if image_path and (not image_path.is_file() or sha(image_path) != expected_sha):
        raise ValueError("Registered local image is missing or differs from PPT embedded bytes")
    declared = asset.get("quality_path")
    sidecar = resolve(declared, base) if declared else image_path.with_suffix(".json") if image_path else None
    if sidecar and sidecar.is_file():
        data = load_json(sidecar)
        if data.get("image_sha256") != expected_sha:
            raise ValueError("Quality sidecar image_sha256 is missing/stale; inspect the current image")
        q = validate_quality(data.get("source_quality"))
        source_path, source_hash = q.get("source_pdf"), q.get("source_sha256")
        if source_path:
            src = resolve(source_path, sidecar.parent)
            if protected is not None:
                protected.append(src)
            if src.is_file() and str(src) not in source_cache:
                source_cache[str(src)] = sha(src)
            if not src.is_file() or source_cache[str(src)] != source_hash:
                raise ValueError("Quality sidecar source PDF is missing/changed")
        return q
    if declared:
        raise ValueError("Declared quality_path does not exist")
    # Existing source registries can be audited without rewriting their schema.
    # Coordinates must be explicitly declared as displayed top-left PDF points.
    if asset.get("source_pdf") and asset.get("source_pdf_page") and asset.get("crop_box"):
        units = asset.get("crop_box_units")
        if units not in {"PDF points from top-left (x0,y0,x1,y1)", "displayed_pdf_points_top_left"}:
            return unknown("Crop coordinate system is not explicitly supported; create a quality sidecar")
        src = resolve(asset["source_pdf"], base)
        expected = asset.get("source_pdf_sha256")
        if src.is_file() and str(src) not in source_cache:
            source_cache[str(src)] = sha(src)
        if not expected or not src.is_file() or source_cache[str(src)] != expected:
            raise ValueError("Registered source PDF identity is missing/changed")
        from pdf_image_quality import inspect_pdf_crop
        return validate_quality(inspect_pdf_crop(src, asset["source_pdf_page"], asset["crop_box"]))
    return unknown("No verified source quality metadata; PNG dimensions are not native-detail proof")


def local_name(node):
    return node[0].rsplit("}", 1)[-1]


def child_attrs(node, name):
    for c in node[3]:
        if local_name(c) == name:
            return dict(c[1])
    return None


def placement(image, slide_size):
    """Support simple pictures, axis-aligned groups and ordinary srcRect crops.

    Other fills/effects/geometry remain explicitly unmeasured rather than passing.
    """
    p = image["placement"]
    if image["kind"] not in {"picture", "background"}:
        raise ValueError("Picture fills/bullets need manual geometry review")
    if p.get("blip_effects"):
        raise ValueError("Image effects need visual review")
    attrs = dict(p.get("fill_attributes", []))
    if attrs.get("dpi", "0") not in {"0", ""}:
        raise ValueError("Explicit blipFill DPI needs rendering review")
    src = [0., 0., 1., 1.]
    for geom in p.get("fill_geometry", []):
        kind = local_name(geom)
        if kind == "srcRect":
            a = dict(geom[1])
            l, t, r, b = [float(a.get(k, 0)) / 100000 for k in ("l", "t", "r", "b")]
            if min(l, t, r, b) < 0 or l + r >= 1 or t + b >= 1:
                raise ValueError("Negative/empty srcRect needs manual review")
            src = [l, t, 1 - l - r, 1 - t - b]
        elif kind == "stretch":
            for c in geom[3]:
                if local_name(c) != "fillRect" or any(float(v) != 0 for _, v in c[1]):
                    raise ValueError("Nontrivial stretch/fillRect needs manual review")
        else:
            raise ValueError(f"Unsupported picture geometry: {kind}")
    if image["kind"] == "background":
        return list(slide_size), src
    transforms = p.get("transforms", [])
    if not transforms or transforms[-1] is None:
        raise ValueError("Missing picture transform")
    factors = [1., 1.]
    size = None
    for i, node in enumerate(transforms):
        if node is None:
            if i != 0:
                raise ValueError("Missing ancestor transform")
            continue
        a = dict(node[1])
        if float(a.get("rot", 0)) != 0:
            raise ValueError("Rotated/group-rotated picture needs manual geometry review")
        ext = child_attrs(node, "ext")
        if ext is None and not node[3] and i == 0:
            continue  # empty root spTree transform is identity
        if ext is None:
            raise ValueError("Missing transform extent")
        size = pair([float(ext.get("cx", 0)), float(ext.get("cy", 0))], "transform extent")
        if i < len(transforms) - 1:
            ch = child_attrs(node, "chExt")
            if ch is None:
                raise ValueError("Missing group child extent")
            child = pair([float(ch.get("cx", 0)), float(ch.get("cy", 0))], "group child extent")
            factors = [factors[j] * size[j] / child[j] for j in (0, 1)]
    return [size[i] * factors[i] for i in (0, 1)], src


def sampling(q, embedded_pixels, display, src=(0, 0, 1, 1)):
    """Compare projected screen sampling, retaining separate mixed-image regions."""
    validate_quality(q)
    pair(embedded_pixels, "embedded_pixels"); pair(display, "display")
    output_ratio = max(display[i] / (embedded_pixels[i] * src[i + 2]) for i in (0, 1))
    rows = []
    for n, r in enumerate(q["regions"], 1):
        x, y, w, h = r["box_fraction"]
        l, t = max(x, src[0]), max(y, src[1])
        rr, bb = min(x + w, src[0] + src[2]), min(y + h, src[1] + src[3])
        if rr <= l or bb <= t:
            continue
        effective = r["effective_crop_pixels"]
        native = [(rr - l) * effective[0], (bb - t) * effective[1]]
        shown = [(rr - l) / src[2] * display[0], (bb - t) / src[3] * display[1]]
        rows.append(dict(region=n, native_pixels_visible=native, display_pixels_visible=shown,
                         enlargement=max(shown[i] / native[i] for i in (0, 1))))
    return dict(output_enlargement=output_ratio, native_regions=rows)


def write_report(path, value, overwrite, protected=()):
    path = Path(path).resolve()
    if path in {Path(p).resolve() for p in protected if p}:
        raise ValueError("Output cannot replace an input file")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w" if overwrite else "x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def inspect(args):
    raw = args.image.read_bytes()
    size = pixels(raw)
    if args.pdf:
        if not args.page:
            raise ValueError("--pdf requires --page")
        from pdf_image_quality import inspect_pdf_crop
        q = validate_quality(inspect_pdf_crop(args.pdf, args.page, args.clip))
        clip = q.get("clip")
        if clip and not math.isclose(size[0] / size[1], (clip[2] - clip[0]) / (clip[3] - clip[1]), rel_tol=.015):
            raise ValueError("Image aspect differs from declared PDF crop; verify crop coordinates")
    else:
        if args.page or args.clip:
            raise ValueError("--page/--clip require --pdf")
        if not args.basis or not args.basis.strip():
            raise ValueError("--original-raster requires --basis explaining verified original identity/no prior upsampling")
        q = dict(schema_version=1, source_kind="raster", regions=[dict(box_fraction=[0, 0, 1, 1],
                 native_pixels=size, effective_crop_pixels=size)], issues=[], original_basis=args.basis)
    data = dict(image_path=str(args.image.resolve()), image_sha256=hashlib.sha256(raw).hexdigest(),
                image_size=dict(width=size[0], height=size[1]), source_quality=q,
                review_required=True, review_note="Source mapping and final-size labels still require visual review")
    write_report(args.out, data, args.overwrite, (args.image, args.pdf))
    print(f"Saved source quality: {args.out}; source_kind={q['source_kind']}; visual review required")
    return 1 if q["source_kind"] == "unknown" or q.get("issues") else 0


def check(args):
    if not (positive(args.warn_scale) and positive(args.high_scale) and 1 <= args.warn_scale < args.high_scale):
        raise ValueError("Require 1 <= --warn-scale < --high-scale")
    screen = pair(args.display, "--display")
    manifest = load_json(args.manifest)
    if manifest.get("schema_version") != 1 or not isinstance(manifest.get("assets"), list):
        raise ValueError("Expected image-sources schema_version 1 with assets array")
    assets = {}
    for a in manifest["assets"]:
        digest = a.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or digest in assets:
            raise ValueError("Invalid/duplicate asset sha256")
        assets[digest] = a
    found = inventory(args.pptx)
    issues = [{**x, "scope": "inventory"} for x in found["issues"]]
    images, cache, qcache = [], {}, {}
    protected = [args.pptx, args.manifest]
    base = args.manifest.resolve().parent
    for a in assets.values():
        for key in ("path", "quality_path", "source_pdf"):
            if a.get(key):
                protected.append(resolve(a[key], base))
        if a.get("path"):
            protected.append(resolve(a["path"], base).with_suffix(".json"))
    with zipfile.ZipFile(args.pptx) as z:
        # inventory already validates package/XML. Fatal empty inventory is not success.
        if any(x.get("severity") == "error" for x in issues):
            slide_size = None
        else:
            root = ET.fromstring(z.read("ppt/presentation.xml"))
            elem = root.find(f"{{{NS_P}}}sldSz")
            slide_size = pair([float(elem.get("cx", 0)), float(elem.get("cy", 0))] if elem is not None else [], "slide size")
        for slide in found["slides"]:
            for image in slide["images"]:
                rec = dict(page=slide["page"], slide_id=slide["slide_id"], instance_id=image["instance_id"],
                           placement_signature=image["placement_signature"], sha256=image["sha256"],
                           media_part=image["media_part"], issues=[])
                images.append(rec)
                def issue(code, message, severity="review"):
                    rec["issues"].append(dict(code=code, message=message, severity=severity))
                if slide_size is None:
                    issue("INVENTORY_INCOMPLETE", "Resolve package inventory errors before measuring")
                    continue
                try:
                    actual_size, src = placement(image, slide_size)
                    screen_scale = min(screen[i] / slide_size[i] for i in (0, 1))
                    display = [x * screen_scale for x in actual_size]
                    rec.update(display_pixels=display, source_rect=src)
                except (ValueError, TypeError, KeyError) as e:
                    issue("PLACEMENT_UNKNOWN", str(e)); continue
                if len(image["representations"]) != 1 or not image["media_part"].lower().endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp")):
                    issue("REPRESENTATION_REVIEW", "Vector/alternate representations require native raster and fallback inspection; not exempt from quality review")
                    continue
                a = assets.get(image["sha256"])
                if a is None:
                    issue("UNREGISTERED_IMAGE", "No matching asset in source manifest"); q = unknown("Unregistered image")
                else:
                    try:
                        digest = image["sha256"]
                        if digest not in qcache:
                            qcache[digest] = quality_for_asset(a, base, digest, cache, protected)
                        q = qcache[digest]
                        rec["asset_id"] = a["id"]
                    except (ValueError, OSError, ImportError) as e:
                        issue("SOURCE_METADATA_INVALID", str(e)); q = unknown(str(e))
                rec["source_kind"] = q["source_kind"]
                rec["source_quality"] = q
                if q["source_kind"] == "unknown" or q.get("issues"):
                    issue("SOURCE_QUALITY_UNKNOWN", "Native detail is unverified or source analysis has limitations")
                try:
                    if z.getinfo(image["media_part"]).file_size > MAX_MEDIA_BYTES:
                        raise ValueError("Embedded media exceeds size limit")
                    size = pixels(z.read(image["media_part"]))
                    clip = q.get("clip")
                    if clip and not math.isclose(size[0] / size[1], (clip[2] - clip[0]) / (clip[3] - clip[1]), rel_tol=.015):
                        raise ValueError("Embedded image aspect differs from declared PDF crop")
                    stats = sampling(q, size, display, src)
                    rec.update(embedded_pixels=size, **stats)
                    risks = [("OUTPUT_UPSCALED", stats["output_enlargement"])]
                    risks += [("NATIVE_UPSCALED", row["enlargement"]) for row in stats["native_regions"]]
                    for code, ratio in risks:
                        if ratio > args.warn_scale:
                            issue(code, f"Screen/native enlargement {ratio:.3f}x; inspect actual-size labels and original source",
                                  "high" if ratio >= args.high_scale else "review")
                except (ValueError, OSError) as e:
                    issue("PIXELS_UNMEASURED", str(e))
    count = sum(bool(x["issues"]) for x in images)
    result = dict(schema_version=1, pptx=str(args.pptx.resolve()), pptx_sha256=found["pptx_sha256"],
                  display_pixels=screen, display_mapping="whole slide contained in screen; aspect preserved",
                  thresholds=dict(warn_scale=args.warn_scale, high_scale=args.high_scale),
                  status="review_required" if count or issues else "sampling_checked",
                  sampling_ok=not (count or issues), visual_review_required=True,
                  slide_count=found["slide_count"], image_count=len(images), images_needing_review=count,
                  issues=issues, images=images,
                  limitations=["Pixel density cannot measure original JPEG artifacts, optical blur or label legibility.",
                               "Source-to-crop mapping is declared and must be visually verified.",
                               "Unknown geometry, vectors with embedded raster and missing metadata never imply a pass."])
    write_report(args.out, result, args.overwrite, protected)
    print(json.dumps({k: result[k] for k in ("status", "slide_count", "image_count", "images_needing_review")}, ensure_ascii=False))
    return 0 if result["sampling_ok"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("inspect", help="Bind original-source sampling metadata to an existing image")
    p.add_argument("--image", type=Path, required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--pdf", type=Path)
    group.add_argument("--original-raster", action="store_true")
    p.add_argument("--basis", help="Verified original raster provenance and absence of prior interpolation")
    p.add_argument("--page", type=int)
    p.add_argument("--clip", nargs=4, type=float)
    p = sub.add_parser("check", help="Audit actual final PPTX sampling against the source manifest")
    p.add_argument("--pptx", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--display", nargs=2, type=int, default=[1920, 1080], metavar=("WIDTH", "HEIGHT"))
    p.add_argument("--warn-scale", type=float, default=1.25)
    p.add_argument("--high-scale", type=float, default=1.5)
    for p in sub.choices.values():
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        return inspect(args) if args.command == "inspect" else check(args)
    except Exception as e:
        print(f"image_quality: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
