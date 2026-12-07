#!/usr/bin/env python3
"""Persist paper-reading progress independently of the selected reading mode.

The cache root defaults to ``./paper-reading-cache``. ``--session`` accepts a
session directory or its state.json. No network access or PDF parsing occurs.
Successful commands emit JSON containing ``session`` and the complete ``state``;
failures emit JSON to stderr and exit nonzero without replacing the state.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.parse import unquote, urlsplit, urlunsplit


MODES = ("standard", "brief", "detailed")
PREPARATION_STATUSES = ("not_started", "in_progress", "ready", "partial")
PATCH_FIELDS = {
    "outline", "cursor", "delivered_units", "overview_delivered",
    "brief_delivered", "detail_preparation", "corrections", "open_questions",
    "stage_notes", "legacy_notes",
}
MERGE_FIELDS = {"cursor", "detail_preparation", "stage_notes"}
STATE_FIELDS = PATCH_FIELDS | {
    "schema_version", "paper_id", "paper", "mode", "mode_history", "revision",
    "created_at", "updated_at",
}
LOCK_TIMEOUT_SECONDS = 5.0


class StateError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def require(condition: bool, message: str, code: str = "invalid_state") -> None:
    if not condition:
        raise StateError(code, message)


def nonempty_string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def split_url(value: str):
    try:
        parsed = urlsplit(value)
        # Accessing port also rejects invalid numeric ports early.
        parsed.port
        return parsed
    except ValueError as exc:
        raise StateError("invalid_source", f"Invalid source URL: {exc}") from exc


def normalize_doi(value: str | None) -> str | None:
    if value is None:
        return None
    doi = value.strip()
    if doi.lower().startswith("doi:"):
        doi = doi[4:].strip()
    if doi.lower().startswith(("https://", "http://")):
        parsed = split_url(doi)
        require(parsed.hostname is not None and parsed.hostname.lower() in
                {"doi.org", "dx.doi.org"}, "DOI URLs must use doi.org or dx.doi.org.", "invalid_source")
        doi = parsed.path.lstrip("/")
    doi = unquote(doi).lower()
    require(re.fullmatch(r"10\.\d{4,9}/\S+", doi) is not None,
            "DOI must be a DOI identifier or a doi.org URL.", "invalid_source")
    return doi


def identify_source(source: str, doi: str | None) -> tuple[str, dict]:
    source = source.strip()
    require(bool(source), "--source cannot be empty.", "invalid_source")
    normalized_doi = normalize_doi(doi)
    digest = None
    if re.match(r"^https?://", source, re.IGNORECASE):
        parsed = split_url(source)
        require(bool(parsed.hostname), "Source URL must have a hostname.", "invalid_source")
        userinfo, separator, hostport = parsed.netloc.rpartition("@")
        authority = (userinfo + separator if separator else "") + hostport.lower()
        source = urlunsplit((parsed.scheme.lower(), authority,
                            parsed.path or "/", parsed.query, ""))
    else:
        require(not re.match(r"^[a-z][a-z0-9+.-]*://", source, re.IGNORECASE),
                "Source must be a local source file or an HTTP(S) URL.", "invalid_source")
        source_path = Path(source).expanduser().resolve()
        require(source_path.is_file(),
                "Source must be an existing local source file.", "invalid_source")
        hasher = hashlib.sha256()
        with source_path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(block)
        digest = hasher.hexdigest()
        source = str(source_path)
    if normalized_doi:
        prefix, identity = "doi", normalized_doi
        identity_hash = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    elif digest:
        prefix, identity_hash = "file", digest
    else:
        prefix = "url"
        identity_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
    # Full hashes avoid relying on truncated-key collision assumptions.
    paper_id = f"{prefix}-{identity_hash}"
    return paper_id, {"title": None, "doi": normalized_doi, "source": source,
                      "source_sha256": digest}


def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON number: {value}")


def read_json(path: Path, code: str) -> object:
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            return json.load(stream, object_pairs_hook=reject_duplicate_keys,
                             parse_constant=reject_constant)
    except (UnicodeError, ValueError) as exc:
        raise StateError(code, f"Invalid JSON in {path}: {exc}") from exc
    except FileNotFoundError as exc:
        raise StateError(code, f"File does not exist: {path}") from exc


def validate_string_list(value: object, field: str) -> None:
    require(isinstance(value, list) and all(nonempty_string(item) for item in value),
            f"{field} must be a list of nonempty strings.")


def validate_state(state: object) -> None:
    require(isinstance(state, dict), "State must be a JSON object.")
    require(set(state) == STATE_FIELDS, "State has missing or unknown fields.")
    require(type(state["schema_version"]) is int and state["schema_version"] == 1,
            "Unsupported state schema_version.")
    require(nonempty_string(state["paper_id"]), "paper_id must be a nonempty string.")
    paper = state["paper"]
    require(isinstance(paper, dict) and set(paper) ==
            {"title", "doi", "source", "source_sha256"}, "paper has invalid fields.")
    require(paper["title"] is None or nonempty_string(paper["title"]),
            "paper.title must be null or a nonempty string.")
    require(paper["doi"] is None or nonempty_string(paper["doi"]),
            "paper.doi must be null or a nonempty string.")
    require(nonempty_string(paper["source"]), "paper.source must be a nonempty string.")
    require(paper["source_sha256"] is None or
            (isinstance(paper["source_sha256"], str) and
             re.fullmatch(r"[0-9a-f]{64}", paper["source_sha256"]) is not None),
            "paper.source_sha256 must be null or a lowercase SHA-256 hash.")
    require(state["mode"] is None or state["mode"] in MODES, "Invalid mode.")
    require(type(state["revision"]) is int and state["revision"] >= 0,
            "revision must be a nonnegative integer.")
    require(nonempty_string(state["created_at"]) and nonempty_string(state["updated_at"]),
            "Timestamps must be nonempty strings.")
    require(isinstance(state["mode_history"], list), "mode_history must be a list.")
    for entry in state["mode_history"]:
        require(isinstance(entry, dict) and set(entry) == {"from", "to", "at", "revision"},
                "Invalid mode_history entry.")
        require((entry["from"] is None or entry["from"] in MODES) and entry["to"] in MODES,
                "Invalid mode_history mode.")
        require(nonempty_string(entry["at"]) and type(entry["revision"]) is int and
                1 <= entry["revision"] <= state["revision"], "Invalid mode_history metadata.")
    require(isinstance(state["outline"], list), "outline must be a list.")
    seen_ids = set()
    for entry in state["outline"]:
        require(isinstance(entry, dict) and set(entry) == {"id", "title"} and
                nonempty_string(entry["id"]) and nonempty_string(entry["title"]),
                "Each outline item must have nonempty id and title strings.")
        require(entry["id"] not in seen_ids, "Outline ids must be unique.")
        seen_ids.add(entry["id"])
    cursor = state["cursor"]
    require(isinstance(cursor, dict) and set(cursor) == {"stage", "unit", "anchor"},
            "cursor must contain stage, unit and anchor.")
    require(all(item is None or nonempty_string(item) for item in cursor.values()),
            "Cursor values must be null or nonempty strings.")
    validate_string_list(state["delivered_units"], "delivered_units")
    require(type(state["overview_delivered"]) is bool and type(state["brief_delivered"]) is bool,
            "Delivery flags must be booleans.")
    preparation = state["detail_preparation"]
    require(isinstance(preparation, dict) and set(preparation) == {"status", "index", "gaps"},
            "detail_preparation must contain status, index and gaps.")
    require(preparation["status"] in PREPARATION_STATUSES and nonempty_string(preparation["index"]),
            "Invalid detail_preparation status or index.")
    validate_string_list(preparation["gaps"], "detail_preparation.gaps")
    for field in ("corrections", "open_questions"):
        require(isinstance(state[field], list) and
                all(nonempty_string(item) or isinstance(item, dict) for item in state[field]),
                f"{field} must be a list of nonempty strings or JSON objects.")
    require(isinstance(state["stage_notes"], dict) and
            all(nonempty_string(key) and nonempty_string(value)
                for key, value in state["stage_notes"].items()),
            "stage_notes must map nonempty stage strings to nonempty path strings.")
    validate_string_list(state["legacy_notes"], "legacy_notes")


def session_path(value: str | Path) -> Path:
    result = Path(value).expanduser().resolve()
    return result.parent if result.name == "state.json" else result


def load_state(session: Path) -> dict:
    state = read_json(session / "state.json", "invalid_state")
    validate_state(state)
    return state


@contextmanager
def exclusive_lock(session: Path):
    lock_path = session / ".state.lock"
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            descriptor = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError as exc:
            if time.monotonic() >= deadline:
                raise StateError("lock_timeout", f"Session is locked: {lock_path}. "
                                 "If a previous process crashed, verify it has stopped before removing the lock.") from exc
            time.sleep(0.05)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump({"pid": os.getpid(), "created_at": utc_now()}, stream)
        yield
    finally:
        lock_path.unlink(missing_ok=True)


def atomic_write_state(session: Path, state: dict) -> None:
    validate_state(state)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         prefix=".state-", suffix=".tmp", dir=session,
                                         delete=False) as stream:
            temporary_path = Path(stream.name)
            json.dump(state, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, session / "state.json")
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def output(session: Path, state: dict, **metadata: object) -> dict:
    return {"ok": True, "session": str(session), "state": state, **metadata}


def initialize(root: str | Path, source: str, doi: str | None = None,
               title: str | None = None) -> dict:
    require(title is None or nonempty_string(title), "Title cannot be empty.", "invalid_source")
    paper_id, paper = identify_source(source, doi)
    paper["title"] = title.strip() if title else None
    session = Path(root).expanduser().resolve() / paper_id
    session.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(session):
        if (session / "state.json").exists():
            state = load_state(session)
            require(state["paper_id"] == paper_id and state["paper"]["doi"] == paper["doi"],
                    "Existing session identity does not match this source.", "identity_mismatch")
            saved_hash = state["paper"]["source_sha256"]
            if saved_hash is not None and paper["source_sha256"] is not None:
                require(saved_hash == paper["source_sha256"],
                        "This DOI already has a session for a different local source version. "
                        "Use a separate --root for the new version; existing progress was preserved.",
                        "source_version_mismatch")
            for name in ("sources", "text", "figures", "evidence"):
                (session / name).mkdir(exist_ok=True)
            return output(session, state, created=False)
        timestamp = utc_now()
        state = {
            "schema_version": 1,
            "paper_id": paper_id,
            "paper": paper,
            "mode": None,
            "mode_history": [],
            "revision": 0,
            "created_at": timestamp,
            "updated_at": timestamp,
            "outline": [],
            "cursor": {"stage": None, "unit": None, "anchor": None},
            "delivered_units": [],
            "overview_delivered": False,
            "brief_delivered": False,
            "detail_preparation": {"status": "not_started", "index": "sources.md", "gaps": []},
            "corrections": [],
            "open_questions": [],
            "stage_notes": {},
            "legacy_notes": [],
        }
        for name in ("sources", "text", "figures", "evidence"):
            (session / name).mkdir(exist_ok=True)
        atomic_write_state(session, state)
        return output(session, state, created=True)


def assert_revision(state: dict, expected_revision: int) -> None:
    require(type(expected_revision) is int and expected_revision >= 0,
            "expected-revision must be a nonnegative integer.", "invalid_revision")
    require(state["revision"] == expected_revision,
            f"Expected revision {expected_revision}, but current revision is {state['revision']}. "
            "Read the latest state and reconcile your changes before retrying.", "revision_conflict")


def switch_mode(session_value: str | Path, mode: str, expected_revision: int) -> dict:
    require(mode in MODES, f"Mode must be one of: {', '.join(MODES)}.", "invalid_mode")
    session = session_path(session_value)
    with exclusive_lock(session):
        state = load_state(session)
        assert_revision(state, expected_revision)
        if state["mode"] == mode:
            return output(session, state, changed=False)
        previous_mode = state["mode"]
        state["mode"] = mode
        state["revision"] += 1
        state["updated_at"] = utc_now()
        state["mode_history"].append({"from": previous_mode, "to": mode,
                                      "at": state["updated_at"], "revision": state["revision"]})
        atomic_write_state(session, state)
        return output(session, state, changed=True)


def checkpoint(session_value: str | Path, patch: object, expected_revision: int) -> dict:
    require(isinstance(patch, dict), "Patch must be a JSON object.", "invalid_patch")
    unknown = set(patch) - PATCH_FIELDS
    require(not unknown, f"Patch contains forbidden or unknown fields: {', '.join(sorted(unknown))}.",
            "invalid_patch")
    session = session_path(session_value)
    with exclusive_lock(session):
        current = load_state(session)
        assert_revision(current, expected_revision)
        updated = copy.deepcopy(current)
        for field, value in patch.items():
            if field in MERGE_FIELDS:
                require(isinstance(value, dict), f"{field} patch must be a JSON object.", "invalid_patch")
                updated[field].update(copy.deepcopy(value))
            else:
                updated[field] = copy.deepcopy(value)
        try:
            validate_state(updated)
        except StateError as exc:
            raise StateError("invalid_patch", str(exc)) from exc
        if updated == current:
            return output(session, current, changed=False)
        updated["revision"] += 1
        updated["updated_at"] = utc_now()
        atomic_write_state(session, updated)
        return output(session, updated, changed=True)


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise StateError("invalid_arguments", message)


def create_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    init_parser = subparsers.add_parser("init", help="Create or reuse a paper session.")
    init_parser.add_argument("--root", default=str(Path.cwd() / "paper-reading-cache"),
                             help="Cache root; defaults to ./paper-reading-cache.")
    init_parser.add_argument("--source", required=True, help="Local source file path or HTTP(S) URL.")
    init_parser.add_argument("--doi")
    init_parser.add_argument("--title")
    show_parser = subparsers.add_parser("show", help="Read the current session.")
    show_parser.add_argument("--session", required=True)
    switch_parser = subparsers.add_parser("switch", help="Change mode without moving the reading cursor.")
    switch_parser.add_argument("--session", required=True)
    switch_parser.add_argument("--mode", choices=MODES, required=True)
    switch_parser.add_argument("--expected-revision", type=int, required=True)
    checkpoint_parser = subparsers.add_parser("checkpoint", help="Patch learning progress and evidence metadata.")
    checkpoint_parser.add_argument("--session", required=True)
    checkpoint_parser.add_argument("--patch", required=True, help="UTF-8 JSON patch file.")
    checkpoint_parser.add_argument("--expected-revision", type=int, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        arguments = create_parser().parse_args(argv)
        if arguments.command == "init":
            result = initialize(arguments.root, arguments.source, arguments.doi, arguments.title)
        elif arguments.command == "show":
            session = session_path(arguments.session)
            result = output(session, load_state(session))
        elif arguments.command == "switch":
            result = switch_mode(arguments.session, arguments.mode, arguments.expected_revision)
        else:
            patch = read_json(Path(arguments.patch), "invalid_patch")
            result = checkpoint(arguments.session, patch, arguments.expected_revision)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except (StateError, OSError) as exc:
        code = exc.code if isinstance(exc, StateError) else "io_error"
        print(json.dumps({"ok": False, "error": {"code": code, "message": str(exc)}},
                         ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
