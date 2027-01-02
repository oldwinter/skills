"""Tests for desk.py: the card lifecycle, the human gate and the rendered page.

Standard library only, no network. Every test drives the CLI in a throwaway
directory, so what is asserted is what the loops actually call.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import desk  # noqa: E402
import lockfile  # noqa: E402


def run_desk(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = desk.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def run_desk_stdin(text: str, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "stdin", io.StringIO(text)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = desk.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def card(card_id: str = "123", **overrides) -> dict:
    payload = {
        "id": card_id,
        "kind": "issue",
        "repo": "owner/myapp",
        "number": 123,
        "url": "https://github.com/owner/myapp/issues/123",
        "title": "Crash on open",
        "author": "reporter",
        "verdict": "reply",
        "verdictLabel": "Answer",
        "summary": "answer the report",
        "draft": "Thanks, this is fixed by the next release.",
        "createdAt": "2026-10-14T06:33:00Z",
    }
    payload.update(overrides)
    return payload


class DeskTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.desk = Path(self._tmp.name).resolve() / "desk"
        self.desk.mkdir()

    def desk_args(self, *argv: str) -> tuple[int, str, str]:
        return run_desk("--state", str(self.desk), *argv)

    def put(self, payload: object) -> tuple[int, str, str]:
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return run_desk_stdin(text, "--state", str(self.desk), "put", "--file", "-")

    def read(self, card_id: str) -> dict:
        return json.loads((self.desk / f"{card_id}.json").read_text(encoding="utf-8-sig"))


class LifecycleTests(DeskTestCase):
    def test_put_list_approve_claim_sent_render(self) -> None:
        code, out, err = self.put(card("123"))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["written"], ["123"])
        stored = self.read("123")
        self.assertEqual(stored["status"], "pending")
        self.assertEqual(stored["version"], 1)
        self.assertIsNone(stored["edited"])
        self.assertEqual(stored["note"], "")

        code, out, _ = self.desk_args("list", "--status", "pending")
        self.assertEqual(code, 0)
        self.assertIn("123", out)
        self.assertIn("answer the report", out)

        code, out, _ = self.desk_args("list", "--status", "sent")
        self.assertEqual(code, 0)
        self.assertIn("no cards", out)

        code, out, err = self.desk_args("approve", "123", "--note", "shorter please")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("123")["status"], "approved")
        self.assertEqual(self.read("123")["note"], "shorter please")
        self.assertEqual(self.read("123")["version"], 2)

        code, out, err = self.desk_args("claim", "123")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("123")["status"], "sending")

        code, out, err = self.desk_args("sent", "123", "--url", "https://github.com/owner/myapp/issues/123#issuecomment-1")
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["status"], "sent")
        self.assertEqual(stored["sentUrl"], "https://github.com/owner/myapp/issues/123#issuecomment-1")
        self.assertTrue(stored["sentAt"])

        code, out, _ = self.desk_args("render")
        self.assertEqual(code, 0)
        page = (self.desk / "index.html").read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", page)
        self.assertIn("Thanks, this is fixed by the next release.", page)
        self.assertIn("Sent", page)

    def test_approve_with_an_edited_file_replaces_the_draft_on_the_page(self) -> None:
        self.put(card("123"))
        edited = self.desk / "edited.md"
        edited.write_text("A shorter answer.", encoding="utf-8")
        code, _, err = self.desk_args("approve", "123", "--edited-file", str(edited))
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["edited"], "A shorter answer.")
        self.assertEqual(stored["draft"], "Thanks, this is fixed by the next release.")
        self.desk_args("render")
        page = (self.desk / "index.html").read_text(encoding="utf-8")
        self.assertIn("A shorter answer.", page)
        self.assertNotIn("fixed by the next release", page)

    def test_put_accepts_a_card_file_with_a_utf8_bom(self) -> None:
        path = self.desk.parent / "card.json"
        path.write_text(json.dumps(card("bom-1")), encoding="utf-8-sig")
        self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
        code, out, err = self.desk_args("put", "--file", str(path))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["written"], ["bom-1"])
        self.assertEqual(self.read("bom-1")["draft"], "Thanks, this is fixed by the next release.")

        # Piped stdin carrying a UTF-8 BOM parses identically
        code, out, err = self.put("\ufeff" + json.dumps(card("bom-stdin")))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["written"], ["bom-stdin"])

    def test_approve_accepts_an_edited_file_with_a_utf8_bom(self) -> None:
        self.put(card("123"))
        edited = self.desk.parent / "edited.md"
        edited.write_text("A shorter answer.", encoding="utf-8-sig")
        code, _, err = self.desk_args("approve", "123", "--edited-file", str(edited))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("123")["edited"], "A shorter answer.")

    def test_json_on_disk_round_trips(self) -> None:
        payload = card("pr-9", kind="pr", verdict="merge", then="merge", headSha="abc123", order=4)
        self.put(payload)
        stored = self.read("pr-9")
        for key, value in payload.items():
            self.assertEqual(stored[key], value, key)
        self.assertEqual(stored["order"], 4)
        self.assertEqual(stored["then"], "merge")
        code, out, _ = self.desk_args("show", "pr-9")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), stored)

    def test_put_accepts_an_array_and_jsonl(self) -> None:
        code, out, err = self.put([card("1"), card("2")])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["count"], 2)
        self.assertEqual(self.read("1")["status"], "pending")

        text = "\n".join(json.dumps(card(str(n))) for n in (3, 4))
        code, out, err = self.put(text)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["written"], ["3", "4"])

    def test_put_keeps_unknown_fields(self) -> None:
        payload = card("1", maintainerNote="keep me", extra={"nested": [1, 2]})
        self.put(payload)
        stored = self.read("1")
        self.assertEqual(stored["maintainerNote"], "keep me")
        self.assertEqual(stored["extra"], {"nested": [1, 2]})

    def test_put_rejects_an_unknown_verdict(self) -> None:
        code, _, err = self.put(card("1", verdict="shrug"))
        self.assertEqual(code, 2)
        self.assertIn("verdict must be one of", err)

    def test_put_requires_head_sha_for_a_merge(self) -> None:
        code, _, err = self.put(card("1", then="merge"))
        self.assertEqual(code, 2)
        self.assertIn("needs headSha", err)


class HumanGateTests(DeskTestCase):
    def test_put_refuses_to_clobber_an_approved_card(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        code, _, err = self.put(card("123", draft="a different draft"))
        self.assertEqual(code, 3)
        self.assertIn("approved", err)
        self.assertEqual(self.read("123")["draft"], "Thanks, this is fixed by the next release.")
        self.assertEqual(self.read("123")["status"], "approved")

    def test_put_refuses_to_clobber_a_sent_card(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        self.desk_args("claim", "123")
        self.desk_args("sent", "123", "--url", "https://example.invalid/1")
        code, _, err = self.put(card("123", draft="clobbered"))
        self.assertEqual(code, 3)
        self.assertIn("sent", err)
        self.assertEqual(self.read("123")["status"], "sent")
        self.assertEqual(self.read("123")["draft"], "Thanks, this is fixed by the next release.")

    def test_put_refuses_to_clobber_a_sending_card(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        self.desk_args("claim", "123")
        code, _, err = self.put(card("123"))
        self.assertEqual(code, 3)
        self.assertEqual(self.read("123")["status"], "sending")

    def test_put_refuses_to_resurrect_a_dropped_card_without_replace(self) -> None:
        self.put(card("123"))
        self.desk_args("drop", "123", "--reason", "won't reply")
        code, _, err = self.put(card("123", draft="resurrected"))
        self.assertEqual(code, 3)
        self.assertIn("dropped", err)
        self.assertEqual(self.read("123")["status"], "dropped")

        # --replace still overrides explicitly
        code, _, err = self._put_replace(card("123", draft="forced"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("123")["status"], "pending")

    def test_put_refresh_drops_prior_lifecycle_timestamps_and_approve_appends_note(self) -> None:
        self.put(card("123", customMeta="keep"))
        self.desk_args("note", "123", "first note")
        self.desk_args("approve", "123", "--note", "second note")
        self.assertEqual(self.read("123")["note"], "first note\nsecond note")
        self.desk_args("stale", "123", "--reason", "thread moved")
        self.assertIn("approvedAt", self.read("123"))
        self.assertIn("staleAt", self.read("123"))

        code, _, err = self.put(card("123", draft="refreshed"))
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["status"], "pending")
        self.assertEqual(stored["customMeta"], "keep")
        self.assertEqual(stored["note"], "first note\nsecond note")
        for ts_key in ("approvedAt", "claimedAt", "staleAt", "droppedAt"):
            self.assertNotIn(ts_key, stored)

    def test_replace_overwrites_and_bumps_the_version(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        code, _, err = self._put_replace(card("123", draft="rewritten"))
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["draft"], "rewritten")
        self.assertEqual(stored["status"], "pending")
        self.assertEqual(stored["version"], 3)

    def _put_replace(self, payload: object) -> tuple[int, str, str]:
        return run_desk_stdin(
            json.dumps(payload), "--state", str(self.desk), "put", "--file", "-", "--replace"
        )

    def test_put_may_replace_a_pending_card(self) -> None:
        self.put(card("123"))
        code, _, err = self.put(card("123", draft="second draft"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("123")["draft"], "second draft")
        self.assertEqual(self.read("123")["version"], 2)

    def test_claim_refuses_a_pending_card(self) -> None:
        self.put(card("123"))
        code, _, err = self.desk_args("claim", "123")
        self.assertEqual(code, 3)
        self.assertIn("not approved", err)
        self.assertEqual(self.read("123")["status"], "pending")

    def test_claim_refuses_a_second_claim(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        self.assertEqual(self.desk_args("claim", "123")[0], 0)
        code, _, err = self.desk_args("claim", "123")
        self.assertEqual(code, 3)
        self.assertIn("already sending", err)
        self.assertEqual(self.read("123")["status"], "sending")

    def test_claim_refuses_while_another_tick_holds_the_claim_lock(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        held = lockfile.acquire(self.desk, "claim-123", stale_seconds=3600)
        self.assertTrue(held["ok"])
        code, _, err = self.desk_args("claim", "123")
        self.assertEqual(code, 3)
        self.assertIn("claimed by another tick", err)
        self.assertEqual(self.read("123")["status"], "approved")

    def test_approve_refuses_a_card_that_is_not_pending_or_stale(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        code, _, err = self.desk_args("approve", "123")
        self.assertEqual(code, 3)
        self.assertIn("only a human moves pending or stale", err)

    def test_sent_refuses_a_card_that_was_never_claimed(self) -> None:
        self.put(card("123"))
        code, _, err = self.desk_args("sent", "123", "--url", "https://example.invalid/1")
        self.assertEqual(code, 3)
        self.assertIn("not sending", err)
        # An approved-but-unclaimed card must also be refused by sent
        self.desk_args("approve", "123")
        code, _, err = self.desk_args("sent", "123", "--url", "https://example.invalid/1")
        self.assertEqual(code, 3)
        self.assertIn("not sending", err)

    def test_put_preserves_maintainer_note_and_unknown_fields_on_pending_card(self) -> None:
        self.put(card("123", customMeta={"k": 1}))
        self.desk_args("note", "123", "keep it brief")
        code, _, err = self.put(card("123", draft="shorter draft"))
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["draft"], "shorter draft")
        self.assertEqual(stored["note"], "keep it brief")
        self.assertEqual(stored["customMeta"], {"k": 1})

    def test_put_rejects_colliding_sanitized_ids_in_batch(self) -> None:
        code, _, err = self.put([card("foo/1"), card("foo-1")])
        self.assertEqual(code, 2)
        self.assertIn("collide on filename", err)

    def test_stale_with_draft_rewrites_draft_and_clears_edited(self) -> None:
        self.put(card("123", createdAt="2026-01-01T00:00:00Z"))
        edited = self.desk / "e.md"
        edited.write_text("old edit", encoding="utf-8")
        self.desk_args("approve", "123", "--edited-file", str(edited))
        code, _, err = self.desk_args("stale", "123", "--reason", "new comment", "--draft", "fresh reply")
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["status"], "stale")
        self.assertEqual(stored["draft"], "fresh reply")
        self.assertIsNone(stored["edited"])
        self.assertNotEqual(stored["createdAt"], "2026-01-01T00:00:00Z")

    def test_negative_gc_days_and_stale_seconds_rejected(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        self.assertEqual(self.desk_args("claim", "123", "--stale-seconds", "-1")[0], 2)
        self.assertEqual(self.desk_args("gc", "--older-than-days", "-1")[0], 2)

    def test_render_displays_send_with_then_head_sha_edited_and_unknown_status(self) -> None:
        self.put(
            card(
                "pr-9",
                kind="pr",
                verdict="merge",
                sendWith="fix-pr",
                then="merge",
                headSha="abcdef1234567890",
                edited="maintainer edited text",
            )
        )
        # Write a hand-edited card with an unknown status to verify render doesn't silently hide it
        (self.desk / "odd.json").write_text(
            json.dumps({"id": "odd", "status": "custom-weird", "draft": "visible"}), encoding="utf-8"
        )
        code, _, err = self.desk_args("render")
        self.assertEqual(code, 0, err)
        page = (self.desk / "index.html").read_text(encoding="utf-8")
        self.assertIn("fix-pr", page)
        self.assertIn("then:merge", page)
        self.assertIn("head abcdef123456", page)
        self.assertIn("edited draft", page)
        self.assertIn("Other (custom-weird)", page)
        self.assertIn("visible", page)


class StaleAndDropTests(DeskTestCase):
    def test_stale_sets_the_reason_and_goes_back_to_the_maintainer(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        code, out, err = self.desk_args("stale", "123", "--reason", "reporter answered first")
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["status"], "stale")
        self.assertEqual(stored["staleReason"], "reporter answered first")
        self.assertTrue(stored["staleAt"])

        code, _, err = self.desk_args("approve", "123")
        self.assertEqual(code, 0, err)
        self.assertIsNone(self.read("123")["staleReason"])

    def test_a_stale_card_must_be_reapproved_before_claim(self) -> None:
        self.put(card("123"))
        self.desk_args("approve", "123")
        self.desk_args("stale", "123", "--reason", "thread moved")
        code, _, err = self.desk_args("claim", "123")
        self.assertEqual(code, 3)
        self.assertIn("not approved", err)
        self.assertEqual(self.read("123")["status"], "stale")

        code, _, err = self.desk_args("approve", "123")
        self.assertEqual(code, 0, err)
        code, _, err = self.desk_args("claim", "123")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("123")["status"], "sending")

    def test_stale_refuses_pending_dropped_and_sent_cards(self) -> None:
        self.put(card("p"))
        code, _, _ = self.desk_args("stale", "p", "--reason", "not approved yet")
        self.assertEqual(code, 3)
        self.assertEqual(self.read("p")["status"], "pending")

        self.desk_args("drop", "p", "--reason", "nope")
        code, _, _ = self.desk_args("stale", "p", "--reason", "cannot revive dropped")
        self.assertEqual(code, 3)

        self.put(card("123"))
        self.desk_args("approve", "123")
        self.desk_args("claim", "123")
        self.desk_args("sent", "123", "--url", "https://example.invalid/1")
        code, _, err = self.desk_args("stale", "123", "--reason", "too late")
        self.assertEqual(code, 3)

    def test_put_batch_is_atomic_on_state_refusal_and_reads_bom_cards(self) -> None:
        self.put(card("locked"))
        self.desk_args("approve", "locked")
        # Rewrite approved card with a Windows UTF-8 BOM
        locked_path = self.desk / "locked.json"
        locked_path.write_text("\ufeff" + locked_path.read_text(encoding="utf-8"), encoding="utf-8")

        # Batch puts a new card then tries to overwrite the BOM-encoded approved card
        code, _, _ = self.put([card("new-one"), card("locked", draft="overwrite")])
        self.assertEqual(code, 3)
        self.assertFalse((self.desk / "new-one.json").exists())
        self.assertEqual(self.read("locked")["status"], "approved")

    def test_render_shows_verdict_label_fix_url_and_skips_zero_number(self) -> None:
        self.put(
            card(
                "lessons-2026-10-14",
                kind="pr",
                repo="owner/myapp",
                number=0,
                url="https://example.invalid/pull/9",
                verdict="reply",
                verdictLabel="Lessons",
                fix={"branch": "chore/lessons", "commit": "abc123", "run": ["pytest"], "notRun": ["e2e"]},
            )
        )
        code, _, err = self.desk_args("render")
        self.assertEqual(code, 0, err)
        page = (self.desk / "index.html").read_text(encoding="utf-8")
        self.assertIn(">Lessons<", page)
        self.assertNotIn("owner/myapp#0", page)
        self.assertIn("chore/lessons @ abc123", page)
        self.assertIn("pytest", page)
        self.assertIn("e2e", page)
        self.assertIn('href="https://example.invalid/pull/9"', page)

    def test_drop_records_the_reason(self) -> None:
        self.put(card("123"))
        code, out, err = self.desk_args("drop", "123", "--reason", "duplicate")
        self.assertEqual(code, 0, err)
        stored = self.read("123")
        self.assertEqual(stored["status"], "dropped")
        self.assertEqual(stored["staleReason"], "duplicate")

    def test_note_appends_without_changing_the_status(self) -> None:
        self.put(card("123"))
        self.desk_args("note", "123", "say what happens next")
        self.desk_args("note", "123", "and keep it short")
        stored = self.read("123")
        self.assertEqual(stored["status"], "pending")
        self.assertEqual(stored["note"], "say what happens next\nand keep it short")

    def test_missing_card_is_a_usage_error(self) -> None:
        code, _, err = self.desk_args("show", "nope")
        self.assertEqual(code, 2)
        self.assertIn("no card nope", err)

    def test_corrupt_card_refuses_silent_overwrite_and_reports_unreadable(self) -> None:
        corrupt_path = self.desk / "123.json"
        corrupt_path.write_text('{"id": "123", "status": "approved", ', encoding="utf-8")

        # show and approve report unreadable JSON rather than claiming the card is absent
        code, _, err = self.desk_args("show", "123")
        self.assertEqual(code, 2)
        self.assertIn("unreadable", err)
        code, _, err = self.desk_args("approve", "123")
        self.assertEqual(code, 2)
        self.assertIn("unreadable", err)

        # put without --replace must not silently clobber a corrupt card file
        code, _, err = self.put(card("123", draft="overwritten"))
        self.assertEqual(code, 2)
        self.assertIn("unreadable", err)
        self.assertIn("approved", corrupt_path.read_text(encoding="utf-8"))

        # put --replace explicitly recovers the corrupt file
        code, _, err = run_desk_stdin(
            json.dumps(card("123", draft="recovered")),
            "--state", str(self.desk), "put", "--file", "-", "--replace",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(self.read("123")["draft"], "recovered")

        # JSON null and other non-object payloads must fail closed rather than look absent
        for raw in ("null\n", "[1, 2]\n"):
            with self.subTest(raw=raw.strip()):
                corrupt_path.write_text(raw, encoding="utf-8")
                code, _, err = self.desk_args("show", "123")
                self.assertEqual(code, 2)
                self.assertIn("not a JSON object", err)
                self.assertNotIn("no card 123", err)
                code, _, err = self.desk_args("approve", "123")
                self.assertEqual(code, 2)
                self.assertIn("not a JSON object", err)
                code, _, err = self.put(card("123", draft="overwritten"))
                self.assertEqual(code, 2)
                self.assertIn("not a JSON object", err)
                self.assertEqual(corrupt_path.read_text(encoding="utf-8"), raw)
                code, _, err = run_desk_stdin(
                    json.dumps(card("123", draft="recovered-non-object")),
                    "--state", str(self.desk), "put", "--file", "-", "--replace",
                )
                self.assertEqual(code, 0, err)
                self.assertEqual(self.read("123")["draft"], "recovered-non-object")


class RenderTests(DeskTestCase):
    def test_render_groups_cards_and_escapes_the_draft(self) -> None:
        self.put(
            [
                card("1", draft="<script>alert(1)</script>"),
                card("2", status="pending"),
                card("3", status="approved"),
                card("4", status="sending"),
                card("5", status="sent", sentUrl="https://example.invalid/5", sentAt="2026-10-14T07:00:00Z"),
                card("6", status="stale", staleReason="thread moved"),
            ]
        )
        code, out, err = self.desk_args("render")
        self.assertEqual(code, 0, err)
        page = (self.desk / "index.html").read_text(encoding="utf-8")
        self.assertIn("Waiting for you", page)
        self.assertIn("Stale: the thread moved", page)
        self.assertIn("Approved, waiting for a tick", page)
        self.assertIn("Mid-send: a tick died", page)
        self.assertIn("Sent", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("6 card(s)", page)
        self.assertIn("thread moved", page)
        self.assertIn("https://example.invalid/5", page)

    def test_render_with_no_cards_says_so(self) -> None:
        code, out, err = self.desk_args("render")
        self.assertEqual(code, 0, err)
        page = (self.desk / "index.html").read_text(encoding="utf-8")
        self.assertIn("No cards.", page)


class GcTests(DeskTestCase):
    def test_gc_moves_only_old_sent_and_dropped_cards(self) -> None:
        self.put(
            [
                card("old-sent", status="sent", sentAt="2020-01-01T00:00:00Z"),
                card("new-sent", status="sent", sentAt=lockfile.iso(lockfile.utc_now())),
                card("old-dropped", status="dropped", droppedAt="2020-01-01T00:00:00Z"),
                card("still-pending", status="pending"),
            ]
        )
        code, out, err = self.desk_args("gc", "--older-than-days", "7")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(json.loads(out)["archived"]), ["old-dropped", "old-sent"])
        archive = self.desk / "archive"
        self.assertTrue((archive / "old-sent.json").is_file())
        self.assertTrue((archive / "old-dropped.json").is_file())
        self.assertFalse((archive / "new-sent.json").exists())
        self.assertTrue((self.desk / "still-pending.json").is_file())
        self.assertTrue((self.desk / "new-sent.json").is_file())

    def test_gc_ignores_cards_whose_status_is_not_terminal(self) -> None:
        self.put(card("1", status="approved", createdAt="2020-01-01T00:00:00Z"))
        code, out, err = self.desk_args("gc", "--older-than-days", "1")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["count"], 0)
        self.assertTrue((self.desk / "1.json").is_file())

    def test_gc_handles_renamed_card_file_and_ignores_empty_id_json(self) -> None:
        (self.desk / "stray-empty.json").write_text(
            json.dumps({"id": "", "status": "sent", "sentAt": "2020-01-01T00:00:00Z"}),
            encoding="utf-8",
        )
        (self.desk / "renamed.json").write_text(
            json.dumps(card("old-1", status="sent", sentAt="2020-01-01T00:00:00Z")),
            encoding="utf-8",
        )
        code, out, err = self.desk_args("gc", "--older-than-days", "7")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["archived"], ["old-1"])
        self.assertTrue((self.desk / "archive" / "renamed.json").is_file())
        self.assertTrue((self.desk / "stray-empty.json").is_file())

    def test_put_rejects_non_scalar_or_boolean_card_ids(self) -> None:
        for bad_id in (True, False, ["a"], {"k": "v"}, "", "   ", None):
            with self.subTest(bad_id=bad_id):
                code, _, err = self.put({"id": bad_id, "draft": "nope"})
                self.assertEqual(code, 2, (bad_id, err))
                self.assertIn("string or integer id", err)
        self.assertEqual(list(self.desk.glob("*.json")), [])

        # Valid string and integer IDs round-trip cleanly through put and list.
        code, _, err = self.put([card("ok-1"), {"id": 42, "draft": "numeric"}])
        self.assertEqual(code, 0, err)
        code, out, err = self.desk_args("list", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(str(item["id"]) for item in json.loads(out)), ["42", "ok-1"])


class DeskLocationTests(unittest.TestCase):
    def test_state_defaults_to_the_repo_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            state = root / "state"
            (root / ".loop").mkdir()
            (root / ".loop" / "config.json").write_text(
                json.dumps({"stateDir": str(state)}), encoding="utf-8"
            )
            resolved = desk.resolve_desk(None, root)
            self.assertEqual(resolved, state / "desk")

    def test_loop_state_environment_is_the_last_resort(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            previous = os.environ.get("LOOP_STATE")
            os.environ["LOOP_STATE"] = str(root / "envstate")
            try:
                self.assertEqual(desk.resolve_desk(None, root), root / "envstate" / "desk")
            finally:
                if previous is None:
                    os.environ.pop("LOOP_STATE", None)
                else:
                    os.environ["LOOP_STATE"] = previous

    def test_without_any_hint_it_is_a_usage_error(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            previous = os.environ.pop("LOOP_STATE", None)
            try:
                with self.assertRaises(desk.UsageError):
                    desk.resolve_desk(None, root)
            finally:
                if previous is not None:
                    os.environ["LOOP_STATE"] = previous


class UnitTests(unittest.TestCase):
    def test_normalize_fills_the_contract_defaults(self) -> None:
        normalized = desk.normalize_card({"id": "1"})
        self.assertEqual(normalized["kind"], "issue")
        self.assertEqual(normalized["status"], "pending")
        self.assertEqual(normalized["sendWith"], "next-tick")
        self.assertIsNone(normalized["then"])
        self.assertIsNone(normalized["edited"])
        self.assertEqual(normalized["note"], "")
        self.assertEqual(normalized["version"], 1)
        self.assertTrue(normalized["createdAt"])

    def test_render_page_is_deterministic(self) -> None:
        cards = [desk.normalize_card({"id": "1", "draft": "hello"})]
        self.assertEqual(desk.render_page(cards), desk.render_page(cards))


if __name__ == "__main__":
    unittest.main()
