#!/usr/bin/env python3
"""Register and audit PPTX images and supported native source objects; never modify it.

Only the Python standard library is required. Source classification is supplied
by the researcher, not inferred from filenames, notes, or image appearance.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import zipfile

from pptx_inventory import inventory

KINDS = {
    "main_article": "本文正文", "supplementary_information": "补充材料",
    "extended_data": "Extended Data", "other_article": "其他文献",
    "ai_generated": "AI 生成", "redrawn": "据来源重排",
    "original_diagram": "自行绘制", "decorative": "装饰素材",
    "mixed": "混合来源", "unknown": "待核实",
}
ROLES = {"cover", "background", "outline", "research", "summary", "sources", "other", "unknown"}
USAGES = {"evidence", "teaching", "research_workflow", "decoration", "unknown"}
REFERENCED = {"main_article", "supplementary_information", "extended_data", "other_article", "redrawn"}
HASH = re.compile(r"[0-9a-f]{64}\Z")


def sha256(path):
    with Path(path).open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json(path):
    def invalid(value):
        raise ValueError(f"Invalid JSON number: {value}")
    with Path(path).open(encoding="utf-8-sig") as stream:
        return json.load(stream, object_pairs_hook=_unique_pairs, parse_constant=invalid)


def _mapping(items, key, name):
    if not isinstance(items, list):
        raise ValueError(f"{name} must be an array")
    result = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get(key), str) or not item[key].strip():
            raise ValueError(f"{name} entries need a nonempty string {key}")
        if item[key] in result:
            raise ValueError(f"Duplicate {name} {key}: {item[key]}")
        result[item[key]] = item
    return result


def _hashes(image):
    return sorted({item["sha256"] for item in image.get("representations", []) if item.get("sha256")}
                  | ({image["sha256"]} if image.get("sha256") else set()))


def _table_signatures(table):
    return {key: table[key] for key in ("content_signature", "placement_signature")}


def _chart_signatures(chart):
    return {key: chart[key] for key in ("content_signature", "data_signature",
                                        "workbook_signature", "placement_signature")}


def draft_manifest(found):
    """Inventory gives identities only; all source and usage claims start unknown."""
    assets, slides = {}, []
    for slide in found["slides"]:
        images = []
        for number, image in enumerate(slide["images"], 1):
            digest = image.get("sha256")
            if not digest:
                continue  # Inventory issues keep external/broken resources from passing.
            aid = "img-" + digest
            assets.setdefault(aid, dict(id=aid, sha256=digest, kind="unknown", citation="",
                                         locator="", processing=""))
            entry = dict(instance_id=image["instance_id"], asset_id=aid, usage="unknown",
                         label=f"图 {number}", representations=_hashes(image))
            if image.get("placement_signature"):
                entry["placement_signature"] = image["placement_signature"]
            images.append(entry)
        native = [dict(id="table-" + table["shape_id"], kind="unknown", label=f"表 {number}",
                       citation="", locator="", shape_ids=[table["shape_id"]],
                       table_signatures={table["shape_id"]: _table_signatures(table)})
                  for number, table in enumerate(slide.get("tables", []), 1) if table.get("scope") == "slide"]
        native.extend(dict(id="chart-" + chart["shape_id"], kind="unknown", label=f"原生图表 {number}",
                           citation="", locator="", shape_ids=[chart["shape_id"]],
                           chart_signatures={chart["shape_id"]: _chart_signatures(chart)})
                      for number, chart in enumerate(slide.get("charts", []), 1) if chart.get("scope") == "slide")
        slides.append(dict(slide_id=slide["slide_id"], role="unknown", title="",
                           images=images, native_items=native))
    return dict(schema_version=1, assets=list(assets.values()), slides=slides)


def refresh_manifest(found, old):
    """Retain reviewed identities; replaced/new media return to unknown for review."""
    _validate_structure(old)
    fresh = draft_manifest(found)
    old_assets = _mapping(old["assets"], "id", "assets")
    old_by_hash = {a.get("sha256"): a for a in old_assets.values()}
    old_slides = _mapping(old["slides"], "slide_id", "slides")
    replacements = {}
    for i, asset in enumerate(fresh["assets"]):
        previous = old_by_hash.get(asset["sha256"])
        if previous:
            replacements[asset["id"]] = previous["id"]
            fresh["assets"][i] = deepcopy(previous)
    for slide in fresh["slides"]:
        previous = old_slides.get(slide["slide_id"])
        previous_images = {i["instance_id"]: i for i in previous["images"]} if previous else {}
        if previous:
            new_native = slide["native_items"]
            slide.update({k: deepcopy(v) for k, v in previous.items() if k not in {"images", "native_items"}})
            slide["native_items"] = deepcopy(previous.get("native_items", []))
            # Keep reviewed signatures (including stale/deleted objects). Refresh
            # must not silently approve changed native content, data or layout.
            selected = {shape for item in slide["native_items"]
                        for shape in (item.get("shape_ids") if isinstance(item.get("shape_ids"), list) else [])
                        if isinstance(shape, str)}
            identities = {item["id"] for item in slide["native_items"]}
            for item in new_native:
                if set(item["shape_ids"]) <= selected:
                    continue
                while item["id"] in identities:
                    item["id"] += "-new"
                identities.add(item["id"])
                slide["native_items"].append(item)
        for entry in slide["images"]:
            entry["asset_id"] = replacements.get(entry["asset_id"], entry["asset_id"])
            prior = previous_images.get(entry["instance_id"])
            if prior and prior["asset_id"] == entry["asset_id"]:
                # Keep old signatures: refresh must not approve changed crop/position/representation.
                entry.update(deepcopy(prior))
    return fresh


def _validate_structure(manifest):
    if not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        raise ValueError("Expected image source manifest schema_version: 1; legacy manifests require explicit migration")
    assets = _mapping(manifest.get("assets"), "id", "assets")
    slides = _mapping(manifest.get("slides"), "slide_id", "slides")
    hashes = set()
    for asset in assets.values():
        digest = asset.get("sha256")
        if not isinstance(digest, str) or not HASH.fullmatch(digest):
            raise ValueError(f"Invalid asset sha256: {asset['id']}")
        if digest in hashes:
            raise ValueError("Register identical embedded bytes once; use mixed components for a composite source")
        hashes.add(digest)
    for slide in slides.values():
        _mapping(slide.get("images"), "instance_id", "images")
        _mapping(slide.get("native_items", []), "id", "native_items")
        for image in slide["images"]:
            reps = image.get("representations")
            if not isinstance(reps, list) or not reps or any(not isinstance(h, str) or not HASH.fullmatch(h) for h in reps):
                raise ValueError(f"Invalid/missing representations for {image['instance_id']}; use init to capture embedded identities")
    return assets, slides


def _source_label(source):
    kind = source.get("kind", "unknown")
    if kind == "mixed":
        return "；".join(f"{c.get('region', '未注明区域')}：{_source_label(c)}" for c in source.get("components", []))
    result = KINDS.get(kind, "待核实")
    if kind in REFERENCED:
        if kind in {"other_article", "redrawn"}:
            result += "，" + source.get("short_citation", source.get("citation", ""))
        result += "，" + source.get("locator", "")
    elif kind == "ai_generated":
        result += "（教学示意／思路流程，非实验依据）"
    elif kind == "decorative":
        result += "，" + source.get("short_citation", source.get("citation", ""))
    return result


def audit(pptx, manifest_path, check_disclosure=False):
    pptx, manifest_path = Path(pptx), Path(manifest_path)
    manifest = load_json(manifest_path)
    assets, declared_slides = _validate_structure(manifest)
    found = inventory(pptx)
    errors, warnings, entries = [], [], []

    def issue(code, message, warning=False, **where):
        (warnings if warning else errors).append(dict(code=code, message=message, **where))

    for item in found.get("issues", []):
        issue(item["code"], item["message"], warning=item.get("severity") == "warning",
              **{k: v for k, v in item.items() if k not in {"code", "message", "severity"}})

    def require(source, field, **where):
        if not isinstance(source.get(field), str) or not source[field].strip():
            issue("MISSING_SOURCE_FIELD", f"Missing nonempty {field}", **where)

    def validate_source(source, component=False, **where):
        kind = source.get("kind")
        if kind not in KINDS or kind == "unknown":
            issue("UNKNOWN_SOURCE", "Source category has not been verified", **where)
            return False
        if component:
            require(source, "region", **where)
        if kind == "mixed":
            components = source.get("components")
            if component or not isinstance(components, list) or len(components) < 2 or any(not isinstance(c, dict) for c in components):
                issue("INVALID_COMPONENTS", "Mixed source needs at least two non-nested region records", **where)
                return False
            statuses = [validate_source(c, component=True, **where) for c in components]
            return any(statuses)
        if kind in REFERENCED:
            require(source, "citation", **where)
            require(source, "locator", **where)
        elif kind == "ai_generated":
            require(source, "generator", **where)
            require(source, "evidence_basis", **where)
        elif kind == "original_diagram":
            require(source, "evidence_basis", **where)
        elif kind == "decorative":
            require(source, "citation", **where)
        return kind == "ai_generated"

    used_assets = set()
    verified_assets = {}
    source_texts = []
    actual_slide_ids = {s["slide_id"] for s in found["slides"]}
    for stale in declared_slides.keys() - actual_slide_ids:
        issue("REMOVED_SLIDE", "Slide no longer exists; omitted from regenerated source index", warning=True, slide_id=stale)
    for slide in found["slides"]:
        sid, page = slide["slide_id"], slide["page"]
        where = dict(slide_id=sid, page=page)
        plan = declared_slides.get(sid)
        if not plan:
            issue("UNREGISTERED_SLIDE", "New slide needs a role and image-use registration", **where)
            continue
        role = plan.get("role")
        if role not in ROLES or role == "unknown":
            issue("UNKNOWN_ROLE", "Set this slide's actual role before validating AI image use", **where)
        if role == "sources":
            source_texts.extend(t["text"] for t in slide.get("texts", []) if t.get("name", "").startswith("image-sources-"))
        declared = _mapping(plan["images"], "instance_id", "images")
        actual = {i["instance_id"]: i for i in slide["images"]}
        for stale in declared.keys() - actual.keys():
            issue("REMOVED_IMAGE", "Registered image is missing or its shape identity changed; review this usage", instance_id=stale, **where)
        for image in slide["images"]:
            iid = image["instance_id"]
            use = declared.get(iid)
            location = dict(instance_id=iid, **where)
            if not use:
                issue("UNREGISTERED_IMAGE", "Displayed image has no source-use record", **location)
                continue
            asset = assets.get(use.get("asset_id"))
            if not asset:
                issue("MISSING_ASSET", "Image use references an unknown asset_id", **location)
                continue
            aid = asset["id"]
            used_assets.add(aid)
            if asset["sha256"] != image.get("sha256"):
                issue("IMAGE_CHANGED", "Embedded media differs from the registered image; verify the replacement source", asset_id=aid, **location)
            if sorted(set(use["representations"])) != _hashes(image):
                issue("REPRESENTATION_CHANGED", "Embedded image/fallback media changed; recheck all representations", **location)
            if image.get("placement_signature") and use.get("placement_signature") != image["placement_signature"]:
                issue("PLACEMENT_CHANGED", "Image position/crop changed or was not recorded; review label and crop, then update signature", **location)
            if aid not in verified_assets:
                require(asset, "processing", asset_id=aid)
                verified_assets[aid] = validate_source(asset, asset_id=aid)
                if asset.get("path"):
                    path = Path(asset["path"])
                    path = path if path.is_absolute() else manifest_path.parent / path
                    if not path.is_file():
                        issue("MISSING_ASSET_FILE", "Registered local image file is missing", asset_id=aid, path=str(path))
                    else:
                        expected = asset.get("file_sha256", asset["sha256"])
                        if not isinstance(expected, str) or not HASH.fullmatch(expected) or sha256(path) != expected:
                            issue("ASSET_FILE_CHANGED", "Registered local image file no longer matches its recorded bytes", asset_id=aid, path=str(path))
            usage = use.get("usage")
            if usage not in USAGES or usage == "unknown":
                issue("UNKNOWN_USAGE", "Set image usage; image type alone does not establish its role", **location)
            require(use, "label", **location)
            if verified_assets[aid]:
                allowed = ((role == "background" and usage in {"teaching", "research_workflow"})
                           or (role in {"research", "outline", "summary"} and usage == "research_workflow"))
                if not allowed:
                    issue("AI_USAGE_FORBIDDEN", "AI images may teach background or map research logic; never serve as experimental evidence", **location)
            entries.append(dict(page=page, slide_id=sid, hidden=slide.get("hidden", False),
                                title=plan.get("title", ""), label=use.get("label", ""),
                                instance_id=iid, asset_id=aid, media_part=image.get("media_part"),
                                kind=asset.get("kind"), usage=usage, source=deepcopy(asset),
                                source_label=_source_label(asset)))
        native_shapes = set(slide.get("shape_ids", []))
        actual_tables = {table["shape_id"]: table for table in slide.get("tables", [])
                         if table.get("scope") == "slide"}
        actual_charts = {chart["shape_id"]: chart for chart in slide.get("charts", [])
                         if chart.get("scope") == "slide"}
        actual_shapes = {shape["shape_id"]: shape for shape in slide.get("native_shapes", [])}
        claimed_shapes = set()
        for native in plan.get("native_items", []):
            label = native.get("label", "")
            location = dict(native_id=native["id"], **where)
            if native.get("kind") not in {"redrawn", "original_diagram"}:
                issue("INVALID_NATIVE_KIND", "Native records describe editable redraws or original diagrams", **location)
            require(native, "label", **location)
            validate_source(native, **location)
            selected = native.get("shape_ids")
            if not isinstance(selected, list) or not selected or any(not isinstance(i, str) for i in selected):
                issue("INVALID_NATIVE_SELECTOR", "Native item requires explicit shape_ids", **location)
            else:
                if set(selected) - native_shapes:
                    issue("MISSING_NATIVE_SHAPE", "A registered editable object has been deleted or replaced", **location)
                if claimed_shapes & set(selected):
                    issue("DUPLICATE_NATIVE_SHAPE", "Native shape appears in more than one source record", **location)
                claimed_shapes.update(selected)
                signatures = native.get("table_signatures", {})
                if not isinstance(signatures, dict):
                    issue("INVALID_NATIVE_TABLE_SIGNATURES", "table_signatures must map table shape IDs to signatures", **location)
                    signatures = {}
                for shape_id in signatures:
                    if shape_id not in selected:
                        issue("INVALID_NATIVE_TABLE_SELECTOR", "Registered table signature is outside this item's shape_ids",
                              shape_id=shape_id, **location)
                    if shape_id not in actual_tables:
                        issue("MISSING_NATIVE_TABLE", "Registered table was deleted or replaced with another object type",
                              shape_id=shape_id, **location)
                for shape_id in set(selected) & actual_tables.keys():
                    recorded = signatures.get(shape_id)
                    if (not isinstance(recorded, dict)
                            or any(not isinstance(recorded.get(key), str) or not HASH.fullmatch(recorded[key])
                                   for key in ("content_signature", "placement_signature"))):
                        issue("MISSING_NATIVE_TABLE_SIGNATURES", "Record the inventoried table content and placement signatures after source review",
                              shape_id=shape_id, **location)
                        continue
                    actual_table = actual_tables[shape_id]
                    if recorded["content_signature"] != actual_table["content_signature"]:
                        issue("NATIVE_TABLE_CHANGED", "Table cells or merge structure changed; verify values, units and source before accepting",
                              shape_id=shape_id, **location)
                    if recorded["placement_signature"] != actual_table["placement_signature"]:
                        issue("NATIVE_TABLE_PLACEMENT_CHANGED", "Table position or row/column dimensions changed; review readability and position label",
                              shape_id=shape_id, **location)
                for field, actual_objects, signature_keys, code in (
                    ("chart_signatures", actual_charts,
                     ("content_signature", "data_signature", "workbook_signature", "placement_signature"), "CHART"),
                    ("shape_signatures", actual_shapes,
                     ("content_signature", "placement_signature"), "SHAPE"),
                ):
                    recorded_objects = native.get(field, {})
                    if not isinstance(recorded_objects, dict):
                        issue(f"INVALID_NATIVE_{code}_SIGNATURES", f"{field} must map selected shape IDs to signatures", **location)
                        recorded_objects = {}
                    for shape_id in recorded_objects:
                        if shape_id not in selected or shape_id not in actual_objects:
                            issue(f"MISSING_OR_REPLACED_NATIVE_{code}", "Signed native object is absent, replaced, hidden or outside this selector",
                                  shape_id=shape_id, **location)
                    for shape_id in set(selected) & actual_objects.keys():
                        recorded = recorded_objects.get(shape_id)
                        if (not isinstance(recorded, dict) or any(
                                not isinstance(recorded.get(key), str) or not HASH.fullmatch(recorded[key])
                                for key in signature_keys)):
                            issue(f"MISSING_NATIVE_{code}_SIGNATURES", "Review the source and current object, then record every inventoried signature; old selectors alone do not approve content",
                                  shape_id=shape_id, **location)
                            continue
                        for key in signature_keys:
                            if recorded[key] != actual_objects[shape_id][key]:
                                issue(f"NATIVE_{code}_{key.removesuffix('_signature').upper()}_CHANGED",
                                      "Native content, connection, data or placement changed; source and visual review are required before updating signatures",
                                      shape_id=shape_id, **location)
                for shape_id in set(selected) - (actual_tables.keys() | actual_charts.keys() | actual_shapes.keys()):
                    issue("UNSUPPORTED_NATIVE_SELECTOR", "Native source selectors must identify visible supported tables, charts, shapes, connectors or groups; images have their own records",
                          shape_id=shape_id, **location)
            entries.append(dict(page=page, slide_id=sid, hidden=slide.get("hidden", False),
                                title=plan.get("title", ""), label=label, native_id=native["id"],
                                kind=native.get("kind"), source=deepcopy(native), source_label=_source_label(native)))
        for shape_id in actual_tables.keys() - claimed_shapes:
            issue("UNREGISTERED_NATIVE_TABLE", "Native table has no reviewed source record in native_items",
                  shape_id=shape_id, **where)
        for shape_id in actual_charts.keys() - claimed_shapes:
            issue("UNREGISTERED_NATIVE_CHART", "Native chart has no reviewed source record in native_items",
                  shape_id=shape_id, **where)
    unused = sorted(assets.keys() - used_assets)
    if unused:
        issue("UNUSED_ASSETS", "Catalog assets not displayed are excluded from the source index", warning=True, asset_ids=unused)
    lines = [f"第 {e['page']} 页{'（隐藏）' if e['hidden'] else ''}｜{e['label']}：{e['source_label']}" for e in entries]
    if not lines:
        lines = ["本稿无已登记的图片或来源重排对象。"]
    disclosure_status = "not_checked"
    if check_disclosure:
        normalize = lambda text: re.sub(r"\s+", "", text)
        if not source_texts:
            issue("DISCLOSURE_MISSING", "No source-index text boxes named image-sources-* on source slides")
            disclosure_status = "failed"
        elif normalize("".join(source_texts)) != normalize("".join(lines)):
            issue("DISCLOSURE_STALE", "Visible source-index text differs from the actual final-page image index")
            disclosure_status = "failed"
        else:
            disclosure_status = "passed"
    else:
        issue("DISCLOSURE_NOT_CHECKED", "Index data was regenerated; visible PPT source-page text has not been checked", warning=True)
    index = dict(schema_version=1, validated=not errors, pptx_sha256=found["pptx_sha256"], slide_count=found["slide_count"],
                 entries=entries, lines=lines, category_counts=dict(Counter(e["kind"] for e in entries)))
    return dict(ok=not errors, checked_at=datetime.now(timezone.utc).isoformat(), pptx=str(pptx.resolve()),
                pptx_sha256=found["pptx_sha256"], manifest_sha256=sha256(manifest_path),
                slide_count=found["slide_count"], image_count=sum(len(s["images"]) for s in found["slides"]),
                native_table_count=sum(len(s.get("tables", [])) for s in found["slides"]),
                native_chart_count=sum(len(s.get("charts", [])) for s in found["slides"]),
                disclosure_check=disclosure_status, errors=errors, warnings=warnings, index=index,
                limits=["Source identities, native redraw completeness and scientific meaning require human verification.",
                        "Hash matching verifies registered media, not the truth of a source declaration.",
                        "OOXML text checks do not prove visual readability; render and inspect final slides."])


def index_markdown(index):
    rows = ["# 图片来源索引", "", f"最终页数：{index['slide_count']}。按最终 PPT 页序生成。", ""]
    rows.extend("- " + line for line in index["lines"])
    cited = set()
    for entry in index["entries"]:
        source = entry["source"]
        components = source.get("components", [source])
        for component in components:
            for key in ("citation", "evidence_basis"):
                value = component.get(key)
                if value and value not in cited:
                    if not cited:
                        rows.extend(["", "## 出处与示意依据", ""])
                    rows.append("- " + value)
                    cited.add(value)
    return "\n".join(rows) + "\n"


def _write(path, text, overwrite):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        return
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("inventory", "init", "refresh", "check"):
        child = sub.add_parser(command)
        child.add_argument("--pptx", required=True, type=Path)
        child.add_argument("--out", required=True, type=Path)
        child.add_argument("--overwrite", action="store_true", help="Replace output files, never the input PPTX or manifest")
        if command in {"refresh", "check"}:
            child.add_argument("--manifest", required=True, type=Path)
        if command == "check":
            child.add_argument("--index-json", type=Path)
            child.add_argument("--index-md", type=Path)
            child.add_argument("--check-disclosure", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not args.pptx.is_file():
            raise OSError(f"PPTX input does not exist: {args.pptx}")
        if not zipfile.is_zipfile(args.pptx):
            raise ValueError(f"PPTX input is not a valid ZIP package: {args.pptx}")
        outputs = [args.out] + [p for p in (getattr(args, "index_json", None), getattr(args, "index_md", None)) if p]
        protected = {args.pptx.resolve()}
        if hasattr(args, "manifest"):
            protected.add(args.manifest.resolve())
        resolved = [p.resolve() for p in outputs]
        if len(set(resolved)) != len(resolved) or protected & set(resolved):
            raise ValueError("Output paths must be distinct from each other and input files")
        for path in outputs:
            if path.exists() and not args.overwrite:
                raise ValueError(f"Output exists; select a new name or pass --overwrite: {path}")
        if args.command == "check":
            result = audit(args.pptx, args.manifest, args.check_disclosure)
        else:
            found = inventory(args.pptx)
            if args.command == "inventory":
                result = found
            elif args.command == "init":
                result = draft_manifest(found)
            else:
                result = refresh_manifest(found, load_json(args.manifest))
                # A refreshed manifest may be saved in a different directory.
                # Keep each registered file pointing to the same source bytes.
                for asset in result["assets"]:
                    if asset.get("path") and not Path(asset["path"]).is_absolute():
                        source_path = (args.manifest.parent / asset["path"]).resolve()
                        try:
                            asset["path"] = os.path.relpath(source_path, args.out.parent.resolve())
                        except ValueError:  # Different Windows drives have no relative path.
                            asset["path"] = str(source_path)
        encode = lambda obj: json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        _write(args.out, encode(result), args.overwrite)
        if args.command == "check":
            if args.index_json:
                _write(args.index_json, encode(result["index"]), args.overwrite)
            if args.index_md:
                _write(args.index_md, index_markdown(result["index"]), args.overwrite)
            print(encode({k: result[k] for k in ("ok", "slide_count", "image_count", "disclosure_check", "errors", "warnings")}))
            return 0 if result["ok"] else 1
        issues = found.get("issues", [])
        print(encode(dict(output=str(args.out.resolve()), slide_count=found["slide_count"], issues=issues,
                          source_status="not_a_source_audit")))
        return 1 if any(i.get("severity") != "warning" for i in issues) else 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"image_sources: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
