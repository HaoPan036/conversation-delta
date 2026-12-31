# Feed format and recovery

Use a separate database for each person. Direct entries and imported feeds share the same question keys, evidence, timeline and cursor.

## Recording your own words

Run `python3 conversation_delta.py --db notes.db record meet decision`. Wait for the prompt and enter one line. The question key is `meet`. In another session, reuse the database and key with `correction` or `withdrawal`. Only the command and neutral identifiers belong in shell history. The terminal can still echo input. A script can send one UTF-8 statement on standard input through EOF. One final LF or CRLF is removed. Blank input fails.

| Action | When it is accepted |
| --- | --- |
| `decision` | A new question or an `open` one. |
| `correction` | Replace the unique current user position, including a withdrawal. |
| `withdrawal` | Retract the unique current decision or correction. The history stays intact. |

The last two actions cite the current reference on that question, even when it came from a feed. A change to that position while you type cancels the write. All three actions stop on `needs_review`. Use `show` to inspect conflicting or incomplete evidence. Use an annotated feed for historical timestamps, independent competing decisions or a correction that explicitly cites several positions.

Each entry has role `user`, source `manual` and the current UTC time. The database sequence number supplies the message ID and default session label (`manual/s1/1`, `manual/s2/2`, …). Pass `--session A` to group entries. Use a different source name for imported feeds. When citing an entry from the same second, the CLI waits for the next second. It refuses to cite a future timestamp.

**Keep the database.** Direct entries have no JSONL copy. Back up the database with all writers closed. Replaying feeds alone cannot restore these entries. If a receipt is lost, inspect `show` or `changes` before retrying. Each successful `record` creates a new event.

## Input contract

For `ingest`, each source is a stable name for one approved, append-only file. It can carry multiple sessions. Write one UTF-8 JSON object per line and end each line with a newline. Include exactly the fields below. Blank lines, duplicate keys and unknown fields are errors. The CLI rejects invalid input without printing the quote.

| Field | Meaning |
| --- | --- |
| `session`, `id` | Stable session and message identifiers. The CLI builds a unique `ref` as `source/session/id`, using the source from `ingest`. |
| `question` | A stable key chosen for one issue, such as `attend`. Only a `note` may use JSON `null` to leave the link unknown. |
| `at` | Time of the original statement in UTC, exactly `YYYY-MM-DDTHH:MM:SSZ`. |
| `role` | `user` or `assistant`. A role is supplied by the producer, with no identity verification. |
| `kind` | One of the six kinds below. |
| `text` | Nonblank original words. Whitespace and embedded newlines are preserved after JSON decoding. |
| `targets` | Required only on corrections and withdrawals. A nonempty array of distinct references to earlier user positions in the same question. Omit it on all other kinds. |

Source, session, message and question identifiers are case-sensitive strings. Use letters, digits or underscores, with dots and hyphens also allowed after the first character. Keep identifiers stable across exports. Use distinct sources when session and message IDs can collide. Avoid exposing personal data in identifiers.

## Evidence and state

| Kind | Effect |
| --- | --- |
| `question`, `proposal`, `note` | Either role can supply context. These leave any existing position unchanged. |
| `decision` | A user states a position. A second independent decision creates competing positions. |
| `correction` | A user replaces one or more explicitly cited positions with a new statement. |
| `withdrawal` | A user retracts one or more explicitly cited positions. The withdrawal itself remains visible. |

For example, if the user instead changed the visit to Sunday, a producer could append this alternative to Monday's feed after importing Tuesday. Use it in place of the Thursday example.

```json
{"session":"A","id":"3","question":"attend","at":"2026-09-10T14:00:00Z","role":"user","kind":"correction","targets":["birch/B/1"],"text":"Correction. I'll go on Sunday only."}
```

The CLI considers all user positions for one question. A valid target leaves the set of current candidates, but stays in the evidence. Its timestamp must be strictly earlier than the citing event. A correction can cite a previous correction or withdrawal.

