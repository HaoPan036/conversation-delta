"""Follow one question across assistants using explicitly linked evidence."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time


APP_ID = int.from_bytes(b"CDL1", "big")
IDENTIFIER = re.compile(r"\w[\w.-]*")
UTC_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
FIELDS = {"session", "id", "question", "at", "role", "kind", "text"}
POSITIONS = ("decision", "correction", "withdrawal")


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def parse_event(line):
    try:
        event = json.loads(line.decode("utf-8"), object_pairs_hook=unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("invalid UTF-8 JSON") from error
    return validate_event(event)


def validate_event(event):
    if not isinstance(event, dict) or not FIELDS <= event.keys():
        raise ValueError("expected an event with session, id, question, at, role, kind and text")
    role, kind = event["role"], event["kind"]
    if role not in ("user", "assistant") or kind not in (*POSITIONS, "question", "proposal", "note"):
        raise ValueError("unknown role or kind")
    if kind in POSITIONS and role != "user":
        raise ValueError("only user evidence can set or change a position")
    if not identifier(event["session"]) or not identifier(event["id"]):
        raise ValueError("invalid session or id")
    if not identifier(event["question"]) and not (event["question"] is None and kind == "note"):
        raise ValueError("expected a question key (only notes can use null)")
    if not isinstance(event["text"], str) or not event["text"].strip():
        raise ValueError("expected non-empty text")
    event["text"].encode("utf-8")  # reject lone surrogates before committing the cursor
    at = event["at"]
    if not isinstance(at, str) or not UTC_TIME.fullmatch(at):
        raise ValueError("expected UTC time YYYY-MM-DDTHH:MM:SSZ")
    datetime.fromisoformat(at[:-1])  # validate calendar and clock before comparing as strings
    requires_targets = kind in ("correction", "withdrawal")
    if requires_targets:
        targets = event.get("targets")
        if not isinstance(targets, list) or not targets:
            raise ValueError("corrections and withdrawals require targets")
        for target in targets:
            if not isinstance(target, str) or target.count("/") != 2 or not all(
                identifier(part) for part in target.split("/")
            ):
                raise ValueError("expected target source/session/id")
        if len(set(targets)) != len(targets):
            raise ValueError("duplicate target")
    if event.keys() - FIELDS - ({"targets"} if requires_targets else set()):
        raise ValueError("unexpected field for this kind")
    return event


def checkpoint(stream, position):
    # Bound the cost of catching accidental rotation or edits at the append boundary.
    start = max(0, position - 4096)
    stream.seek(start)
    tail = stream.read(position - start)
    return sha256(tail).digest()


def prepare(db, database, writing):
    # The file marker also distinguishes this schema from unrelated SQLite files.
    db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
    if db.execute("PRAGMA application_id").fetchone()[0] == APP_ID:
        return
    if not writing or database.stat().st_size:
        raise ValueError("expected a conversation-delta database or a new file")
    db.execute(f"PRAGMA application_id = {APP_ID}")
    db.execute("""
        CREATE TABLE events (
            seq INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, question TEXT, body TEXT NOT NULL
        )
    """)
    db.execute("CREATE INDEX by_question ON events(question, seq)")
    db.execute("""
        CREATE TABLE feeds (
            source TEXT PRIMARY KEY, position INTEGER NOT NULL, anchor BLOB NOT NULL
        )
    """)


@contextmanager
def transaction(path, writing=False):
    uri = path.absolute().as_uri() + ("?mode=rwc" if writing else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        prepare(db, path, writing)
        yield db


def store_event(db, source, event):
    ref = f"{source}/{event['session']}/{event['id']}"
    body = json.dumps(dict(event, source=source, ref=ref), sort_keys=True)
    existing = db.execute("SELECT body FROM events WHERE ref = ?", (ref,)).fetchone()
    if existing:
        if existing[0] != body:
            raise ValueError(f"conflicting evidence for {ref}")
        return None
    db.execute("INSERT INTO events(ref, question, body) VALUES (?, ?, ?)",
               (ref, event["question"], body))
    return ref


def check_input(database, source, path):
    if not identifier(source):
        raise ValueError("invalid source")
    if not path.is_file():
        raise ValueError("expected a regular JSONL file")
    base = str(database.resolve())
    for suffix in ("", "-journal", "-wal", "-shm"):
        reserved = Path(base + suffix)
        if reserved.exists() and path.samefile(reserved):
            raise ValueError("input overlaps the database or a SQLite working file")


def ingest(db, source, path):
    saved = db.execute("SELECT position, anchor FROM feeds WHERE source = ?", (source,)).fetchone()
    position = saved[0] if saved else 0
    added = 0
    pending = False
    with path.open("rb") as stream:
        end = os.fstat(stream.fileno()).st_size
        if saved and (end < position or checkpoint(stream, position) != saved[1]):
            raise ValueError(f"{source}: feed differs at checkpoint, restore it or use a new database")
        stream.seek(position)
        while position < end:
            line = stream.readline(end - position)
            if not line:
                raise ValueError(f"{source}: feed shortened during import")
            if not line.endswith(b"\n"):
                pending = True
                break
            try:
                if store_event(db, source, parse_event(line)):
                    added += 1
            except ValueError as error:
                raise ValueError(f"{source} at byte {position}: {error}") from error
            position += len(line)
        anchor = checkpoint(stream, position)
    db.execute("INSERT OR REPLACE INTO feeds VALUES (?, ?, ?)", (source, position, anchor))
    return {"source": source, "added": added, "position": position, "pending": pending}


def state(events):
    """Only explicit links can supersede a user statement within this question."""
    positions = {e["ref"]: e for e in events if e["kind"] in POSITIONS}
    if not positions:
        return {"status": "open", "current": None}
    heads = set(positions)
    unresolved = []
    for event in positions.values():
        for target in event.get("targets", []):
            if target in positions and positions[target]["at"] < event["at"]:
                heads.discard(target)
            else:
                unresolved.append({"from": event["ref"], "target": target})
    if unresolved or len(heads) != 1:
        return {"status": "needs_review", "current": None,
                "heads": sorted(heads), "unresolved": unresolved}
    current, = heads
    status = "withdrawn" if positions[current]["kind"] == "withdrawal" else "decided"
    return {"status": status, "current": current}


def decode_rows(rows):
    return [dict(json.loads(body), seq=seq) for seq, body in rows]


def history(db, question):
    rows = db.execute("SELECT seq, body FROM events WHERE question = ?", (question,))
    events = decode_rows(rows)
    return sorted(events, key=lambda e: (e["at"], e["ref"]))


def record_target(events, kind):
    position = state(events)
    status = position["status"]
    if status == "needs_review":
        raise ValueError("inspect needs_review evidence with show before recording")
    if status == "open":
        if kind != "decision":
            raise ValueError("no current user position to cite. Record a decision first")
        return None
    if kind == "decision":
        raise ValueError("position already exists. Use correction to replace it")
    if status == "withdrawn" and kind == "withdrawal":
        raise ValueError("already withdrawn")
    return next(e for e in events if e["ref"] == position["current"])


def recording_time(target):
    # The feed format requires a strictly later second. Wait outside the write lock.
    now = datetime.now(timezone.utc)
    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if target and at == target["at"]:
        time.sleep(1 - now.microsecond / 1_000_000)
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if target and at <= target["at"]:
        raise ValueError("clock must be later than the current position. Check its UTC time")
    return at


def read_record(args):
    if not identifier(args.question) or (args.session is not None and not identifier(args.session)):
        raise ValueError("invalid question or session")
    # Release the read snapshot before waiting for input. Recheck at commit time.
    events = []
    if args.db.exists() and args.db.stat().st_size:
        with transaction(args.db) as db:
            events = history(db, args.question)
    target = record_target(events, args.kind)
    if sys.stdin.isatty():
        link = f" citing {target['ref']}" if target else ""
        print(f"{args.question} | {args.kind}{link} | Enter one line > ",
              end="", file=sys.stderr, flush=True)
        raw = sys.stdin.buffer.readline()
    else:
        raw = sys.stdin.buffer.read()
    raw = raw[:-2] if raw.endswith(b"\r\n") else raw.removesuffix(b"\n")
    try:
        text = raw.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("expected UTF-8 text on stdin") from error
    if not text.strip():
        raise ValueError("expected non-empty text on stdin")
    return target, text, recording_time(target)


def record(db, args, target, text, at):
    if record_target(history(db, args.question), args.kind) != target:
        raise ValueError("current position changed during input. Check show and retry")
    seq, = db.execute("SELECT coalesce(max(seq), 0) + 1 FROM events").fetchone()
    event = dict(session=args.session or f"s{seq}", id=str(seq), question=args.question,
                 role="user", kind=args.kind, at=at, text=text)
    if target:
        event["targets"] = [target["ref"]]
    ref = store_event(db, "manual", validate_event(event))
    if not ref:
        raise ValueError("reference already in use. Choose another --session")
    return dict(seq=seq, ref=ref, question=args.question, kind=args.kind,
                targets=event.get("targets", []))


def show(db, question):
    events = history(db, question)
    if not events:
        raise ValueError("unknown question")
    return {"question": question, "state": state(events), "evidence": events}


def questions(db, status):
    rows = db.execute("""
        SELECT DISTINCT question FROM events WHERE question IS NOT NULL ORDER BY question
    """)
    result = {}
    for question, in rows:
        current = state(history(db, question))
        if status is None or current["status"] == status:
            result[question] = current
    return result


def changes(db, after):
    """Compare two views of the same question, separated by arrival sequence."""
    cursor, = db.execute("SELECT coalesce(max(seq), 0) FROM events").fetchone()
    if not 0 <= after <= cursor:
        raise ValueError(f"--after must be between 0 and {cursor}")
    rows = db.execute("SELECT seq, body FROM events WHERE seq > ? ORDER BY seq", (after,))
    events = decode_rows(rows)
    questions = {}
    for question in sorted({e["question"] for e in events if e["question"] is not None}):
        evidence = history(db, question)
        earlier = [e for e in evidence if e["seq"] <= after]
        questions[question] = {
            "before": state(earlier) if earlier else None,
            "after": state(evidence),
        }
    return {"cursor": cursor, "events": events, "questions": questions}


def quote(text):
    # Keep each quote on one line. Never let evidence write terminal controls.
    quoted = json.dumps(text, ensure_ascii=False)
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in quoted)


def position_text(db, position):
    if position is None:
        return "no previous evidence"
    status = position["status"]
    if status == "open":
        return "open (no user decision)"

    def statement(ref):
        # A delta may refer to a quote from before the cursor. Use the same snapshot.
        body, = db.execute("SELECT body FROM events WHERE ref = ?", (ref,)).fetchone()
        return f"{ref}  {quote(json.loads(body)['text'])}"

    if status == "needs_review":
        lines = ["needs_review (no confirmed position)"]
        heads = position["heads"]
        lines.append("Competing positions" if len(heads) > 1 else "Unconfirmed candidate")
        lines.extend(f"  {statement(ref)}" for ref in heads)
        for link in position["unresolved"]:
            lines.append(f"Unresolved link  {link['from']} -> {link['target']}")
        return "\n    ".join(lines)
    return f"{status}  {statement(position['current'])}"


def event_text(event, prefix=""):
    label = f"{event['role']} {event['kind']}"
    line = f"  {prefix}{event['at']}  {label:<20}  {event['ref']}"
    if "targets" in event:
        line += "  cites " + ", ".join(event["targets"])
    return f"{line}\n    {quote(event['text'])}"


def event_count(n):
    return f"{n} new event" if n == 1 else f"{n} new events"


def render_text(db, args, result):
    if args.command == "record":
        line = f"#{result['seq']}  {result['question']}  user {result['kind']}  {result['ref']}"
        if result["targets"]:
            line += "  cites " + ", ".join(result["targets"])
        return line
    if args.command == "ingest":
        line = (f"{result['source']}  |  {event_count(result['added'])}"
                f"  |  file offset {result['position']} bytes")
        if result["pending"]:
            line += "\nPending last line. Finish it with a newline and run ingest again."
        return line
    if args.command == "questions":
        lines = []
        for key, position in result.items():
            ref = position["current"]
            lines.append(f"{key}  {position['status']}" + (f"  {ref}" if ref else ""))
        return "\n".join(lines) or "No matching questions."
    if args.command == "show":
        lines = [f"{result['question']}  |  Current  {position_text(db, result['state'])}",
                 "", "Timeline (UTC)"]
        lines.extend(event_text(e) for e in result["evidence"])
        return "\n".join(lines)

    events = result["events"]
    lines = [f"Cursor {args.after} -> {result['cursor']}  |  {event_count(len(events))}"]
    for key, change in result["questions"].items():
        before, after = change["before"], change["after"]
        lines.extend(["", key])
        if before == after:
            lines.append(f"  Unchanged  {position_text(db, after)}")
        else:
            lines.append(f"  Before  {position_text(db, before)}")
            lines.append(f"  After   {position_text(db, after)}")
    if events:
        lines.extend(["", "New evidence (arrival order)"])
        for event in events:
            key = event["question"] or "(unassigned)"
            lines.append(event_text(event, f"#{event['seq']}  {key}  "))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="local SQLite file")
    commands = parser.add_subparsers(dest="command", required=True)
    entry = commands.add_parser(
        "record", help="save your own words from stdin",
        description="Enter one line at the prompt. Keep private words out of shell commands. "
                    "Scripts can send one UTF-8 statement on stdin. Corrections and withdrawals "
                    "cite the unique current user position.",
    )
    entry.add_argument("question", help="stable question key")
    entry.add_argument("kind", choices=POSITIONS)
    entry.add_argument("--session", help="session label (default: a new label per entry)")
    add = commands.add_parser("ingest", help="import an approved JSONL feed")
    add.add_argument("source")
    add.add_argument("path", type=Path)
    overview = commands.add_parser("questions", help="list question keys and states")
    overview.add_argument("--status", choices=("open", "decided", "withdrawn", "needs_review"))
    view = commands.add_parser("show", help="show current state and original quotes")
    view.add_argument("question")
    delta = commands.add_parser("changes", help="read new evidence and compare positions")
    delta.add_argument("--after", type=int, default=0, help="last saved cursor (default 0)")
    for command in (parser, entry, add, overview, view, delta):
        command.add_argument("--format", choices=("json", "text"),
                             default="json" if command is parser else argparse.SUPPRESS,
                             help="output format (default: json)")
    args = parser.parse_args()

    try:
        if args.command == "ingest":
            check_input(args.db, args.source, args.path)
        elif args.command == "record":
            os.umask(0o077)
            target, text, at = read_record(args)
        with transaction(args.db, args.command in ("ingest", "record")) as db:
            if args.command == "record":
                result = record(db, args, target, text, at)
            elif args.command == "ingest":
                result = ingest(db, args.source, args.path)
            elif args.command == "questions":
                result = questions(db, args.status)
            elif args.command == "show":
                result = show(db, args.question)
            else:
                result = changes(db, args.after)
            if args.format == "text":
                output = render_text(db, args, result)
            else:
                output = json.dumps(result, ensure_ascii=False, indent=2)
        sys.stdout.buffer.write(output.encode("utf-8") + b"\n")
    except KeyboardInterrupt:
        sys.exit("interrupted")
    except (ValueError, OSError, sqlite3.Error) as error:
        sys.exit(f"error: {error}")


if __name__ == "__main__":
    main()
