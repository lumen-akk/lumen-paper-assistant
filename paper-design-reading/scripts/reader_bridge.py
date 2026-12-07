#!/usr/bin/env python3
"""Carry recorded reader questions into a report and audit their declared coverage.

Read-only with respect to the ledger, reading state, plan and PPTX. Structural
coverage and exact native slide text are inspectable; scientific accuracy,
explanation sufficiency, visibility after rendering and visual quality are not.
Only the standard library and sibling skill modules are used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

from reading_insights import FILENAME, load_ledger, validate_ledger
from pptx_inventory import inventory


PLACEMENTS = {"slide", "notes", "appendix", "omitted", "outside_scope"}
ANSWER_LEVEL = {"unresolved": 0, "partial": 1, "verified": 2}
SEMANTIC_WARNING = {
    "code": "reader_semantic_review_required",
    "message": "结构和文字出现不证明解释充分、证据准确或最终可见；仍须核对回答、限制与实际渲染页面。",
}


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_reader_plan(plan, ledger, ledger_sha256, selected=None):
    """Validate reader coverage without changing inputs; selected uses plan IDs.

    Ledger identity and all coverage references are always checked. A selected
    check never certifies the unselected pages or the complete presentation.
    """
    errors, warnings = [], []

    def error(path, code, message):
        errors.append({"path": path, "code": code, "message": message})

    def texts(value, path):
        if not isinstance(value, list) or any(not nonempty(x) for x in value):
            error(path, "reader_text_list", "需要非空字符串组成的列表；无适用项用 []。")
            return []
        if len(value) != len(set(value)):
            error(path, "reader_duplicate_value", "列表不能包含重复项。")
        return value

    try:
        validate_ledger(ledger)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "errors": [{"code": "invalid_reader_ledger", "message": str(exc)}],
                "warnings": [], "checked_question_ids": [], "unchecked_question_ids": [],
                "full_report_checked": False}
    if not isinstance(plan, dict):
        return {"ok": False, "errors": [{"code": "reader_plan_type", "message": "计划需要是对象。"}],
                "warnings": [], "checked_question_ids": [], "unchecked_question_ids": [],
                "full_report_checked": False}

    context = plan.get("reader_context")
    if not isinstance(context, dict):
        error("reader_context", "reader_context_required", "存在阅读台账时需要 reader_context。")
        context = {}
    for field in ("paper_id", "ledger_path", "ledger_sha256", "history_note", "focus_strategy"):
        if not nonempty(context.get(field)):
            error(f"reader_context.{field}", "reader_context_text", "需要非空文本。")
    if context.get("paper_id") != ledger["paper_id"]:
        error("reader_context.paper_id", "reader_paper_mismatch", "计划与阅读台账必须属于同一篇论文。")
    if (not isinstance(ledger_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", ledger_sha256)
            or context.get("ledger_sha256") != ledger_sha256):
        error("reader_context.ledger_sha256", "reader_ledger_stale", "台账哈希缺失或已变化；需根据当前台账复核计划。")
    if ledger["history"]["coverage"] != "complete":
        warnings.append({"code": "reader_history_incomplete", "message": "阅读历史不完整；没有记录的问题不能视为用户不关注。",
                         "history": ledger["history"]})

    slides = {s["id"]: s for s in plan.get("slides", [])
              if isinstance(s, dict) and nonempty(s.get("id"))} if isinstance(plan.get("slides"), list) else {}
    assets = {a["id"] for a in plan.get("assets", [])
              if isinstance(a, dict) and nonempty(a.get("id"))} if isinstance(plan.get("assets"), list) else set()
    requested = list(slides) if selected is None else list(selected)
    if any(not nonempty(x) for x in requested):
        error("slides", "reader_selection_type", "检查范围必须使用非空稳定页面 ID。")
        requested = [x for x in requested if nonempty(x)]
    if len(requested) != len(set(requested)):
        error("slides", "reader_duplicate_selection", "检查范围包含重复页面。")
    for sid in requested:
        if sid not in slides:
            error("slides", "reader_unknown_selection", f"检查范围中的页面不存在：{sid}")
    chosen = set(requested)
    scope = plan.get("scope", {})
    partial = isinstance(scope, dict) and scope.get("kind") == "partial"
    entries = {entry["id"]: entry for entry in ledger["entries"]}
    coverage = plan.get("reader_coverage")
    if not isinstance(coverage, list):
        error("reader_coverage", "reader_coverage_required", "需要问题处置列表；无阅读问题时使用 []。")
        coverage = []
    mapped, checked, unchecked, notes = {}, [], [], []

    for index, item in enumerate(coverage):
        at = f"reader_coverage[{index}]"
        if not isinstance(item, dict):
            error(at, "reader_coverage_type", "每个处置项需要是对象。")
            continue
        qid = item.get("question_id")
        if not nonempty(qid) or qid not in entries:
            error(at + ".question_id", "reader_unknown_question", "问题 ID 不在当前阅读台账中。")
            continue
        if qid in mapped:
            error(at + ".question_id", "reader_duplicate_question", "同一问题使用一个处置项，可映射到多页。")
            continue
        mapped[qid] = item
        entry = entries[qid]
        placement = item.get("placement")
        if not isinstance(placement, str) or placement not in PLACEMENTS:
            error(at + ".placement", "reader_placement", "不支持的处置位置。")
            placement = ""
        slide_ids = texts(item.get("slide_ids"), at + ".slide_ids")
        points = texts(item.get("points"), at + ".points")
        evidence = texts(item.get("evidence"), at + ".evidence")
        limits = texts(item.get("limits"), at + ".limits")
        if not nonempty(item.get("reason")):
            error(at + ".reason", "reader_reason_required", "需要解释本次如何处理该问题。")
        for sid in slide_ids:
            if sid not in slides:
                error(at + ".slide_ids", "reader_unknown_slide", f"页面 ID 不存在：{sid}")
            elif slides[sid].get("role") in {"cover", "sources"}:
                error(at + ".slide_ids", "reader_structural_slide", "封面和图片来源页不能承担内容解释。")
        for aid in evidence:
            if aid not in assets:
                error(at + ".evidence", "reader_unknown_evidence", f"计划证据 ID 不存在：{aid}")
        if placement in {"slide", "notes", "appendix"}:
            if not slide_ids or not points:
                error(at, "reader_explanation_required", "此处置需要页面 ID 和具体回答／限制要点。")
        elif placement in {"omitted", "outside_scope"} and (slide_ids or points):
            error(at, "reader_inactive_mapping", "未纳入或范围外的项目不能同时声明页面与回答要点。")
        if placement == "outside_scope" and not partial:
            error(at, "reader_full_outside_scope", "完整汇报不能用 outside_scope 绕过问题处置。")
        status = item.get("answer_status")
        if not isinstance(status, str) or status not in ANSWER_LEVEL:
            error(at + ".answer_status", "reader_answer_status", "需要 verified、partial 或 unresolved。")
            status = ""
        elif status != entry["answer"]["status"]:
            code = "reader_answer_overclaim" if ANSWER_LEVEL[status] > ANSWER_LEVEL[entry["answer"]["status"]] else "reader_answer_stale"
            error(at + ".answer_status", code, "计划答案状态与当前台账不一致；请核实并同步台账／计划，不能静默升级或降级。")
        if (status in {"partial", "unresolved"} or entry["answer"]["limits"]) and not limits:
            error(at + ".limits", "reader_limits_required", "必须保留未解部分与已有答案的适用限制。")
        if placement in {"slide", "appendix"} and status in {"verified", "partial"} and not evidence:
            error(at + ".evidence", "reader_evidence_required", "可见的已核实／部分核实解释需要至少一条计划证据。")
        if not (partial and placement == "outside_scope"):
            if entry["importance"] == "essential" and placement != "slide":
                error(at + ".placement", "reader_essential_not_visible", "理解文章必需的问题应在正文幻灯片解释，不能只放备注或省略。")
            elif entry["focus"] in {"explicit", "sustained"} and placement not in {"slide", "appendix"}:
                error(at + ".placement", "reader_focus_not_visible", "明确／持续关注的问题需进入正文或有理由的附录。")
        if placement == "notes":
            notes.append(qid)
        if selected is not None and (not slide_ids or not set(slide_ids).issubset(chosen)):
            unchecked.append(qid)
        else:
            checked.append(qid)

    required = [q["id"] for q in ledger["entries"]
                if q["importance"] == "essential" or q["focus"] in {"explicit", "sustained"}]
    for qid in required:
        if qid not in mapped:
            error("reader_coverage", "reader_required_unmapped", f"必要理解／重点关注问题没有处置：{qid}")
    if notes:
        warnings.append({"code": "reader_notes_not_verified", "message": "备注内容未核验，且不计作观众可见解释。", "question_ids": notes})
    if selected is not None or partial:
        warnings.append({"code": "reader_partial_scope", "message": "局部检查或样张不代表整套汇报已经落实阅读问题。",
                         "unchecked_question_ids": unchecked})
    warnings.append(dict(SEMANTIC_WARNING))
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "paper_id": ledger["paper_id"], "ledger_revision": ledger["revision"],
            "required_question_ids": required, "checked_question_ids": checked,
            "unchecked_question_ids": unchecked, "notes_not_verified": notes,
            "checked_slide_ids": [sid for sid in slides if sid in chosen],
            "scope": "partial" if selected is not None or partial else "full_plan",
            "full_report_checked": False}


def prepare(ledger, digest):
    """Copy recorded priorities faithfully; never infer priorities from counts."""
    def current(entry):
        # Keep superseded answers in the ledger for audit, outside the content
        # handoff, so an earlier mistaken explanation is not reused in slides.
        return {**{k: v for k, v in entry.items() if k != "answer_history"},
                "has_answer_revisions": bool(entry["answer_history"])}

    focus_topics = {}
    for entry in ledger["entries"]:
        if entry["focus"] in {"explicit", "sustained"}:
            group = focus_topics.setdefault(entry["topic"], {"topic": entry["topic"], "questions": [],
                "related_question_ids": [q["id"] for q in ledger["entries"] if q["topic"] == entry["topic"]]})
            group["questions"].append({"question_id": entry["id"], "question": entry["question"],
                                       "focus": entry["focus"], "focus_reason": entry["focus_reason"],
                                       "occurrences": entry["occurrences"], "answer": entry["answer"]})
    return {"document_kind": "reader_bridge_preparation", "ok": True,
            "paper_id": ledger["paper_id"], "ledger_sha256": digest,
            "ledger_revision": ledger["revision"], "history": ledger["history"],
            "essential_questions": [current(q) for q in ledger["entries"] if q["importance"] == "essential"],
            "focus_topics": list(focus_topics.values()),
            "unresolved_questions": [current(q) for q in ledger["entries"] if q["answer"]["status"] != "verified"],
            "planning_reminders": [
                "保留已解决的必要问题，把回答与限制转化为观众可见解释。",
                "按记录的关注依据分配解释、证据和篇幅；提问次数不是权重分数。",
                "保持文章完整主线；没有提问不等于不重要，讲者已知不等于观众已知。",
                "points 应是成品可见的具体回答或限制，不是问题标题；不得把未解问题写成结论。",
            ], "warnings": [dict(SEMANTIC_WARNING)]}


def check_visible_points(plan, report, pptx, selected=None):
    """Append conservative text checks using stored presentation order, not names."""
    actual = inventory(pptx)
    report["pptx_sha256"] = actual["pptx_sha256"]
    report["pptx_inventory_issues"] = actual["issues"]
    report["visible_point_checks"] = []
    report["visible_limit_checks"] = []
    report["pending_question_ids"] = []
    report["full_report_checked"] = False
    if sha256(pptx) != actual["pptx_sha256"]:
        report["errors"].append({"code": "reader_pptx_changed", "message": "读取过程中 PPT 文件发生变化，哈希不能绑定本次检查。"})
    for issue in actual["issues"]:
        destination = "errors" if issue.get("severity") == "error" else "warnings"
        report[destination].append({"code": "reader_pptx_inventory_issue", "message": issue["message"], "issue": issue})
    slides = plan.get("slides", [])
    if len(slides) != actual["slide_count"] or len(slides) != len(actual["slides"]):
        report["errors"].append({"code": "reader_pptx_page_count", "message": "实际 PPT 页数与计划不一致，不能可靠映射解释要点。"})
        report["ok"] = False
        return
    actual_by_id = {slide["id"]: page for slide, page in zip(slides, actual["slides"])}
    chosen = set(actual_by_id) if selected is None else set(selected)
    compact = lambda value: re.sub(r"\s+", "", value)
    # PPTX does not contain the plan's permanent IDs. Page count, current order
    # and native visible titles are minimum mapping evidence, not a permanent
    # identity claim; repeated titles/content still require human review.
    for slide in slides:
        if slide["id"] not in chosen:
            continue
        actual_slide = actual_by_id[slide["id"]]
        native_text = compact("\n".join(t["text"] for t in actual_slide["texts"]))
        if actual_slide["hidden"] or compact(slide["title"]) not in native_text:
            report["errors"].append({"code": "reader_pptx_page_identity", "message": f"页面 {slide['id']} 对应位置未找到可见计划标题；实际页序／页面映射需要复核。"})
    for item in plan.get("reader_coverage", []):
        if item.get("placement") not in {"slide", "appendix"}:
            continue
        qid, ids = item["question_id"], item["slide_ids"]
        # A point may live on any one of a question's mapped pages. Checking a
        # subset cannot prove it missing or present over the entire mapping.
        if not set(ids).issubset(chosen):
            report["pending_question_ids"].append(qid)
            report["visible_point_checks"].append({"question_id": qid, "status": "not_checked", "reason": "mapping_outside_selected_slides"})
            continue
        for sid in ids:
            if actual_by_id[sid]["hidden"]:
                report["errors"].append({"code": "reader_hidden_explanation", "message": f"问题 {qid} 的解释页 {sid} 在 PPT 中被隐藏。"})
        texts = {sid: compact("\n".join(t["text"] for t in actual_by_id[sid]["texts"]))
                 for sid in ids if not actual_by_id[sid]["hidden"]}
        for field, name, label in (("points", "point", "回答要点"), ("limits", "limit", "必要限定")):
            # A limit can already occur inside a longer point; matching does
            # not require duplicating the same limitation in another textbox.
            for value in item[field]:
                matches = [sid for sid, text in texts.items() if compact(value) in text]
                report[f"visible_{name}_checks"].append({"question_id": qid, name: value,
                                                          "status": "text_found" if matches else "missing",
                                                          "matched_slide_ids": matches})
                if not matches:
                    report["errors"].append({"code": f"reader_visible_{name}_missing", "message": f"问题 {qid} 的可见{label}未出现在映射页面：{value}"})
    if report["pending_question_ids"]:
        report["warnings"].append({"code": "reader_visible_scope_pending", "message": "跨未选页面的问题没有进行完整文字核验；不能判为已落实。",
                                   "question_ids": report["pending_question_ids"]})
    report["warnings"].append({"code": "reader_native_text_only", "message": "只核对原生页面文字（忽略空白）；不读取备注或图片内文字，不验证遮挡、可读性、语义与证据。"})
    report["warnings"].append({"code": "reader_page_mapping_basis", "message": "页面映射依据当前页序、页数和可见标题；PPTX 未声明包含计划稳定 ID，重复标题／内容仍需人工核对。"})
    if any("visible_texts" in slide for slide in slides):
        from report_delivery import check_visible_contract
        complete_text = check_visible_contract(plan, pptx, selected)
        report["visible_contract_check"] = complete_text
        report["errors"].extend(complete_text["errors"])
        report["warnings"].extend(complete_text["warnings"])
    else:
        report["warnings"].append({"code": "reader_full_text_fonts_not_checked", "message": "旧计划无 visible_texts；未核对未映射正文与实际字号。"})
    report["ok"] = not report["errors"]
    report["visible_text_scope_complete"] = (selected is None and plan.get("scope", {}).get("kind", "full") != "partial"
                                             and not report["pending_question_ids"] and report["ok"])


def output_guard(out, inputs, overwrite):
    if out is None:
        return
    target = out.resolve()
    if target.name.lower() in {"state.json", "reader-insights.json", "report-plan.json"} or target.suffix.lower() in {".pptx", ".pptm"}:
        raise ValueError("输出不能使用阅读状态、台账、计划或 PPT 文件名。")
    for source in inputs:
        source = source.resolve()
        if target == source or (target.exists() and source.exists() and target.samefile(source)):
            raise ValueError("输出不能覆盖输入文件或阅读状态。")
    if target.exists():
        if not overwrite:
            raise ValueError("输出文件已存在；重生成报告时显式使用 --overwrite。")
        from report_plan import load_json
        previous = load_json(target)
        if not isinstance(previous, dict) or previous.get("document_kind") not in {"reader_bridge_preparation", "reader_bridge_check"}:
            raise ValueError("--overwrite 只能替换本工具生成的报告，不能覆盖源文件。")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    preparation = sub.add_parser("prepare", help="Copy essential questions, focus evidence and remaining gaps")
    checking = sub.add_parser("check", help="Check reader coverage and optionally actual PPT text")
    for command in (preparation, checking):
        command.add_argument("--ledger", required=True, type=Path)
        command.add_argument("--out", type=Path, required=command is preparation)
        command.add_argument("--overwrite", action="store_true")
    checking.add_argument("--plan", required=True, type=Path)
    checking.add_argument("--pptx", type=Path)
    checking.add_argument("--slides", nargs="+", help="Stable plan slide IDs; never implies complete deck verification")
    args = parser.parse_args(argv)
    try:
        ledger_path = args.ledger.expanduser().resolve()
        if ledger_path.is_dir():
            ledger_path /= FILENAME
        inputs = [ledger_path, ledger_path.parent / "state.json"]
        if args.command == "check":
            inputs.extend([args.plan, args.plan.parent / "state.json"])
            if args.pptx:
                inputs.append(args.pptx)
        output_guard(args.out, inputs, args.overwrite)
        digest = sha256(ledger_path)
        ledger = load_ledger(ledger_path)
        if sha256(ledger_path) != digest:
            raise ValueError("读取过程中台账发生变化，请重试。")
        if args.command == "prepare":
            report = prepare(ledger, digest)
        else:
            from report_plan import check_plan, load_json
            plan_digest = sha256(args.plan)
            plan = load_json(args.plan)
            if sha256(args.plan) != plan_digest:
                raise ValueError("读取过程中计划发生变化，请重试。")
            base = check_plan(plan, args.slides)
            report = check_reader_plan(plan, ledger, digest, args.slides)
            report["document_kind"] = "reader_bridge_check"
            report["plan_sha256"] = plan_digest
            report["ledger_sha256"] = digest
            report["pptx_sha256"] = None
            report["errors"] = base["errors"] + report["errors"]
            report["warnings"] = base["warnings"] + report["warnings"]
            report["ok"] = not report["errors"]
            if args.pptx and report["ok"]:
                check_visible_points(plan, report, args.pptx, args.slides)
            elif args.pptx:
                report["pptx_sha256"] = sha256(args.pptx)
                report["warnings"].append({"code": "reader_pptx_check_skipped", "message": "计划或台账结构未通过，未进行实际 PPT 文字核验。"})
            else:
                report["warnings"].append({"code": "reader_pptx_not_checked", "message": "未提供 PPT；当前只检查计划，不能声明成品已经落实。"})
        report["ledger_path"] = str(ledger_path)
        rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("w" if args.overwrite else "x", encoding="utf-8") as stream:
                stream.write(rendered)
        print(rendered, end="")
        return 0 if report["ok"] else 1
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"ok": False, "errors": [{"code": "reader_bridge_io_or_input", "message": str(exc)}]}, ensure_ascii=False, indent=2))
        return 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