- `open` means the question has evidence and no user position. Inactivity and session boundaries never close it.
- `decided` means one unchallenged decision or correction remains. Read its quote for the exact scope.
- `withdrawn` means the remaining statement retracts the cited position. No further intent or permanent resolution is inferred.
- `needs_review` means there are competing candidates (`heads`) or unverifiable links (`unresolved`). `current` is null. The tool never chooses a winner by arrival time.

A missing target may arrive later. An assistant proposal, a different question, or an equal or later timestamp cannot validate a target. Check the source when links stay unresolved. If two valid positions compete, a genuine later correction can cite both. A mistaken annotation in committed history needs a corrected export and a fresh database. Even a subsequent decision cannot erase a broken link.

## Reading results

Put `--db PATH` **before** the command name. By default, success writes one UTF-8 JSON value. Explicit `--format json` gives the same output. Errors go to standard error with a nonzero exit status.

| Command | Result |
| --- | --- |
| `record QUESTION KIND [--session SESSION]` | Receipt with `seq`, `ref`, `question`, `kind` and `targets` (empty for a decision). Both formats omit the quote. |
| `ingest SOURCE FILE` | New event count `added`, committed byte `position` and whether an unfinished line is `pending`. One transaction per source per invocation. |
| `show QUESTION` | State and all evidence in statement time order, with reference as a tie breaker for display. Unknown keys fail. |
| `questions [--status STATUS]` | Map of question keys to states. This overview reads all indexed questions. Unassigned notes stay out of the map. |
| `changes [--after N]` | Events with `seq > N` in arrival order, a new `cursor`, and before/after states for touched questions. Default 0. A previously unseen question has a null `before`. |

For a human-readable view, put `--format text` before the command or at the end. Use JSON for programmatic access.

- `ingest` reports the count and cumulative byte offset. A pending last line still needs a newline.
- `questions` lists keys, states and current references. Use `show` to see the current quote, competing positions or unresolved links, then the UTC timeline. Each quote occupies one line with embedded newlines and control characters escaped. “cites” records an explicit target, even if the link is unresolved.
- `changes` compares positions at the two cursors, then lists new evidence in arrival order. The comparison can quote older evidence. “Unchanged” means the position stayed the same despite new evidence. Unassigned notes appear only among new events. Zero new events leaves the cursor unchanged.

The database assigns `seq` once per new event. A late statement receives a new sequence number even if its `at` precedes everything already seen. Repeated text in different messages is legitimate. Exact redelivery of the same reference and fields is a no-op. A changed message with the same reference fails the entire new batch.

The cursor is the highest committed sequence visible to one read transaction. It belongs to this database only. Store it on the reader side after saving the results, ideally together. Reusing the old value after a crash can redeliver records. Deduplicate by `ref` if necessary. A new database requires a new cursor starting at 0. The CLI rejects out-of-range cursors but cannot identify a valid number copied from a different database.

## Failure recovery and limits

These recovery steps apply to imported files. For databases that also have direct entries, see [Recording your own words](#recording-your-own-words) before rebuilding.

1. **Unfinished line.** Bytes after the final newline wait for the next import. Complete the line, then rerun the same command. Appends after the initial size check are also picked up next time.
2. **Invalid completed line.** No new events or source progress commit for that invocation. Fix the uncommitted suffix at the reported zero-based byte offset and retry.
3. **Interrupted process.** Events and the byte checkpoint commit together in SQLite. Retry `ingest` before reading. If output was lost after commit, `added` may be zero. Use `changes` with the last cursor you saved.
4. **Truncation or rotation.** The importer checks the size and up to 4 KiB immediately before its byte position. It cannot detect arbitrary earlier rewrites. Never edit a committed prefix or reuse a source name for another stream. Restore the original append-only feed or replay all corrected feeds into a new database. Keep the old data until the rebuild is verified.

Ingestion parses only the new suffix. State is computed on demand from stored evidence. Incremental reads revisit the history of the affected questions, including old positions needed to explain a change. Results are assembled in memory. This first version targets small, trusted exports. It has no pagination, retention policy, at-rest encryption, or automated interpretation of free text.
