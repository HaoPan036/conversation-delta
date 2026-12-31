# conversation-delta

[中文快速上手](README.zh-CN.md) · [File format and recovery](docs/format.md) · [Related tools](docs/related.md)

**What changed about this question since I last checked?** See the current answer, the original words and exactly which statement a user corrected or withdrew across sessions.

Runs offline with Python 3.9+ and its standard `sqlite3` module. No install required. Type your own words at a prompt or import annotated JSONL. The CLI never scans chats, calls a model or guesses which statements belong together.

## Try it without keeping any data

From the extracted directory, run this [fictional walkthrough](examples/record.py). It uses a temporary database and shows the commands, the change from ten to eleven and the eventual cancellation.

```sh
python3 examples/record.py
```

## Record a decision across sessions

Run each command separately. **Wait for `Enter one line >`**, type one line and press Enter. Keep private words out of shell history by leaving them out of commands, including `echo` pipelines. Use neutral labels. Terminal scrollback and the database can contain plaintext.

1. From the extracted project on macOS or Linux, create a private directory and record a time. At the prompt type **Let's meet at ten.**

```sh
mkdir -m 700 my-notes
python3 conversation_delta.py --db my-notes/meet.db record meet decision --format text
```

2. In the next session, return to the project directory. Reuse the database and question key `meet`. Type **Make that eleven.**

```sh
python3 conversation_delta.py --db my-notes/meet.db record meet correction --format text
```

Compare the two quotes using the first entry's sequence number.

```sh
python3 conversation_delta.py --db my-notes/meet.db changes --after 1 --format text
```

3. To withdraw, type **Cancel the meeting.** at the next prompt.

```sh
python3 conversation_delta.py --db my-notes/meet.db record meet withdrawal --format text
```

Read the full timeline. The withdrawal cites the correction. All three quotes remain visible.

```sh
python3 conversation_delta.py --db my-notes/meet.db show meet --format text
```

`record` assigns a new session label per entry unless you pass `--session A`. It saves your words **only in SQLite**. Back up the database. Corrections and withdrawals cite the unique current user position. If you see `needs_review`, use `show` to inspect the evidence. [Recording rules and recovery](docs/format.md#recording-your-own-words)

## Try an annotated feed

```sh
python3 examples/replay.py
```

The demo uses fictional records in a temporary directory and cleans up on exit. An assistant suggests a weekly sketch walk. The user agrees to **this Saturday only** in another session, then withdraws that agreement back in the first window. The timeline shows `ash/A/3` citing `birch/B/1`. The poster question stays open. Replaying the same files adds zero events.

## Start with two lines of your own

In a macOS or Linux shell, make a private working copy of the [two-line template](examples/starter.jsonl) once.

```sh
mkdir -m 700 my-delta && cp examples/starter.jsonl my-delta/desk.jsonl
```

Try it unchanged, or edit the copy **before the first import**. If you already imported the example, start your own file and database in a fresh directory.

- Keep one UTF-8 JSON object per line, with a newline **even after the last one**. Set `text` to the original words and `at` to the UTC time of the statement.
- Reuse one `question` key across sessions and give each message a unique `id` within its session. The command below names the source `desk`. With `session` A and `id` 1, the first reference is `desk/A/1`.
- The template records a user's `decision` followed by a `correction`. Update `targets` if you change the reference. For a retraction use `withdrawal`. If there was only one decision, delete the second line before importing.
- Check `role` and `kind` on every line. For an assistant suggestion use `"role":"assistant","kind":"proposal"` without `targets`. Leave out records of uncertain origin or authorship.

```sh
python3 conversation_delta.py --db my-delta/index.db ingest desk my-delta/desk.jsonl --format text
python3 conversation_delta.py --db my-delta/index.db show meet --format text
```

Replace `meet` with your question key. Use `questions --format text` in place of `show meet --format text` to find keys. The timeline uses statement time. To see only what arrived after the first record in the template, run

```sh
python3 conversation_delta.py --db my-delta/index.db changes --after 1 --format text
```

```text
Cursor 1 -> 2  |  1 new event

meet
  Before  decided  desk/A/1  "Let's meet at ten."
  After   decided  desk/B/1  "Make that eleven."
```

Both states say `decided`. The quotes show the change from ten to eleven. The new evidence below them gives the time, role and reference.

## Next time

Append lines to the same file and rerun `ingest` with the same source. Never edit already imported lines. Save the cursor from `changes` after saving the result. Start at 0 for a new database. With the unchanged template the next read reports `0 new events`.

```sh
python3 conversation_delta.py --db my-delta/index.db changes --after 2 --format text
```

Every command defaults to JSON. Omit `--format text` for scripts. Each reader keeps its own cursor. Late evidence still appears in the next read.

**Evidence.** Only explicit user decisions, corrections and withdrawals set a position. An assistant suggestion alone leaves the question `open`. For `needs_review`, check competing statements and whether each target points to an earlier user position on the same question. If the author is known but the question is unclear, use `"kind":"note","question":null`. The CLI cannot verify your labels.

**Privacy.** Use one database per person and one append-only file per imported source. Keep authorized inputs, the database and output private. Deleting a file leaves its imported quotes in the database.

## Test with fictional data

```sh
python3 -B -m unittest discover -s tests -v
```

[MIT license](LICENSE)
