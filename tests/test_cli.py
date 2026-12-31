import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DeltaTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def run_cli(self, *args, env=None, stdin=None):
        return subprocess.run(
            [sys.executable, "-B", ROOT / "conversation_delta.py", "--db", "test.db", *args],
            cwd=self.work, capture_output=True, text=True, encoding="utf-8", env=env, input=stdin,
        )

    def cli(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def text_cli(self, *args):
        result = self.run_cli(*args, "--format", "text")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def append(self, source, *events):
        path = self.work / f"{source}.jsonl"
        with path.open("a", encoding="utf-8") as stream:
            for event in events:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        return self.cli("ingest", source, path)

    def test_record_across_sessions_preserves_words_and_cites_only_the_current_position(self):
        first = '  十点见。\n带上 "A" 图。  '
        saved = self.run_cli("record", "meet", "decision", stdin=first + "\r\n",
                             env=dict(os.environ, PYTHONIOENCODING="ascii"))
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertEqual(saved.stderr, "")
        self.assertNotIn("十点", saved.stdout)
        receipt = json.loads(saved.stdout)
        self.assertEqual(receipt, dict(question="meet", kind="decision", seq=1,
                                       ref="manual/s1/1", targets=[]))
        if os.name == "posix":
            self.assertEqual((self.work / "test.db").stat().st_mode & 0o077, 0)

        changed = self.run_cli("--format", "text", "record", "meet", "correction",
                               "--session", "B", stdin="改成十一点。")
        self.assertEqual(changed.returncode, 0, changed.stderr)
        self.assertIn("manual/B/2  cites manual/s1/1", changed.stdout)
        self.assertNotIn("十一点", changed.stdout + changed.stderr)
        delta = self.cli("changes", "--after", "1")
        self.assertEqual(delta["questions"]["meet"], {
            "before": {"status": "decided", "current": "manual/s1/1"},
            "after": {"status": "decided", "current": "manual/B/2"},
        })
        withdrawn = self.run_cli("record", "meet", "withdrawal", stdin="今天不见了。\n")
        self.assertEqual(withdrawn.returncode, 0, withdrawn.stderr)
        self.assertEqual(json.loads(withdrawn.stdout)["targets"], ["manual/B/2"])
        view = self.cli("show", "meet")
        self.assertEqual(view["state"], {"status": "withdrawn", "current": "manual/s3/3"})
        a, b, c = view["evidence"]
        self.assertEqual([e["text"] for e in (a, b, c)], [first, "改成十一点。", "今天不见了。"])
        self.assertTrue(all(e["role"] == "user" for e in (a, b, c)))
        self.assertTrue(a["at"] < b["at"] < c["at"])
        self.assertNotIn("targets", a)
        self.assertEqual(b["targets"], [a["ref"]])
        self.assertEqual(c["targets"], [b["ref"]])
        self.assertIn("cites manual/B/2", self.text_cli("show", "meet"))
        self.assertNotEqual(self.run_cli("record", "meet", "withdrawal", stdin="Again").returncode, 0)
        self.assertEqual(self.cli("changes", "--after", "3")["events"], [])

    def test_record_and_feed_share_state_without_moving_the_feed_checkpoint(self):
        proposal = dict(id="1", session="A", question="paint", role="assistant", kind="proposal",
                        at="2000-01-01T10:00:00Z", text="Green?")
        self.append("desk", proposal, dict(proposal, id="2", question="time", role="user",
                                          kind="decision", text="Noon."))
        for question, kind in [("paint", "decision"), ("time", "correction")]:
            saved = self.run_cli("record", question, kind, stdin="Blue." if question == "paint" else "Ten.")
            self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertEqual(self.cli("show", "time")["evidence"][-1]["targets"], ["desk/A/2"])
        self.assertEqual(self.cli("show", "paint")["state"]["status"], "decided")
        self.assertEqual(self.cli("ingest", "desk", "desk.jsonl")["added"], 0)
        self.assertEqual(self.cli("changes")["cursor"], 4)

    def test_record_refuses_invalid_input_before_creating_a_database(self):
        for args, words in [
            (("meet", "decision"), ""), (("meet", "decision"), "  \t\n"),
            (("bad/key", "decision"), "PRIVATE"), (("meet", "decision", "--session", "/"), "PRIVATE"),
            (("meet", "correction"), "PRIVATE"), (("meet", "withdrawal"), "PRIVATE"),
            (("meet", "proposal"), "PRIVATE"),
        ]:
            with self.subTest(args=args):
                failure = self.run_cli("record", *args, stdin=words)
                self.assertNotEqual(failure.returncode, 0)
                self.assertNotIn("PRIVATE", failure.stdout + failure.stderr)
                self.assertFalse((self.work / "test.db").exists())

    def test_record_cannot_guess_or_override_an_unsupported_position(self):
        base = dict(id="1", session="A", question="time", role="user", kind="decision",
                    at="2000-01-01T10:00:00Z", text="Noon.")
        self.append("desk", base, dict(base, id="2", question="color", kind="proposal", role="assistant"),
                    dict(base, id="3", question="room", kind="withdrawal", targets=["other/B/1"]),
                    dict(base, id="4", question="future", at="9999-01-01T00:00:00Z"),
                    dict(base, id="5", question="day"), dict(base, id="6", question="day"))
        for question, kind, error in [
            ("time", "decision", "already exists"), ("color", "withdrawal", "no current"),
            ("room", "correction", "needs_review"), ("day", "withdrawal", "needs_review"),
            ("day", "decision", "needs_review"), ("future", "correction", "clock"),
        ]:
            with self.subTest(question=question, kind=kind):
                failure = self.run_cli("record", question, kind, stdin="PRIVATE")
                self.assertNotEqual(failure.returncode, 0)
                self.assertIn(error, failure.stderr)
                self.assertNotIn("PRIVATE", failure.stdout + failure.stderr)
        self.assertEqual(self.cli("changes")["cursor"], 6)

    def test_proposal_does_not_answer_the_users_question(self):
        question = dict(id="1", session="A", question="paint", role="user",
                        kind="question", at="2026-09-07T09:00:00Z", text="What color?")
        proposal = dict(question, id="2", role="assistant", kind="proposal",
                        at="2026-09-07T09:01:00Z", text="  Try blue.\nOr green?  ")
        result = self.append("north", question, proposal)
        self.assertEqual(result["added"], 2)
        view = self.cli("show", "paint")
        self.assertEqual(view["state"], {"status": "open", "current": None})
        self.assertEqual(view["evidence"], [
            dict(question, seq=1, ref="north/A/1", source="north"),
            dict(proposal, seq=2, ref="north/A/2", source="north"),
        ])

    def example(self, source, day):
        path = self.work / f"{source}.jsonl"
        with path.open("ab") as feed:
            feed.write((ROOT / "examples" / f"{day}.jsonl").read_bytes())
        return self.cli("ingest", source, path)

    def test_user_withdraws_in_the_original_conversation_after_switching_assistants(self):
        self.example("ash", "monday")
        self.example("birch", "tuesday")
        self.assertEqual(self.cli("show", "attend")["state"],
                         {"status": "decided", "current": "birch/B/1"})
        self.assertEqual(self.example("ash", "thursday")["added"], 1)
        view = self.cli("show", "attend")
        self.assertEqual(view["state"], {"status": "withdrawn", "current": "ash/A/3"})
        self.assertEqual([e["ref"] for e in view["evidence"]],
                         ["ash/A/1", "ash/A/2", "birch/B/1", "ash/A/3"])
        self.assertEqual(view["evidence"][-1]["targets"], ["birch/B/1"])
        self.assertEqual(self.cli("show", "poster")["state"]["status"], "open")
        self.assertEqual(self.cli("ingest", "ash", "ash.jsonl")["added"], 0)

    def test_incremental_reader_gets_before_after_and_can_replay_after_a_lost_reply(self):
        self.example("ash", "monday")
        self.example("birch", "tuesday")
        first = self.cli("changes")
        self.assertEqual(first["cursor"], 4)
        self.assertIsNone(first["questions"]["attend"]["before"])
        self.example("ash", "thursday")
        delta = self.cli("changes", "--after", "4")
        self.assertEqual(delta["cursor"], 5)
        self.assertEqual([e["ref"] for e in delta["events"]], ["ash/A/3"])
        self.assertEqual(delta["questions"], {"attend": {
            "before": {"status": "decided", "current": "birch/B/1"},
            "after": {"status": "withdrawn", "current": "ash/A/3"},
        }})
        self.assertEqual(self.cli("changes", "--after", "4"), delta)
        self.assertEqual(self.cli("changes", "--after", "5"),
                         {"cursor": 5, "events": [], "questions": {}})

    def test_late_target_resolves_pending_withdrawal_without_reversing_it(self):
        self.example("ash", "monday")
        self.example("ash", "thursday")
        pending = self.cli("show", "attend")["state"]
        self.assertEqual(pending["status"], "needs_review")
        self.assertIsNone(pending["current"])
        self.assertEqual(pending["unresolved"], [{"from": "ash/A/3", "target": "birch/B/1"}])
        self.example("birch", "tuesday")
        delta = self.cli("changes", "--after", "3")
        self.assertEqual(delta["events"][0]["ref"], "birch/B/1")
        self.assertEqual(delta["questions"]["attend"], {
            "before": pending, "after": {"status": "withdrawn", "current": "ash/A/3"}
        })
        self.assertEqual([e["seq"] for e in self.cli("show", "attend")["evidence"]], [1, 2, 4, 3])

    def test_text_compares_the_actual_quotes_even_when_both_states_are_decided(self):
        self.example("desk", "starter")
        args = ("changes", "--after", "1")
        self.assertEqual(self.cli(*args), self.cli("--format", "json", *args))
        delta = self.text_cli(*args)
        self.assertRegex(delta, r"Before +decided +desk/A/1 +\"Let's meet at ten\.\"")
        self.assertRegex(delta, r'After +decided +desk/B/1 +"Make that eleven\."')
        self.assertRegex(delta, r"2026-09-07T09:15:00Z +user correction +desk/B/1 +cites desk/A/1")
        self.assertIn("Cursor 2 -> 2  |  0 new events", self.text_cli("changes", "--after", "2"))

    def test_text_explains_review_and_late_resolution_in_their_own_snapshots(self):
        self.example("ash", "thursday")
        self.example("birch", "tuesday")
        delta = self.text_cli("changes", "--after", "1")
        self.assertIn("Before  needs_review", delta)
        self.assertIn("Unresolved link  ash/A/3 -> birch/B/1", delta)
        self.assertIn('After   withdrawn  ash/A/3  "I take that back.', delta)
        self.assertIn("Before  no previous evidence", delta)
        view = self.text_cli("show", "attend")
        self.assertIn("Current  withdrawn  ash/A/3", view)
        self.assertNotIn("Unresolved", view)
        timeline = view.split("Timeline")[1]
        self.assertLess(timeline.index("birch/B/1"), timeline.index("ash/A/3"))
        self.assertRegex(timeline, r"user withdrawal +ash/A/3 +cites birch/B/1")

    def test_text_keeps_suggestions_and_unassigned_notes_separate(self):
        self.example("ash", "monday")
        proposal = dict(id="3", question="attend", role="assistant", kind="proposal",
                        session="A", at="2026-09-07T09:05:00Z", text="试试？\nCurrent\x1b[2J")
        self.append("ash", proposal, dict(proposal, id="4", question=None, kind="note", text="Maybe."))
        delta = self.text_cli("changes", "--after", "2")
        self.assertIn("Unchanged  open", delta)
        self.assertIn("assistant proposal", delta)
        self.assertIn(r'"试试？\nCurrent\u001b[2J"', delta)
        self.assertIn("#4  (unassigned)", delta)
        self.assertEqual(self.text_cli("questions", "--status", "open").strip(), "attend  open")
        self.assertNotIn("Maybe.", self.text_cli("show", "attend"))

    def test_competing_answers_need_explicit_correction_even_if_one_arrives_later(self):
        a = dict(id="1", session="X", question="time", role="user", kind="decision",
                 at="2026-09-08T08:00:00Z", text="Meet at noon.")
        b = dict(a, at="2026-09-08T09:00:00Z", text="Meet at ten.")
        self.append("blue", b)
        self.append("red", a)
        self.assertEqual(self.cli("show", "time")["state"], {
            "status": "needs_review", "current": None,
            "heads": ["blue/X/1", "red/X/1"], "unresolved": [],
        })
        summary = self.text_cli("show", "time").split("Timeline")[0]
        self.assertIn("needs_review (no confirmed position)", summary)
        self.assertIn("Competing positions", summary)
        self.assertIn('blue/X/1  "Meet at ten."', summary)
        self.assertIn('red/X/1  "Meet at noon."', summary)
        self.append("red", dict(a, id="2", kind="correction", text="Correction to both: 11.",
                                targets=["red/X/1", "blue/X/1"], at="2026-09-08T10:00:00Z"))
        self.assertEqual(self.cli("show", "time")["state"],
                         {"status": "decided", "current": "red/X/2"})

    def test_bad_annotations_do_not_turn_proposals_into_decisions(self):
        self.example("ash", "monday")
        good = dict(id="3", session="A", question="attend", role="user", kind="decision",
                    at="2026-09-07T09:05:00Z", text="PRIVATE_EXAMPLE")
        path = self.work / "ash.jsonl"
        prefix = path.read_bytes()
        for invalid in [
            dict(good, role="assistant"), dict(good, kind="withdrawal"),
            dict(good, kind="correction", targets=[]), dict(good, targets=["ash/A/1"]),
            dict(good, kind="correction", targets=["A/1"]), dict(good, id="3/4"),
            dict(good, at="2026-09-31T00:00:00Z"), dict(good, at="today"),
            dict(good, role="unknown"), dict(good, kind="retracted"),
            dict(good, question=None), dict(good, session=""), dict(good, text=123),
            dict(good, seq=45), dict(good, ref="wrong/A/3"), {}, None,
        ]:
            with self.subTest(invalid=invalid):
                path.write_bytes(prefix + json.dumps(invalid).encode() + b"\n")
                failure = self.run_cli("ingest", "ash", path)
                self.assertNotEqual(failure.returncode, 0)
                self.assertNotIn("PRIVATE_EXAMPLE", failure.stderr)
                self.assertNotIn("Traceback", failure.stderr)
                self.assertIn(f"byte {len(prefix)}", failure.stderr)
        self.assertEqual(self.cli("show", "attend")["state"]["status"], "open")

    def test_partial_last_line_waits_even_when_it_already_parses(self):
        path = self.work / "ash.jsonl"
        monday = (ROOT / "examples/monday.jsonl").read_bytes()
        late = (ROOT / "examples/thursday.jsonl").read_bytes()
        path.write_bytes(monday + late[:-1])
        batch = self.cli("ingest", "ash", path)
        self.assertEqual(batch, dict(source="ash", added=2, position=len(monday), pending=True))
        self.assertIn("newline", self.text_cli("ingest", "ash", path))
        self.assertEqual(self.cli("show", "attend")["state"]["status"], "open")
        with path.open("ab") as feed:
            feed.write(b"\n")
        self.assertEqual(self.cli("ingest", "ash", path),
                         dict(source="ash", added=1, position=len(monday + late), pending=False))

    def test_redelivery_and_id_collision_roll_back_together_with_checkpoint(self):
        self.example("ash", "monday")
        self.example("birch", "tuesday")
        path = self.work / "ash.jsonl"
        original = path.read_bytes()
        late = (ROOT / "examples/thursday.jsonl").read_bytes()
        path.write_bytes(original + late + original.replace(b"every week", b"every hour"))
        result = self.run_cli("ingest", "ash", path)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting", result.stderr)
        self.assertEqual(self.cli("changes", "--after", "4")["events"], [])
        self.assertEqual(self.cli("show", "attend")["state"]["status"], "decided")
        path.write_bytes(original + late + original)
        batch = self.cli("ingest", "ash", path)
        self.assertEqual(batch["position"], path.stat().st_size)
        self.assertEqual(batch["added"], 1)
        self.assertEqual(self.cli("changes", "--after", "4")["cursor"], 5)
        self.assertEqual(self.cli("show", "attend")["state"]["status"], "withdrawn")

    def test_shortened_or_rewritten_feed_does_not_skip_unseen_records(self):
        self.example("ash", "monday")
        path = self.work / "ash.jsonl"
        monday = path.read_bytes()
        for changed in [b"", monday.replace(b"every week", b"every hour"), monday[::-1]]:
            path.write_bytes(changed)
            failure = self.run_cli("ingest", "ash", path)
            self.assertNotEqual(failure.returncode, 0)
            self.assertIn("checkpoint", failure.stderr)
        path.write_bytes(monday)
        self.assertEqual(self.example("ash", "thursday")["added"], 1)

    def test_unassigned_note_never_merges_by_text_or_session(self):
        self.example("ash", "monday")
        note = dict(id="3", question=None, role="user", kind="note", session="A",
                    text="参加 sketch walk？", at="2026-09-10T01:00:00Z")
        self.append("ash", note)
        delta = self.cli("changes", "--after", "2")
        self.assertEqual(delta["questions"], {})
        self.assertEqual(delta["events"][0]["text"], note["text"])
        self.assertEqual(len(self.cli("show", "attend")["evidence"]), 2)

    def test_unrelated_or_non_user_target_cannot_cancel_a_decision(self):
        self.example("ash", "monday")
        self.example("birch", "tuesday")
        for question, target in [("attend", "ash/A/2"), ("poster", "birch/B/1")]:
            with self.subTest(question=question):
                event = dict(id=question, question=question, session="C", role="user",
                             kind="withdrawal", targets=[target], text="Cancel that.",
                             at="2026-09-09T10:00:00Z")
                self.append("birch", event)
                state = self.cli("show", question)["state"]
                self.assertEqual(state["status"], "needs_review")
                self.assertEqual(state["unresolved"], [
                    {"from": f"birch/C/{question}", "target": target}
                ])

    def test_equal_timestamps_do_not_imply_order(self):
        self.example("birch", "tuesday")
        self.append("ash", dict(id="1", question="attend", session="X", role="user",
                                kind="withdrawal", targets=["birch/B/1"], text="I withdraw.",
                                at="2026-09-08T11:00:00Z"))
        state = self.cli("show", "attend")["state"]
        self.assertEqual(state["status"], "needs_review")
        self.assertIsNone(state["current"])
        self.assertEqual(state["unresolved"], [{"from": "ash/X/1", "target": "birch/B/1"}])

    def test_failed_first_import_can_be_retried_from_zero(self):
        path = self.work / "new.jsonl"
        original = (ROOT / "examples/monday.jsonl").read_bytes()
        path.write_bytes(original + b"not-json\n")
        self.assertNotEqual(self.run_cli("ingest", "new", path).returncode, 0)
        path.write_bytes(original)
        self.assertEqual(self.cli("ingest", "new", path)["added"], 2)
        self.assertEqual(self.cli("changes")["cursor"], 2)

    def test_malformed_json_or_ambiguous_role_cannot_advance_the_feed(self):
        self.example("ash", "monday")
        path = self.work / "ash.jsonl"
        original = path.read_bytes()
        late = (ROOT / "examples/thursday.jsonl").read_bytes()
        for bad in [
            b"{bad}\n", b"\xff\n",
            late.replace(b'"role":"user"', b'"role":"assistant","role":"user"'),
            late.replace(b"I take", b"\\ud800"),
        ]:
            with self.subTest(bad=bad):
                path.write_bytes(original + bad)
                result = self.run_cli("ingest", "ash", path)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("byte", result.stderr)
                self.assertEqual(self.cli("changes")["cursor"], 2)

    def test_guard_against_writing_to_the_input_or_another_database(self):
        import sqlite3

        db = self.work / "test.db"
        db.touch()
        feed = self.work / "feed.jsonl"
        os.link(db, feed)
        for path in [db, feed]:
            with self.subTest(path=path):
                self.assertNotEqual(self.run_cli("ingest", "test", path).returncode, 0)
                self.assertEqual(db.stat().st_size, 0)
        feed.unlink()
        feed.touch()
        with sqlite3.connect(db) as other:
            other.execute("CREATE TABLE unrelated (id INT)")
        other.close()
        original = db.read_bytes()
        self.assertNotEqual(self.run_cli("ingest", "test", feed).returncode, 0)
        self.assertEqual(db.read_bytes(), original)

    def test_missing_feed_and_read_only_queries_do_not_create_a_database(self):
        for args in [("ingest", "x", "missing.jsonl"), ("show", "q"), ("changes",)]:
            with self.subTest(args=args):
                self.assertNotEqual(self.run_cli(*args).returncode, 0)
                self.assertFalse((self.work / "test.db").exists())

    def test_find_open_questions_without_dumping_every_quote(self):
        self.example("ash", "monday")
        self.example("birch", "tuesday")
        self.example("ash", "thursday")
        self.assertEqual(self.cli("questions", "--status", "open"), {
            "poster": {"status": "open", "current": None},
        })
        self.assertEqual(self.cli("questions"), {
            "attend": {"status": "withdrawn", "current": "ash/A/3"},
            "poster": {"status": "open", "current": None},
        })

    def example_output(self, name):
        result = subprocess.run(
            [sys.executable, "-B", ROOT / "examples" / name], cwd=self.work,
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.work.iterdir()), [])
        return result.stdout

    def test_example_runs_from_a_clean_directory(self):
        output = self.example_output("replay.py")
        self.assertIn("attend: open -> decided (birch/B/1)", output)
        self.assertIn("attend: decided -> withdrawn (ash/A/3)", output)
        self.assertIn("poster: open", output)
        self.assertIn("Replay: 0 new events", output)

    def test_record_example_shows_the_change_and_the_final_timeline(self):
        output = self.example_output("record.py")
        self.assertIn('Before  decided  manual/s1/1  "Let\'s meet at ten."', output)
        self.assertIn('After   decided  manual/s2/2  "Make that eleven."', output)
        self.assertIn("Current  withdrawn  manual/s3/3", output)
        self.assertIn("manual/s3/3  cites manual/s2/2", output)

    def test_unicode_evidence_survives_a_non_utf8_stdout_default(self):
        self.append("source", dict(id="1", session="X", role="user", kind="decision",
                                  text="只参加一次。", question="参加", at="2026-09-07T00:00:00Z"))
        result = self.run_cli("show", "参加", env=dict(os.environ, PYTHONIOENCODING="ascii"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["evidence"][0]["text"], "只参加一次。")

    def test_cursor_cannot_hide_future_events(self):
        self.example("ash", "monday")
        for invalid in ["-1", "3", "1.5"]:
            self.assertNotEqual(self.run_cli("changes", "--after", invalid).returncode, 0)
        self.assertEqual(self.cli("changes")["cursor"], 2)
