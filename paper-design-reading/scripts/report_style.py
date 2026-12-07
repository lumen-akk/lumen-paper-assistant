#!/usr/bin/env python3
"""Select optional PPT styles and freeze portable, immutable project snapshots.

Only JSON and UTF-8 text are read; a style never executes code. Module deletion
does not invalidate an existing snapshot. Scientific/content rules live outside
this tool and cannot be replaced by a style.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re
import sys


BASE_ID = "base"
BASE_VERSION = "1.0.0"
ID_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?\Z")
HASH_RE = re.compile(r"[0-9a-f]{64}\Z")


class StyleError(ValueError):
    pass


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _require(condition, message):
    if not condition:
        raise StyleError(message)


def _reject_constant(value):
    raise StyleError("JSON 不能包含非有限数值：" + value)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, f"JSON 出现重复键：{key}")
        result[key] = value
    return result


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"),
                          parse_constant=_reject_constant, object_pairs_hook=_unique_keys)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise StyleError(f"无法读取 JSON {path}: {exc}") from exc


def _schema(value, label):
    _require(isinstance(value, dict), label + " 必须是对象。")
    _require(type(value.get("schema_version")) is int and value["schema_version"] == 1,
             label + " 仅支持 schema_version: 1。")


def _identifier(value):
    return isinstance(value, str) and bool(ID_RE.fullmatch(value))


def _version(value):
    return isinstance(value, str) and bool(VERSION_RE.fullmatch(value))


def _inside(path, parent):
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _relative_instruction(value):
    _require(_text(value), "instructions_file 需要相对文本路径。")
    win = PureWindowsPath(value)
    parts = value.replace("\\", "/").split("/")
    _require(not Path(value).is_absolute() and not win.is_absolute() and not win.drive
             and all(p not in ("", ".", "..") and ":" not in p
                     and not any(ord(c) < 32 for c in p) for p in parts),
             "instructions_file 必须位于独立版式目录内，不能跨目录。")
    return Path(*parts)


def validate_design(design):
    """Mirror the basic public report_plan design contract without importing it."""
    def number(value, zero=False):
        try:
            return (isinstance(value, (int, float)) and not isinstance(value, bool)
                    and math.isfinite(value) and (value >= 0 if zero else value > 0))
        except OverflowError:
            return False

    _require(isinstance(design, dict), "design 需要对象。")
    canvas = design.get("canvas")
    _require(isinstance(canvas, dict), "design.canvas 需要对象。")
    _require(all(number(canvas.get(k)) for k in ("width", "height")),
             "design.canvas 的 width、height 需要有限正数。")
    _require(all(number(design.get(k), True) for k in ("margin", "gap")),
             "design.margin、gap 需要有限非负数。")
    edge = min(canvas["width"], canvas["height"])
    _require(2 * design["margin"] < edge and design["gap"] < edge - 2 * design["margin"],
             "design 的页边距或间距占满了可用画布。")
    _require(_text(design.get("font_family")), "design.font_family 需要非空文本。")
    colors = design.get("colors")
    _require(isinstance(colors, dict), "design.colors 需要对象。")
    _require(all(isinstance(colors.get(k), str) and
                 re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", colors[k])
                 for k in ("ink", "accent", "muted")), "design.colors 色值无效。")
    roles = design.get("text_roles")
    _require(isinstance(roles, dict), "design.text_roles 需要对象。")
    for name in set(roles) | {"chapter", "topic", "body", "caption"}:
        role = roles.get(name)
        _require(isinstance(role, dict) and all(number(role.get(k)) for k in ("size", "leading")),
                 f"design.text_roles.{name} 需要正数 size、leading。")
    hierarchy = design.get("title_hierarchy")
    primary = "chapter"
    if "title_hierarchy" in design:
        _require(isinstance(hierarchy, dict) and set(hierarchy) == {"primary", "basis"},
                 "title_hierarchy 只允许 primary 与 basis。")
        primary = hierarchy.get("primary")
        _require(primary in ("chapter", "topic") and _text(hierarchy.get("basis")),
                 "title_hierarchy 需要有效主角色与非空依据。")
    secondary = "topic" if primary == "chapter" else "chapter"
    _require(roles[primary]["size"] > roles[secondary]["size"],
             "声明的主标题字号必须大于另一标题角色。")


def validate_manifest(manifest, expected_id=None):
    _schema(manifest, "style.json")
    identifier = manifest.get("id")
    _require(_identifier(identifier) and identifier not in (BASE_ID, "auto"), "版式 id 无效或保留。")
    if expected_id is not None:
        _require(identifier == expected_id, "manifest id 与版式目录不一致。")
    _require(_version(manifest.get("version")), "版式 version 需要 x.y.z 版本字符串。")
    _require(_text(manifest.get("name")), "版式 name 需要非空文本。")
    scope = manifest.get("scope")
    _require(isinstance(scope, list) and "report" in scope and all(_text(x) for x in scope),
             "版式 scope 必须包含 report。")
    validate_design(manifest.get("design"))
    _relative_instruction(manifest.get("instructions_file"))
    _require(isinstance(manifest.get("sources"), list), "版式 sources 需要列表。")
    _require(all(isinstance(x, dict) or _text(x) for x in manifest["sources"]),
             "版式 sources 的每项需要来源对象或非空文本。")
    return manifest


def load_registry(root):
    registry = read_json(Path(root) / "references/ppt-styles/registry.json")
    _schema(registry, "registry.json")
    _require(_identifier(registry.get("default")) and registry["default"] != "auto",
             "registry.default 需要版式 id 或 base。")
    disabled = registry.get("disabled")
    _require(isinstance(disabled, list) and all(_identifier(x) and x not in (BASE_ID, "auto")
                                             for x in disabled),
             "registry.disabled 需要独立版式 id 列表。")
    _require(len(disabled) == len(set(disabled)), "registry.disabled 有重复 id。")
    return registry


def load_module(root, identifier):
    _require(_identifier(identifier) and identifier not in (BASE_ID, "auto"), "无效版式 id。")
    styles = (Path(root) / "references/ppt-styles").resolve()
    folder = styles / identifier
    _require(_inside(folder, styles), "版式目录不能跳出 ppt-styles。")
    manifest_path = folder / "style.json"
    _require(_inside(manifest_path, folder), "style.json 不能跳出版式目录。")
    manifest = validate_manifest(read_json(manifest_path), identifier)
    instruction_path = folder / _relative_instruction(manifest["instructions_file"])
    _require(_inside(instruction_path, folder), "说明文件不能跳出版式目录。")
    try:
        instructions = instruction_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise StyleError(f"无法读取版式说明 {instruction_path}: {exc}") from exc
    _require(_text(instructions), "版式说明不能为空。")
    return manifest, instructions


def module_digest(manifest, instructions):
    payload = json.dumps({"manifest": manifest, "instructions": instructions},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def select_style(root, selection):
    warnings = []
    if selection == BASE_ID:
        return None, "", warnings
    _require(selection == "auto" or _identifier(selection), "--style 需要 auto、base 或安全版式 id。")
    try:
        registry = load_registry(root)
        identifier = registry["default"] if selection == "auto" else selection
        if identifier == BASE_ID:
            return None, "", warnings
        _require(identifier not in registry["disabled"], f"版式 {identifier} 已禁用。")
        manifest, instructions = load_module(root, identifier)
        return manifest, instructions, warnings
    except (StyleError, OSError, RuntimeError) as exc:
        if selection != "auto":
            raise
        warnings.append({"code": "default_style_fallback", "message": f"默认版式不可用，退回 base；未改选其它版式。原因：{exc}"})
        return None, "", warnings


def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def skill_provenance(root):
    """Record the entry file only, not a purported hash of the complete skill."""
    info = {"name": "paper-design-reading", "version": "unknown",
            "entry_file": "SKILL.md", "entry_sha256": None}
    warning = {"code": "skill_version_unknown", "message": "未能识别 SKILL.md 的 metadata.version；已记录 unknown，不能据此推断历史发布版本。"}
    try:
        data = (Path(root) / "SKILL.md").read_bytes()
        info["entry_sha256"] = hashlib.sha256(data).hexdigest()
        lines = data.decode("utf-8-sig").splitlines()
        if not lines or lines[0].strip() != "---":
            return info, [warning]
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is None:
            return info, [warning]
        header = lines[1:end]
        starts = [i for i, line in enumerate(header) if line == "metadata:"]
        if len(starts) != 1:
            return info, [warning]
        values = []
        version_lines = 0
        for line in header[starts[0] + 1:]:
            if line and not line[0].isspace():
                break
            if re.match(r"[ \t]+version:", line):
                version_lines += 1
            match = re.fullmatch(r"[ \t]+version:[ \t]*([\"']?)([0-9]+\.[0-9]+(?:\.[0-9]+)?)\1[ \t]*", line)
            if match:
                values.append(match.group(2))
        if len(values) != 1 or version_lines != 1:
            return info, [warning]
        info["version"] = values[0]
        return info, []
    except (OSError, UnicodeError):
        return info, [warning]


def freeze(root, selection, out):
    original_out = Path(out)
    _require(not original_out.exists() and not original_out.is_symlink(),
             "快照已存在，禁止覆盖；续作使用旧快照，切换版式请使用新路径。")
    root, out = Path(root).resolve(), original_out.resolve()
    _require(not _inside(out, root), "快照必须写入论文项目，不能写入 skill 目录或其链接别名。")
    _require(not out.exists(), "快照已存在，禁止覆盖；续作使用旧快照，切换版式请使用新路径。")
    manifest, instructions, warnings = select_style(root, selection)
    skill, provenance_warnings = skill_provenance(root)
    snapshot = {"schema_version": 1,
                "id": manifest["id"] if manifest else BASE_ID,
                "version": manifest["version"] if manifest else BASE_VERSION,
                "name": manifest["name"] if manifest else "通用基础版式",
                "manifest": manifest, "instructions": instructions,
                "module_sha256": module_digest(manifest, instructions),
                "selection": selection,
                "selection_warnings": warnings,
                "skill": skill,
                "provenance_warnings": provenance_warnings,
                "created_at": datetime.now(timezone.utc).isoformat()}
    serialized = json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(serialized)
    except OSError as exc:
        raise StyleError(f"无法新建快照（禁止覆盖）{out}: {exc}") from exc
    return {"ok": True, "warnings": warnings + provenance_warnings, "lock_path": str(out),
            "lock_sha256": file_digest(out), "style": binding(snapshot, out)}


def binding(snapshot, path):
    return {"id": snapshot["id"], "version": snapshot["version"],
            "lock_path": str(Path(path).resolve()), "lock_sha256": file_digest(path)}


def load_snapshot(path):
    snapshot = read_json(path)
    _schema(snapshot, "style-lock")
    identifier, version = snapshot.get("id"), snapshot.get("version")
    _require(_identifier(identifier) and identifier != "auto", "快照 id 无效。")
    _require(_version(version), "快照 version 无效。")
    _require(_text(snapshot.get("name")), "快照 name 无效。")
    _require("manifest" in snapshot, "快照缺少 manifest。")
    manifest, instructions = snapshot["manifest"], snapshot.get("instructions")
    _require(isinstance(instructions, str), "快照 instructions 需要文本。")
    if identifier == BASE_ID:
        _require(manifest is None and instructions == "" and version == BASE_VERSION,
                 "base 快照不得包含独立版式内容。")
    else:
        validate_manifest(manifest, identifier)
        _require(version == manifest["version"] and snapshot["name"] == manifest["name"],
                 "快照外层信息与 manifest 不一致。")
        _require(_text(instructions), "独立版式快照需要完整说明。")
    _require(snapshot.get("module_sha256") == module_digest(manifest, instructions),
             "快照内容摘要不符；内容可能被修改。")
    _require(snapshot.get("selection") in ("auto", identifier), "快照 selection 与 id 不一致。")
    for field in ("selection_warnings", "provenance_warnings"):
        warnings = snapshot.get(field, [])
        _require(isinstance(warnings, list) and all(
            isinstance(item, dict) and _text(item.get("code")) and _text(item.get("message"))
            for item in warnings), f"快照 {field} 格式无效。")
    skill = snapshot.get("skill")
    _require(isinstance(skill, dict) and _text(skill.get("name"))
             and skill.get("entry_file") == "SKILL.md", "快照缺少 skill 入口来源信息。")
    _require(isinstance(skill.get("version"), str) and
             (skill["version"] == "unknown" or re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", skill["version"])),
             "快照 skill.version 无效。")
    entry_hash = skill.get("entry_sha256")
    _require(entry_hash is None or (isinstance(entry_hash, str) and HASH_RE.fullmatch(entry_hash)),
             "快照 skill.entry_sha256 无效。")
    _require(_text(snapshot.get("created_at")), "快照缺少 created_at。")
    return snapshot


def _issue(message, path="style", code="style_binding"):
    return {"path": path, "code": code, "message": str(message)}


def _binding_path(style, plan_path):
    _require(_text(style.get("lock_path")), "style.lock_path 需要快照路径。")
    path = Path(style["lock_path"])
    return (path if path.is_absolute() else Path(plan_path).resolve().parent / path).resolve()


def check_binding(plan, plan_path):
    """Check only an opt-in style binding, without consulting live style files."""
    result = {"ok": True, "errors": [], "warnings": []}
    if not isinstance(plan, dict):
        return {"ok": False, "errors": [_issue("计划需要是对象。")], "warnings": []}
    if "style" not in plan:
        return result
    try:
        style = plan["style"]
        _require(isinstance(style, dict), "plan.style 需要绑定对象。")
        _require(_identifier(style.get("id")) and style["id"] != "auto", "style.id 无效。")
        _require(_version(style.get("version")), "style.version 无效。")
        expected_hash = style.get("lock_sha256")
        _require(isinstance(expected_hash, str) and HASH_RE.fullmatch(expected_hash),
                 "style.lock_sha256 需要小写 SHA-256。")
        path = _binding_path(style, plan_path)
        _require(file_digest(path) == expected_hash, "快照文件 hash 与计划绑定不一致。")
        snapshot = load_snapshot(path)
        _require(style["id"] == snapshot["id"] and style["version"] == snapshot["version"],
                 "计划的版式 id/version 与快照不一致，不能串用其它版式。")
        adjustments = style.get("adjustments")
        if adjustments is not None:
            _require(isinstance(adjustments, list) and all(_text(x) for x in adjustments),
                     "style.adjustments 需要非空说明组成的文本列表。")
        if snapshot["manifest"] is not None and plan.get("design") != snapshot["manifest"]["design"]:
            _require(isinstance(adjustments, list) and bool(adjustments),
                     "计划 design 与冻结版式不同；请在 style.adjustments 记录非空调整说明。")
    except (StyleError, OSError, ValueError) as exc:
        result["ok"] = False
        result["errors"].append(_issue(exc))
    return result


def verify(lock, plan_path=None):
    lock = Path(lock).resolve()
    snapshot = load_snapshot(lock)
    result = {"ok": True, "errors": [], "warnings": list(snapshot.get("selection_warnings", [])) +
              list(snapshot.get("provenance_warnings", [])),
              "lock_path": str(lock), "lock_sha256": file_digest(lock),
              "style": binding(snapshot, lock)}
    if plan_path is not None:
        plan = read_json(plan_path)
        checked = check_binding(plan, plan_path)
        result["ok"] = checked["ok"]
        result["errors"].extend(checked["errors"])
        result["warnings"].extend(checked["warnings"])
        if checked["ok"]:
            try:
                _require(isinstance(plan.get("style"), dict), "--plan 必须明确绑定此次 --lock。")
                _require(_binding_path(plan["style"], plan_path) == lock,
                         "--plan 指向的不是此次 --lock 文件。")
            except StyleError as exc:
                result["ok"] = False
                result["errors"].append(_issue(exc))
    return result


def list_styles(root):
    warnings, registry = [], None
    try:
        registry = load_registry(root)
    except StyleError as exc:
        warnings.append({"code": "registry_unavailable", "message": str(exc)})
    styles = [{"id": BASE_ID, "name": "通用基础版式", "version": BASE_VERSION, "available": True}]
    folder = Path(root) / "references/ppt-styles"
    if folder.is_dir():
        for item in sorted(folder.iterdir()):
            if not item.is_dir():
                continue
            entry = {"id": item.name, "available": False}
            try:
                manifest, _ = load_module(root, item.name)
                entry.update({"name": manifest["name"], "version": manifest["version"],
                              "disabled": registry is not None and item.name in registry["disabled"],
                              "available": registry is not None and item.name not in registry["disabled"]})
            except StyleError as exc:
                entry["error"] = str(exc)
            styles.append(entry)
    manifest, _, selection_warnings = select_style(root, "auto")
    warnings.extend(selection_warnings)
    return {"ok": True, "configured_default": registry["default"] if registry else None,
            "effective_default": manifest["id"] if manifest else BASE_ID,
            "styles": styles, "warnings": warnings}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="skill 根目录")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="列出可用、禁用和无效版式")
    freezing = commands.add_parser("freeze", help="在论文项目新建不可覆盖的自包含快照")
    freezing.add_argument("--style", default="auto")
    freezing.add_argument("--out", required=True, type=Path)
    checking = commands.add_parser("verify", help="核验旧快照，无需保留原模块")
    checking.add_argument("--lock", required=True, type=Path)
    checking.add_argument("--plan", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            result = list_styles(args.root)
        elif args.command == "freeze":
            result = freeze(args.root, args.style, args.out)
        else:
            result = verify(args.lock, args.plan)
    except (StyleError, OSError, ValueError) as exc:
        result = {"ok": False, "errors": [_issue(exc)], "warnings": []}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
