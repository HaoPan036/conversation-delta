"""Try three fictional sessions in a temporary database using the public CLI."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


CLI = Path(__file__).resolve().parents[1] / "conversation_delta.py"


def run(directory):
    def cli(*args, words=""):
        command = ["--db", "meet.db", *args, "--format", "text"]
        print("$ python3 conversation_delta.py", *command)
        if words:
            print("    Enter one line >", words)
        output = subprocess.check_output(
            [sys.executable, "-B", CLI, *command], cwd=directory,
            input=words, encoding="utf-8",
        )
        print(output)

    cli("record", "meet", "decision", words="Let's meet at ten.")
    cli("record", "meet", "correction", words="Make that eleven.")
    cli("changes", "--after", "1")
    cli("record", "meet", "withdrawal", words="Cancel the meeting.")
    cli("show", "meet")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        run(temp)
