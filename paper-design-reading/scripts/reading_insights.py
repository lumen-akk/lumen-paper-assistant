#!/usr/bin/env python3
"""Keep traceable reader questions without changing a paper's reading cursor.

The ledger lives beside state.json as reader-insights.json. Classification and
scientific verification remain the caller's responsibility: validation checks
record structure and recorded signals, not the truth of an answer or quotation.
Only standard-library modules and the sibling reading_state lock are used.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from reading_state import StateError, exclusive_lock, load_state, read_json, session_path


FILENAME = "reader-insights.json"
ENTRY_FIELDS = {
    "id", "topic", "stage_id", "question", "occurrences", "importance",
    "importance_reason", "focus", "focus_reason", "answer", "answer_history",
}
SIGNALS = ("question", "explicit_focus", "followup", "correction", "deemphasis")
DEFAULT_HISTORY = {
    "coverage": "partial",
    "basis": "Only traceable turns supplied to this ledger are recorded; earlier chat may be missing.",
    "last_turn_ref": None,
}
# Exact routine acknowledgements are excluded; substantive follow-ups containing
# these words still count. This deliberately is not a semantic interest detector.
ROUTINE_RESPONSES = {
    "继续", "继续吧", "请继续", "继续讲", "继续讲吧", "接着讲", "下一步", "下一页",
    "好的", "好", "嗯", "嗯嗯", "谢谢", "谢谢你", "知道了", "明白了", "了解了",
    "收到", "可以", "行", "ok", "okay", "yes", "thanks", "thankyou", "continue",
    "pleasecontinue", "gotit", "understood", "ack", "next",
}


class InsightsError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def require(condition: bool, message: str, code: str = "invalid_ledger") -> None:
    if not condition:
        raise InsightsError(code, message)


def nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def fields(value: object, expected: set[str], name: str) -> None:
    require(isinstance(value, dict) and set(value) == expected,
            f"{name} has missing or unknown fields.")


def validate_history(history: object) -> None:
    fields(history, {"coverage", "basis", "last_turn_ref"}, "history")
    require(history["coverage"] in ("complete", "partial", "none"), "Invalid history.coverage.")
    require(nonempty(history["basis"]), "history.basis must explain the available chat coverage.")
    require(history["last_turn_ref"] is None or nonempty(history["last_turn_ref"]),
            "history.last_turn_ref must be null or a nonempty reference.")


def validate_answer(answer: object) -> None:
    fields(answer, {"status", "explanation", "evidence", "limits"}, "answer")
    require(answer["status"] in ("verified", "partial", "unresolved"), "Invalid answer.status.")
    require(isinstance(answer["explanation"], str), "answer.explanation must be a string.")
    require(isinstance(answer["evidence"], list), "answer.evidence must be a list.")
    for item in answer["evidence"]:
        fields(item, {"source", "locator"}, "answer.evidence item")
        require(nonempty(item["source"]) and nonempty(item["locator"]),
                "Evidence must name a source and a precise locator.")
    require(isinstance(answer["limits"], list) and all(nonempty(x) for x in answer["limits"]),
            "answer.limits must be a list of nonempty strings.")
    if answer["status"] == "verified":
        require(nonempty(answer["explanation"]) and bool(answer["evidence"]),
                "A verified answer requires an explanation and evidence.")
    elif answer["status"] == "partial":
        require(nonempty(answer["explanation"]) and bool(answer["limits"]),
                "A partial answer requires an explanation and unresolved limits.")
    else:
        require(bool(answer["limits"]), "An unresolved answer must retain its unresolved limits.")


def interest_event(occurrence: dict) -> bool:
    compact = re.sub(r"[\W_]+", "", occurrence["text"], flags=re.UNICODE).casefold()
    return (occurrence["signal"] in {"question", "followup"}
            and compact not in ROUTINE_RESPONSES)


def question_key(entry: dict) -> tuple[str, str]:
    return tuple(" ".join(entry[name].split()) for name in ("topic", "question"))


def validate_entry(entry: object, revision: int) -> None:
    fields(entry, ENTRY_FIELDS, "entry")
    for key in ("id", "topic", "question", "importance_reason", "focus_reason"):
        require(nonempty(entry[key]), f"entry.{key} must be a nonempty string.")
    require(entry["stage_id"] is None or nonempty(entry["stage_id"]),
            "entry.stage_id must be null or a nonempty string.")
    require(entry["importance"] in ("essential", "helpful", "peripheral"), "Invalid importance.")
    require(entry["focus"] in ("explicit", "sustained", "incidental", "deemphasized"), "Invalid focus.")
    require(isinstance(entry["occurrences"], list) and bool(entry["occurrences"]),
            "Each question requires at least one traceable occurrence.")
    refs = set()
    for occurrence in entry["occurrences"]:
        fields(occurrence, {"ref", "signal", "text"}, "occurrence")
        require(nonempty(occurrence["ref"]) and nonempty(occurrence["text"]),
                "Occurrences require a reference and faithful text.")
        require(occurrence["signal"] in SIGNALS, "Invalid occurrence.signal.")
        require(occurrence["ref"] not in refs, "Occurrence references must be unique within an entry.")
        refs.add(occurrence["ref"])
    signals = {item["signal"] for item in entry["occurrences"]}
    if entry["focus"] == "explicit":
        require("explicit_focus" in signals, "Explicit focus requires an explicit_focus occurrence.")
    elif entry["focus"] == "deemphasized":
        require("deemphasis" in signals, "Deemphasized focus requires a deemphasis occurrence.")
    validate_answer(entry["answer"])
    require(isinstance(entry["answer_history"], list), "answer_history must be a list.")
    previous_revision = -1
    for old in entry["answer_history"]:
        fields(old, {"revision", "answer"}, "answer_history item")
        require(type(old["revision"]) is int and previous_revision < old["revision"] < revision,
                "Answer-history revisions must increase and precede the current ledger revision.")
        previous_revision = old["revision"]
        validate_answer(old["answer"])


def validate_ledger(ledger: object) -> None:
    """Raise ValueError for an invalid ledger; do not mutate the input."""
    fields(ledger, {"schema_version", "paper_id", "revision", "history", "entries"}, "ledger")
    require(type(ledger["schema_version"]) is int and ledger["schema_version"] == 1,
            "Unsupported ledger schema_version.")
    require(nonempty(ledger["paper_id"]), "paper_id must be a nonempty string.")
    require(type(ledger["revision"]) is int and ledger["revision"] >= 0,
            "revision must be a nonnegative integer.")
    validate_history(ledger["history"])
    require(isinstance(ledger["entries"], list), "entries must be a list.")
    ids, questions = set(), set()
    occurrences_by_ref, topic_events = {}, {}
    for entry in ledger["entries"]:
        validate_entry(entry, ledger["revision"])
        require(entry["id"] not in ids, "Entry IDs must be unique.")
        require(question_key(entry) not in questions, "The same topic/question must reuse its stable entry ID.")
        ids.add(entry["id"])
        questions.add(question_key(entry))
        topic = question_key(entry)[0]
        topic_events.setdefault(topic, set())
        for occurrence in entry["occurrences"]:
            ref = occurrence["ref"]
            require(ref not in occurrences_by_ref or occurrences_by_ref[ref] == occurrence,
                    "An occurrence ref has conflicting signal/text across entries; "
                    "use precise subquestion anchors within a multi-question turn.")
            occurrences_by_ref[ref] = occurrence
            if interest_event(occurrence):
                topic_events[topic].add(ref)
    for entry in ledger["entries"]:
        if entry["focus"] == "sustained":
            require(len(topic_events[question_key(entry)[0]]) >= 2,
                    "Sustained focus requires two distinct substantive question/followup events "
                    "within the same topic, possibly across different questions.")


def load_ledger(path: str | Path) -> dict:
    """Read and validate a ledger file (or a session directory)."""
    path = Path(path).expanduser().resolve()
    if path.is_dir():
        path /= FILENAME
    try:
        ledger = read_json(path, "invalid_ledger")
    except StateError as exc:
        raise InsightsError(exc.code, str(exc)) from exc
    validate_ledger(ledger)
    return ledger


def session_ledger(session: Path) -> dict:
    state = load_state(session)
    ledger = load_ledger(session / FILENAME)
    require(ledger["paper_id"] == state["paper_id"],
            "Ledger paper_id does not match this session's state.json.", "identity_mismatch")
    return ledger


def atomic_write(session: Path, ledger: dict) -> None:
    validate_ledger(ledger)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         prefix=".reader-insights-", suffix=".tmp", dir=session,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(ledger, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, session / FILENAME)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def summary(session: Path, ledger: dict, **metadata: object) -> dict:
    return {"ok": True, "session": str(session), "paper_id": ledger["paper_id"],
            "revision": ledger["revision"], "entry_count": len(ledger["entries"]), **metadata}


def initialize(session_value: str | Path, history: dict | None = None) -> dict:
    session = session_path(session_value)
    with exclusive_lock(session):
        if (session / FILENAME).exists():
            return summary(session, session_ledger(session), created=False)
        state = load_state(session)
        ledger = {"schema_version": 1, "paper_id": state["paper_id"], "revision": 0,
                  "history": copy.deepcopy(DEFAULT_HISTORY if history is None else history), "entries": []}
        atomic_write(session, ledger)
        return summary(session, ledger, created=True)


def show(session_value: str | Path, topic: str | None = None, stage: str | None = None) -> dict:
    session = session_path(session_value)
    with exclusive_lock(session):
        ledger = session_ledger(session)
    total = len(ledger["entries"])
    if topic is not None:
        require(nonempty(topic), "--topic cannot be empty.", "invalid_arguments")
        ledger["entries"] = [x for x in ledger["entries"] if x["topic"] == topic]
    if stage is not None:
        require(nonempty(stage), "--stage cannot be empty.", "invalid_arguments")
        ledger["entries"] = [x for x in ledger["entries"] if x["stage_id"] == stage]
    return {"ok": True, "session": str(session), "ledger": ledger,
            "filtered": topic is not None or stage is not None, "total_entry_count": total}


def upsert(session_value: str | Path, patch: object, expected_revision: int) -> dict:
    require(isinstance(patch, dict) and "entries" in patch and set(patch) <= {"entries", "history"},
            "Patch requires entries and optionally history; no other fields are writable.", "invalid_patch")
    require(isinstance(patch["entries"], list), "Patch entries must be a list.", "invalid_patch")
    require(type(expected_revision) is int and expected_revision >= 0,
            "expected-revision must be a nonnegative integer.", "invalid_revision")
    session = session_path(session_value)
    with exclusive_lock(session):
        current = session_ledger(session)
        require(current["revision"] == expected_revision,
                f"Expected ledger revision {expected_revision}, but current revision is {current['revision']}. "
                "Read the latest ledger and reconcile before retrying.", "revision_conflict")
        updated = copy.deepcopy(current)
        by_id = {x["id"]: x for x in updated["entries"]}
        touched = []
        for incoming in patch["entries"]:
            require(isinstance(incoming, dict) and ENTRY_FIELDS - {"answer_history"} <= set(incoming)
                    and set(incoming) <= ENTRY_FIELDS, "Patch entry has missing or unknown fields.", "invalid_patch")
            require(nonempty(incoming["id"]) and incoming["id"] not in touched,
                    "Each patch entry needs a unique nonempty ID.", "invalid_patch")
            candidate = copy.deepcopy(incoming)
            old = by_id.get(candidate["id"])
            saved_history = [] if old is None else old["answer_history"]
            require("answer_history" not in candidate or candidate["answer_history"] == saved_history,
                    "answer_history is tool-managed and cannot be replaced.", "invalid_patch")
            candidate["answer_history"] = copy.deepcopy(saved_history)
            if old is not None:
                require(candidate["topic"] == old["topic"] and candidate["question"] == old["question"],
                        "An existing ID must retain its topic/question; record corrections as occurrences.",
                        "identity_conflict")
                require(isinstance(candidate["occurrences"], list), "occurrences must be a list.", "invalid_patch")
                occurrences = {x["ref"]: copy.deepcopy(x) for x in old["occurrences"]}
                for occurrence in candidate["occurrences"]:
                    fields(occurrence, {"ref", "signal", "text"}, "occurrence")
                    require(nonempty(occurrence["ref"]), "Occurrence ref must be nonempty.")
                    require(occurrence["ref"] not in occurrences or occurrences[occurrence["ref"]] == occurrence,
                            "An occurrence ref has conflicting signal/text; use a new ref for a later correction.",
                            "occurrence_conflict")
                    occurrences[occurrence["ref"]] = copy.deepcopy(occurrence)
                candidate["occurrences"] = list(occurrences.values())
                if candidate["answer"] != old["answer"]:
                    candidate["answer_history"].append({"revision": current["revision"],
                                                        "answer": copy.deepcopy(old["answer"])})
                updated["entries"][updated["entries"].index(old)] = candidate
            else:
                updated["entries"].append(candidate)
            by_id[candidate["id"]] = candidate
            touched.append(candidate["id"])
        if "history" in patch:
            updated["history"] = copy.deepcopy(patch["history"])
        changed = updated != current
        if changed:
            updated["revision"] += 1
        validate_ledger(updated)
        if changed:
            atomic_write(session, updated)
        return summary(session, updated, changed=changed, entry_ids=touched)


class JsonParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise InsightsError("invalid_arguments", message)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        parser = JsonParser(description=__doc__)
        commands = parser.add_subparsers(dest="command", required=True)
        init_parser = commands.add_parser("init", help="Create or resume the question ledger.")
        init_parser.add_argument("--session", required=True)
        init_parser.add_argument("--history", help="Optional UTF-8 JSON coverage object file, used only on creation.")
        show_parser = commands.add_parser("show", help="Read all or selected questions without modifying state.")
        show_parser.add_argument("--session", required=True)
        show_parser.add_argument("--topic", help="Exact topic filter.")
        show_parser.add_argument("--stage", help="Exact stage_id filter.")
        update_parser = commands.add_parser("upsert", help="Merge question records at a known ledger revision.")
        update_parser.add_argument("--session", required=True)
        update_parser.add_argument("--patch", required=True, help="UTF-8 JSON patch file.")
        update_parser.add_argument("--expected-revision", required=True, type=int)
        args = parser.parse_args(argv)
        if args.command == "init":
            history = read_json(Path(args.history), "invalid_history") if args.history else None
            result = initialize(args.session, history)
        elif args.command == "show":
            result = show(args.session, args.topic, args.stage)
        else:
            result = upsert(args.session, read_json(Path(args.patch), "invalid_patch"), args.expected_revision)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except (ValueError, StateError, OSError) as exc:
        code = getattr(exc, "code", "io_error" if isinstance(exc, OSError) else "invalid_ledger")
        print(json.dumps({"ok": False, "error": {"code": code, "message": str(exc)}},
                         ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
