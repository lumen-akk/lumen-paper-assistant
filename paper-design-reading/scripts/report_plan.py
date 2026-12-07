#!/usr/bin/env python3
"""Check a reusable report plan. Structural success does not verify scientific claims."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys


ROLES = {"cover", "sources", "background", "outline", "research", "summary", "other"}
STRUCTURAL_ROLES = {"cover", "sources"}
REQUIRED_TEXT_ROLES = ("chapter", "topic", "body", "caption")


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def nonnegative(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def check_plan(plan, selected=None, roster=None):
    """Validate data without rewriting it. selected contains stable slide IDs, not page numbers."""
    errors, warnings = [], []

    def error(path, code, message):
        errors.append({"path": path, "code": code, "message": message})

    def text_field(obj, key, path):
        if not nonempty(obj.get(key)):
            error(f"{path}.{key}", "required_text", "需要非空文本。")

    def text_list(value, path):
        if not isinstance(value, list) or any(not nonempty(x) for x in value):
            error(path, "text_list", "需要文本列表；没有适用项时使用 []。")
            return []
        if len(value) != len(set(value)):
            error(path, "duplicate_value", "列表中有重复项。")
        return value

    def records(value, path, unique_titles=False):
        if not isinstance(value, list):
            error(path, "records", "需要对象列表。")
            return {}, []
        result, ordered, titles = {}, [], set()
        for i, record in enumerate(value):
            at = f"{path}[{i}]"
            if not isinstance(record, dict):
                error(at, "record_type", "每项需要是对象。")
                continue
            identifier = record.get("id")
            if not nonempty(identifier):
                error(at + ".id", "required_id", "需要非空稳定 ID。")
                continue
            if identifier in result:
                error(at + ".id", "duplicate_id", f"重复 ID：{identifier}")
                continue
            result[identifier] = record
            ordered.append(identifier)
            if unique_titles:
                title = record.get("title")
                text_field(record, "title", at)
                if nonempty(title):
                    if title in titles:
                        error(at + ".title", "duplicate_title", "章节标题应与章节 ID 一一对应。")
                    titles.add(title)
        return result, ordered

    if not isinstance(plan, dict):
        return {"ok": False, "errors": [{"path": "$", "code": "plan_type", "message": "计划需要是 JSON 对象。"}],
                "warnings": [], "checked_slide_ids": []}
    if type(plan.get("schema_version")) is not int or plan["schema_version"] != 1:
        error("schema_version", "schema_version", "当前支持 schema_version: 1。")
    audience = plan.get("audience")
    if not isinstance(audience, dict):
        error("audience", "audience_type", "需要记录受众已有知识与本次目标。")
        audience = {}
    text_field(audience, "goal", "audience")
    known = set(text_list(audience.get("known_concepts"), "audience.known_concepts"))

    scope = plan.get("scope", {"kind": "full"})
    if not isinstance(scope, dict):
        error("scope", "scope_type", "scope 需要是对象。")
        scope = {}
    partial = scope.get("kind") == "partial"
    if scope.get("kind") not in ("full", "partial"):
        error("scope.kind", "scope_kind", "只能为 full 或 partial。")
    external = scope.get("external_concepts", {})
    if not isinstance(external, dict):
        error("scope.external_concepts", "external_type", "需要以概念 ID 为键、此前已讲说明为值的对象。")
    else:
        for concept, reason in external.items():
            if not nonempty(concept) or not nonempty(reason):
                error("scope.external_concepts", "external_reason", "每个外部已讲概念都需要明确说明。")
            else:
                known.add(concept)

    design = plan.get("design")
    if not isinstance(design, dict):
        error("design", "design_type", "需要共享设计对象。")
        design = {}
    canvas = design.get("canvas", {})
    if not isinstance(canvas, dict):
        error("design.canvas", "canvas_type", "需要 width、height（CSS px）。")
        canvas = {}
    for key in ("width", "height"):
        if not positive(canvas.get(key)):
            error(f"design.canvas.{key}", "positive_number", "需要有限正数。")
    for key in ("margin", "gap"):
        if not nonnegative(design.get(key)):
            error(f"design.{key}", "nonnegative_number", "需要有限非负数（CSS px）。")
    if all(positive(canvas.get(k)) for k in ("width", "height")):
        edge = min(canvas["width"], canvas["height"])
        margin = design.get("margin")
        if nonnegative(margin) and 2 * margin >= edge:
            error("design.margin", "no_content_area", "页边距不能占满画布。")
        gap = design.get("gap")
        if nonnegative(margin) and nonnegative(gap) and gap >= edge - 2 * margin:
            error("design.gap", "excessive_gap", "间距必须小于可用内容区域。")
    text_field(design, "font_family", "design")
    colors = design.get("colors", {})
    if not isinstance(colors, dict):
        error("design.colors", "colors_type", "需要 ink、accent、muted 色值。")
        colors = {}
    for key in ("ink", "accent", "muted"):
        value = colors.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", value):
            error(f"design.colors.{key}", "color", "需要 #RRGGBB 或 #RRGGBBAA 色值。")
    text_roles = design.get("text_roles", {})
    if not isinstance(text_roles, dict):
        error("design.text_roles", "text_roles_type", "需要文字角色与字号、行高倍数。")
        text_roles = {}
    for key in sorted(set(REQUIRED_TEXT_ROLES) | set(text_roles)):
        role = text_roles.get(key)
        if not isinstance(role, dict):
            error(f"design.text_roles.{key}", "text_role", "需要 size、leading。")
            continue
        for field in ("size", "leading"):
            if not positive(role.get(field)):
                error(f"design.text_roles.{key}.{field}", "positive_number", "需要有限正数；leading 为行高倍数。")
    primary = "chapter"
    if "title_hierarchy" in design:
        hierarchy = design["title_hierarchy"]
        if (not isinstance(hierarchy, dict) or set(hierarchy) != {"primary", "basis"}
                or hierarchy.get("primary") not in ("chapter", "topic")
                or not nonempty(hierarchy.get("basis"))):
            error("design.title_hierarchy", "title_hierarchy_config",
                  "显式层级需要 primary: chapter/topic 与非空 basis；不能省略理由或使用其他字段。")
        else:
            primary = hierarchy["primary"]
    secondary = "topic" if primary == "chapter" else "chapter"
    major, minor = text_roles.get(primary), text_roles.get(secondary)
    if isinstance(major, dict) and isinstance(minor, dict):
        if positive(major.get("size")) and positive(minor.get("size")) and major["size"] <= minor["size"]:
            error("design.text_roles", "title_hierarchy",
                  f"主标题角色 {primary} 的字号必须严格大于次标题角色 {secondary}。")

    from report_delivery import validate_cover_design
    for problem in validate_cover_design(design):
        error("design.cover_text_roles", problem["code"], problem["message"])

    sections, _ = records(plan.get("sections"), "sections", unique_titles=True)
    assets, _ = records(plan.get("assets"), "assets")
    for identifier, asset in assets.items():
        text_field(asset, "source", f"assets[{identifier}]")
        text_field(asset, "locator", f"assets[{identifier}]")
    slides, order = records(plan.get("slides"), "slides")
    if not order:
        error("slides", "empty_slides", "计划至少需要一页。")
    requested = list(selected) if selected is not None else order
    if len(requested) != len(set(requested)):
        error("scope", "duplicate_selection", "检查范围包含重复页面 ID。")
    for identifier in requested:
        if identifier not in slides:
            error("scope", "unknown_slide", f"检查范围中的页面不存在：{identifier}")
    chosen = set(requested)
    checked = [identifier for identifier in order if identifier in chosen]
    partial = partial or selected is not None
    for index, identifier in enumerate(order):
        slide = slides[identifier]
        at = f"slides[{identifier}]"
        # Unchanged earlier slides may supply explicitly recorded teaching history.
        teaches = slide.get("teaches", [])
        if identifier not in chosen:
            if isinstance(teaches, list):
                known.update(x for x in teaches if nonempty(x))
            continue
        text_field(slide, "title", at)
        if "visible_texts" in slide:
            from report_delivery import validate_contract
            for problem in validate_contract(slide, design):
                errors.append({**problem, "path": at + ".visible_texts"})
        if "navigation_text" in slide:
            nav = slide["navigation_text"]
            section = sections.get(slide.get("section_id"), {})
            if not nonempty(nav) or (section and not nav.endswith(section.get("title", ""))):
                error(at + ".navigation_text", "navigation_mapping", "导航必须以所属章节的统一标题结束。")
        role = slide.get("role")
        if not isinstance(role, str) or role not in ROLES:
            error(at + ".role", "slide_role", "页面角色不受支持。")
            role = "other"
        section_id = slide.get("section_id")
        if role == "research" and not nonempty(section_id):
            error(at + ".section_id", "research_section", "研究页需要所属章节 ID。")
        if section_id is not None:
            if not nonempty(section_id) or section_id not in sections:
                error(at + ".section_id", "unknown_section", "引用的章节不存在。")
            elif "section_title" in slide and slide["section_title"] != sections[section_id].get("title"):
                error(at + ".section_title", "section_title_mismatch", "章名应从统一章节映射读取。")
        if role in STRUCTURAL_ROLES:
            evidence = text_list(slide["evidence"], at + ".evidence") if "evidence" in slide else []
        else:
            for field in ("question", "understanding_goal", "conclusion"):
                text_field(slide, field, at)
            requires = text_list(slide.get("requires"), at + ".requires")
            teaches = text_list(slide.get("teaches"), at + ".teaches")
            evidence = text_list(slide.get("evidence"), at + ".evidence")
            text_list(slide.get("limitations"), at + ".limitations")
            if not isinstance(slide.get("next"), str) or (index < len(order) - 1 and not nonempty(slide.get("next"))):
                error(at + ".next", "transition", "需要下一页衔接说明；计划末页可为空文本。")
            for concept in requires:
                if concept not in known and concept not in teaches:
                    later = [sid for sid in order[index + 1:] if isinstance(slides[sid].get("teaches"), list)
                             and concept in slides[sid]["teaches"]]
                    detail = f"概念 {concept} 在使用前未记录解释或受众基础。"
                    if later:
                        detail += " 后续才在 " + ", ".join(later) + " 引入。"
                    error(at + ".requires", "knowledge_order", detail)
            known.update(teaches)
            if role == "research" and not evidence:
                error(at + ".evidence", "research_evidence", "研究页必须记录支持它的正文、图、补充材料、数据或代码证据。")
        for reference in evidence:
            if reference not in assets:
                error(at + ".evidence", "unknown_asset", f"证据引用不存在：{reference}")

    if roster is not None:
        actual, actual_order = records(roster, "roster")
        expected_order = checked if selected is not None else order
        compared_order = [sid for sid in actual_order if sid in chosen] if selected is not None else actual_order
        if compared_order != expected_order:
            error("roster", "roster_order", "生成器的页面清单与检查范围中的计划页序不一致。")
        for identifier in expected_order:
            if identifier not in actual:
                error("roster", "missing_slide", f"生成器清单缺少：{identifier}")
                continue
            for key in ("title", "section_id"):
                if actual[identifier].get(key) != slides[identifier].get(key):
                    error(f"roster[{identifier}].{key}", "roster_mapping", "生成器应直接读取计划中的页面标题与章节 ID。")
            section_id = slides[identifier].get("section_id")
            if "section_title" in actual[identifier] and isinstance(section_id, str) and section_id in sections:
                if actual[identifier]["section_title"] != sections[section_id].get("title"):
                    error(f"roster[{identifier}].section_title", "section_title_mismatch", "生成器章名与章节映射不一致。")
    else:
        warnings.append({"code": "roster_not_checked", "message": "未提供生成器页清单；尚未核对实际生成页面与计划的映射。"})
    warnings.append({"code": "semantic_review_required", "message": "结构通过不证明背景讲清或结论正确；仍须实际核查同页先解释后使用、证据支持范围与最终页面。"})
    if partial:
        warnings.append({"code": "partial_scope", "message": "仅核对所列页面与已声明的上下文，不代表整套汇报通过。"})
    return {"ok": not errors, "errors": errors, "warnings": warnings, "checked_slide_ids": checked}


def load_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"JSON 键重复：{key}")
            result[key] = value
        return result

    def constant(value):
        raise ValueError(f"不支持非有限 JSON 数字：{value}")

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs, parse_constant=constant)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check"])
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--slides", nargs="+", help="Only check these stable slide IDs")
    parser.add_argument("--roster", type=Path, help="JSON list from the slide generator: id/title/section_id")
    parser.add_argument("--reader-ledger", type=Path, help="This paper's reader-insights.json; otherwise use linked/nearby ledger")
    parser.add_argument("--out", type=Path, help="Optional report JSON; defaults to stdout")
    parser.add_argument("--overwrite", action="store_true", help="Allow replacing an existing report only")
    args = parser.parse_args(argv)
    inputs = [args.plan] + ([args.roster] if args.roster else [])
    report = {"ok": False, "errors": [], "warnings": [], "plan_sha256": None}
    try:
        payload = args.plan.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        plan = load_json(args.plan)
        context = plan.get("reader_context") if isinstance(plan, dict) else None
        ledger_path = args.reader_ledger
        if ledger_path is None and isinstance(context, dict) and nonempty(context.get("ledger_path")):
            linked = Path(context["ledger_path"])
            ledger_path = linked if linked.is_absolute() else args.plan.resolve().parent / linked
        if ledger_path is None:
            parent = args.plan.resolve().parent
            ledger_path = next((p / "reader-insights.json" for p in (parent, parent.parent)
                                if (p / "reader-insights.json").is_file()), None)
        if ledger_path is not None:
            inputs.extend([ledger_path, ledger_path.resolve().parent / "state.json"])
        style = plan.get("style") if isinstance(plan, dict) else None
        if isinstance(style, dict) and nonempty(style.get("lock_path")):
            style_path = Path(style["lock_path"])
            inputs.append(style_path if style_path.is_absolute() else args.plan.resolve().parent / style_path)
        if args.out:
            target = args.out.resolve()
            if any(target == source.resolve() or (target.exists() and source.exists() and target.samefile(source))
                   for source in inputs):
                raise ValueError("输出不能覆盖输入计划、页面清单、阅读台账、状态或版式快照。")
            if target.exists() and not args.overwrite:
                raise ValueError("输出文件已存在；确认重新生成后显式使用 --overwrite。")
        report = check_plan(plan, args.slides, load_json(args.roster) if args.roster else None)
        if isinstance(plan, dict) and "style" in plan:
            from report_style import check_binding
            style_report = check_binding(plan, args.plan)
            report["style_check"] = style_report
            report["errors"].extend(style_report["errors"])
            report["warnings"].extend(style_report["warnings"])
        if ledger_path is not None:
            from reading_insights import load_ledger
            from reader_bridge import check_reader_plan
            ledger_digest = hashlib.sha256(ledger_path.read_bytes()).hexdigest()
            reader_report = check_reader_plan(plan, load_ledger(ledger_path), ledger_digest, args.slides)
            if hashlib.sha256(ledger_path.read_bytes()).hexdigest() != ledger_digest:
                raise ValueError("核验期间阅读台账发生变化，请读取最新版本后重试。")
            report["reader_check"] = reader_report
            report["reader_ledger_sha256"] = ledger_digest
            report["errors"].extend(reader_report["errors"])
            report["warnings"].extend(reader_report["warnings"])
        elif isinstance(plan, dict) and ("reader_context" in plan or "reader_coverage" in plan):
            report["errors"].append({"code": "reader_ledger_missing", "path": "reader_context",
                                      "message": "计划声明了阅读衔接，但未找到台账；提供 --reader-ledger 或有效 ledger_path。"})
        else:
            report["warnings"].append({"code": "reading_history_not_checked",
                                        "message": "没有关联阅读台账；旧计划可继续使用，但未证明阅读追问已进入 PPT。"})
        report["ok"] = not report["errors"]
        if hashlib.sha256(args.plan.read_bytes()).hexdigest() != digest:
            raise ValueError("核验期间计划发生变化，请读取最新版本后重试。")
        report["plan_sha256"] = digest
        rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("w" if args.overwrite else "x", encoding="utf-8") as stream:
                stream.write(rendered)
        print(rendered, end="")
        return 0 if report["ok"] else 1
    except (OSError, ValueError, TypeError) as exc:
        report = {"ok": False, "errors": [{"code": "input_or_output_error", "message": str(exc)}],
                  "warnings": [], "plan_sha256": locals().get("digest")}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2


if __name__ == "__main__":
    sys.exit(main())
