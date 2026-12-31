"""Replay three fictional updates using only the public CLI."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


EXAMPLES = Path(__file__).resolve().parent
CLI = EXAMPLES.parent / "conversation_delta.py"


def run(directory):
    def cli(*args):
        return subprocess.check_output(
            [sys.executable, "-B", CLI, "--db", "demo.db", *args], cwd=directory, encoding="utf-8"
        )

    cursor = 0
    for day, source in [("monday", "ash"), ("tuesday", "birch"), ("thursday", "ash")]:
        feed = directory / f"{source}.jsonl"
        with feed.open("ab") as stream:
            stream.write((EXAMPLES / f"{day}.jsonl").read_bytes())
        cli("ingest", source, feed)
        delta = json.loads(cli("changes", "--after", str(cursor)))
        print(f"{day.title()}  |  cursor {cursor} -> {delta['cursor']}")
        for question, change in delta["questions"].items():
            old, new = change["before"], change["after"]
            previous = f"{old['status']} -> " if old else ""
            ref = f" ({new['current']})" if new["current"] else ""
            print(f"  {question}: {previous}{new['status']}{ref}")
        print()
        cursor = delta["cursor"]

    for source in ["ash", "birch"]:
        cli("ingest", source, directory / f"{source}.jsonl")
    replay = json.loads(cli("changes", "--after", str(cursor)))
    print(f"Replay: {len(replay['events'])} new events")
    print("Still open:", ", ".join(json.loads(cli("questions", "--status", "open"))))
    print()
    print(cli("show", "attend", "--format", "text"), end="")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        run(Path(temp))
