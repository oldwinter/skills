#!/usr/bin/env python3
"""The Reply Desk: JSON cards in the state directory, rendered to static HTML.

Every outbound action a loop wants to take exists first as a card. A human
moves a card from ``pending`` (or ``stale``) to ``approved``; only then may a
loop ``claim`` it, which flips it to ``sending`` under an exclusive lock, do the
network call, and record ``sent``. The gate is the state machine, not the
rendered page: the page is how the human reads the drafts.

Exit codes: ``0`` ok, ``2`` usage or config error, ``3`` refused by state.

Standard library only; Windows and POSIX.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lockfile  # noqa: E402
import loop_common  # noqa: E402

EXIT_OK = loop_common.EXIT_OK
EXIT_USAGE = loop_common.EXIT_USAGE
EXIT_STATE = loop_common.EXIT_STATE

STATUSES = ("pending", "approved", "sending", "sent", "stale", "dropped")
HUMAN_STATUSES = ("pending", "stale")
LOCKED_BY_PUT = ("approved", "sending", "sent", "dropped")
LIFECYCLE_TIMESTAMPS = frozenset({"approvedAt", "claimedAt", "staleAt", "droppedAt"})
CLAIMABLE = ("approved",)
STALEABLE = ("approved", "sending")
KINDS = ("issue", "pr", "social")
VERDICTS = ("reply", "close", "merge", "request-changes", "retitle")
SEND_WITH = ("next-tick", "fix-pr")
THEN = (None, "close", "merge")
DEFAULT_STALE_SECONDS = 900
DEFAULT_GC_DAYS = 7

CARD_DEFAULTS: dict = {
    "id": None,
    "kind": "issue",
    "repo": None,
    "number": None,
    "where": None,
    "url": None,
    "title": "",
    "author": "",
    "lastComment": None,
    "verdict": "reply",
    "verdictLabel": "",
    "summary": "",
    "decision": None,
    "fix": None,
    "sendWith": "next-tick",
    "then": None,
    "headSha": None,
    "newTitle": None,
    "draft": "",
    "edited": None,
    "note": "",
    "status": "pending",
    "staleReason": None,
    "order": 0,
    "createdAt": None,
    "sentAt": None,
    "sentUrl": None,
    "version": 1,
}

GROUP_ORDER = ("pending", "stale", "approved", "sending", "sent", "dropped")
GROUP_TITLES = {
    "pending": "Waiting for you",
    "stale": "Stale: the thread moved",
    "approved": "Approved, waiting for a tick",
    "sending": "Mid-send: a tick died",
    "sent": "Sent",
    "dropped": "Dropped",
}

_PAGE_CSS = """\
:root { color-scheme: light dark; }
body { font: 15px/1.5 system-ui, sans-serif; margin: 0; padding: 1.5rem; max-width: 60rem; }
h1 { font-size: 1.4rem; margin: 0 0 .25rem; }
h2 { font-size: 1.05rem; margin: 2rem 0 .5rem; border-bottom: 1px solid currentColor; padding-bottom: .25rem; }
.meta { opacity: .7; font-size: .85rem; }
.card { border: 1px solid currentColor; border-radius: .5rem; padding: .75rem 1rem; margin: .75rem 0; }
.card h3 { margin: 0 0 .25rem; font-size: 1rem; }
pre { white-space: pre-wrap; background: rgba(127,127,127,.15); padding: .6rem; border-radius: .35rem; }
.row { display: flex; gap: .75rem; flex-wrap: wrap; font-size: .85rem; opacity: .85; }
.draft { border-left: 3px solid currentColor; padding-left: .6rem; }
.tag { border: 1px solid currentColor; border-radius: 1rem; padding: 0 .5rem; font-size: .75rem; }"""


class StateRefusal(Exception):
    """The card state refuses the operation (exit code 3)."""


UsageError = loop_common.LoopUsageError
_MISSING = object()


def now_iso() -> str:
    return lockfile.iso(lockfile.utc_now())


def _safe_int(value: object, default: int, *, minimum: int | None = None) -> int:
    try:
        parsed = int(value) if value is not None else default  # type: ignore[arg-type]
    except (TypeError, ValueError):
        parsed = default
    if minimum is not None and parsed < minimum:
        return minimum
    return parsed


def _require_non_negative(value: int, flag_name: str) -> None:
    if value < 0:
        raise UsageError(f"{flag_name} must be >= 0 (got {value})")


# --------------------------------------------------------------------------
# desk location
# --------------------------------------------------------------------------


def resolve_desk(state_arg: str | None, repo_root: Path) -> Path:
    """``--state`` wins, then the repo config's stateDir/desk, then ``$LOOP_STATE/desk``."""
    if state_arg:
        return loop_common.expand_state_dir(state_arg)
    try:
        state_dir = loop_common.resolve_state_dir(None, repo_root, walk_parents=False)
    except loop_common.LoopFileError as error:
        raise UsageError(f"invalid .loop/config.json: {error}") from error
    if state_dir is not None:
        return state_dir / "desk"
    raise UsageError(
        "no desk: pass --state, or run loopkit.py init to write .loop/config.json, "
        "or set LOOP_STATE"
    )


# --------------------------------------------------------------------------
# card storage & locked mutations
# --------------------------------------------------------------------------


def card_path(desk: Path, card_id: str) -> Path:
    safe = loop_common.sanitize_filename_token(str(card_id), label="card id")
    return Path(desk) / f"{safe}.json"


def _is_valid_card_id(raw_id: object) -> bool:
    return isinstance(raw_id, (str, int)) and not isinstance(raw_id, bool) and bool(str(raw_id).strip())


def normalize_card(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise UsageError("a card must be a JSON object")
    card = dict(CARD_DEFAULTS)
    card.update(raw)
    if not _is_valid_card_id(card.get("id")):
        raise UsageError("a card needs a non-empty string or integer id")
    # Validate id filename token early
    loop_common.sanitize_filename_token(str(card["id"]), label="card id")
    if card["kind"] not in KINDS:
        raise UsageError(f"card {card['id']}: kind must be one of {', '.join(KINDS)}")
    if card["verdict"] not in VERDICTS:
        raise UsageError(f"card {card['id']}: verdict must be one of {', '.join(VERDICTS)}")
    if card["sendWith"] not in SEND_WITH:
        raise UsageError(f"card {card['id']}: sendWith must be one of {', '.join(SEND_WITH)}")
    if card["then"] not in THEN:
        raise UsageError(f"card {card['id']}: then must be null, close or merge")
    if card["status"] not in STATUSES:
        raise UsageError(f"card {card['id']}: status must be one of {', '.join(STATUSES)}")
    if card["then"] == "merge" and not card.get("headSha"):
        raise UsageError(f"card {card['id']}: then=merge needs headSha")
    if not card.get("createdAt"):
        card["createdAt"] = now_iso()
    card["version"] = _safe_int(card.get("version"), 1, minimum=1)
    card["order"] = _safe_int(card.get("order"), 0)
    return card


def load_card(desk: Path, card_id: str) -> dict:
    path = card_path(desk, card_id)
    try:
        payload = loop_common.read_json_strict(path, _MISSING)
    except loop_common.LoopFileError as error:
        raise UsageError(f"card {card_id} is unreadable: {error}") from error
    if payload is _MISSING:
        raise UsageError(f"no card {card_id} in {desk}")
    if not isinstance(payload, dict):
        raise UsageError(f"card {card_id} in {desk} is not a JSON object")
    return payload


def save_card(desk: Path, card: dict) -> None:
    lockfile.write_json(card_path(desk, card["id"]), card)


def _mutate_card(
    desk: Path,
    card_id: str,
    mutator: Callable[[dict], None],
    *,
    stale_seconds: int = DEFAULT_STALE_SECONDS,
    busy_message: str | None = None,
) -> dict:
    """Serialize a read-modify-write on one card under an exclusive lock and bump version."""
    _require_non_negative(stale_seconds, "--stale-seconds")
    desk = Path(desk)
    desk.mkdir(parents=True, exist_ok=True)
    # Validate card_id before acquiring a lock file
    card_path(desk, card_id)
    lock_name = f"claim-{card_id}"
    taken = lockfile.acquire(desk, lock_name, stale_seconds=stale_seconds)
    if not taken["ok"]:
        msg = busy_message or f"{card_id} is locked by another writer ({taken['reason']})"
        raise StateRefusal(msg)
    try:
        card = load_card(desk, card_id)
        mutator(card)
        card["version"] = _safe_int(card.get("version"), 1, minimum=1) + 1
        save_card(desk, card)
        return card
    finally:
        lockfile.release(desk, lock_name, token=taken.get("token"))


def _reconfigure_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _iter_card_files(desk: Path, statuses: tuple[str, ...] | None = None) -> list[tuple[Path, dict]]:
    if not Path(desk).is_dir():
        return []
    items: list[tuple[Path, dict]] = []
    for path in sorted(Path(desk).glob("*.json")):
        payload = lockfile.read_json(path)
        if not isinstance(payload, dict):
            continue
        if not _is_valid_card_id(payload.get("id")):
            continue
        if statuses is not None and payload.get("status") not in statuses:
            continue
        items.append((path, payload))
    items.sort(key=lambda item: (_safe_int(item[1].get("order"), 0), str(item[1].get("id"))))
    return items


def read_cards(desk: Path, statuses: tuple[str, ...] | None = None) -> list[dict]:
    return [card for _, card in _iter_card_files(desk, statuses)]


def parse_cards(text: str) -> list[dict]:
    """Accept one card object, an array of cards, or one card per JSON line."""
    text = text.lstrip("\ufeff").strip()
    if not text:
        raise UsageError("no card data on stdin")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict):
        return [normalize_card(payload)]
    if isinstance(payload, list):
        return [normalize_card(item) for item in payload]
    cards: list[dict] = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            cards.append(normalize_card(json.loads(line)))
        except json.JSONDecodeError as error:
            raise UsageError(f"line {number} is not JSON: {error}") from error
    if not cards:
        raise UsageError("no cards found in the input")
    return cards


def read_text_file(path: str) -> str:
    """Read a hand-editable UTF-8/UTF-8-BOM text file."""
    try:
        return loop_common.read_text_strict(Path(path))
    except loop_common.LoopFileError as error:
        raise UsageError(f"cannot read {error}") from error


def read_input(path_arg: str | None) -> str:
    if path_arg in (None, "-"):
        return sys.stdin.read()
    return read_text_file(path_arg)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


def cmd_put(desk: Path, args: argparse.Namespace) -> int:
    cards = parse_cards(read_input(args.file))
    desk = Path(desk)
    desk.mkdir(parents=True, exist_ok=True)

    # Detect distinct card IDs that collide on the same sanitized filename.
    path_to_id: dict[Path, str] = {}
    unique_ids: list[str] = []
    for card in cards:
        cid = str(card["id"])
        target = card_path(desk, cid)
        prev_id = path_to_id.get(target)
        if prev_id is not None and prev_id != cid:
            raise UsageError(
                f"card ids {prev_id!r} and {cid!r} collide on filename {target.name}"
            )
        if prev_id is None:
            path_to_id[target] = cid
            unique_ids.append(cid)

    # Acquire per-card locks in deterministic sorted order to prevent concurrent
    # races with approve/drop/note/claim/stale while avoiding deadlocks.
    held_locks: list[tuple[str, str | None]] = []
    try:
        for cid in sorted(unique_ids):
            lock_name = f"claim-{cid}"
            taken = lockfile.acquire(desk, lock_name, stale_seconds=DEFAULT_STALE_SECONDS)
            if not taken["ok"]:
                raise StateRefusal(f"{cid} is locked by another writer ({taken['reason']})")
            held_locks.append((lock_name, taken.get("token")))

        # Pre-validate the entire batch before writing any card so a StateRefusal
        # never leaves partial writes behind.
        staged: list[dict] = []
        prior_by_path: dict[Path, dict] = {}
        for card in cards:
            cid = str(card["id"])
            target = card_path(desk, cid)
            existing = prior_by_path.get(target)
            if existing is None:
                if args.replace:
                    on_disk = lockfile.read_json(target)
                    if isinstance(on_disk, dict):
                        existing = on_disk
                else:
                    try:
                        on_disk = loop_common.read_json_strict(target, _MISSING)
                    except loop_common.LoopFileError as error:
                        raise UsageError(
                            f"{cid} exists on disk but is unreadable ({error}); "
                            "fix it or pass --replace to overwrite it"
                        ) from error
                    if on_disk is not _MISSING and not isinstance(on_disk, dict):
                        raise UsageError(
                            f"{cid} exists on disk but is not a JSON object; "
                            "fix it or pass --replace to overwrite it"
                        )
                    if isinstance(on_disk, dict):
                        existing = on_disk
            if isinstance(existing, dict):
                if existing.get("status") in LOCKED_BY_PUT and not args.replace:
                    raise StateRefusal(
                        f"{cid} is {existing.get('status')}; "
                        "the maintainer's decision stands. Use --replace to overwrite it, "
                        "or draft a follow-up card with a new id."
                    )
                # Preserve maintainer feedback note and unknown extra fields when
                # refreshing a pending/stale card (desk.md contract), without leaking
                # desk-owned lifecycle timestamps from a previous cycle.
                if not args.replace:
                    if not (card.get("note") or "").strip() and (existing.get("note") or "").strip():
                        card["note"] = existing["note"]
                    for key, value in existing.items():
                        if key not in CARD_DEFAULTS and key not in LIFECYCLE_TIMESTAMPS and key not in card:
                            card[key] = value
                card["version"] = _safe_int(existing.get("version"), 1, minimum=1) + 1
            prior_by_path[target] = card
            staged.append(card)

        written: list[str] = []
        for card in staged:
            save_card(desk, card)
            written.append(str(card["id"]))
    finally:
        for lock_name, token in reversed(held_locks):
            lockfile.release(desk, lock_name, token=token)

    print(json.dumps({"written": written, "count": len(written)}, sort_keys=True))
    return EXIT_OK


def cmd_list(desk: Path, args: argparse.Namespace) -> int:
    statuses: tuple[str, ...] | None = None
    if args.status:
        statuses = tuple(part.strip() for part in args.status.split(",") if part.strip())
        unknown = [name for name in statuses if name not in STATUSES]
        if unknown:
            raise UsageError(f"unknown status: {', '.join(unknown)}")
    cards = read_cards(desk, statuses)
    if args.json:
        print(json.dumps(cards, indent=2, sort_keys=True))
        return EXIT_OK
    if not cards:
        print("no cards")
        return EXIT_OK
    for card in cards:
        draft = card.get("edited") if card.get("edited") is not None else (card.get("draft") or "")
        first_line = str(draft).strip().splitlines()[0] if str(draft).strip() else ""
        status_text = str(card.get("status") or "")
        id_text = str(card.get("id") or "")
        kind_text = str(card.get("kind") or "")
        verdict_text = str(card.get("verdict") or "")
        print(
            f"{status_text:9} {id_text:20} {kind_text:6} "
            f"{verdict_text:15} {card.get('summary') or first_line}"
        )
    print(f"{len(cards)} card(s)")
    return EXIT_OK


def cmd_show(desk: Path, args: argparse.Namespace) -> int:
    card = load_card(desk, args.id)
    print(json.dumps(card, indent=2, sort_keys=True))
    return EXIT_OK


def cmd_approve(desk: Path, args: argparse.Namespace) -> int:
    edited_text = read_text_file(args.edited_file) if args.edited_file is not None else None

    def apply(card: dict) -> None:
        status = card.get("status")
        if status not in HUMAN_STATUSES:
            raise StateRefusal(
                f"{args.id} is {status}; only a human moves pending or stale to approved"
            )
        if edited_text is not None:
            card["edited"] = edited_text
        if args.note is not None:
            existing = (card.get("note") or "").strip()
            card["note"] = f"{existing}\n{args.note}".strip() if existing else args.note
        card["status"] = "approved"
        card["staleReason"] = None
        card["approvedAt"] = now_iso()

    _mutate_card(desk, args.id, apply)
    print(f"approved {args.id}")
    return EXIT_OK


def cmd_drop(desk: Path, args: argparse.Namespace) -> int:
    def apply(card: dict) -> None:
        if card.get("status") == "sent":
            raise StateRefusal(f"{args.id} is sent; nothing to drop")
        card["status"] = "dropped"
        if args.reason:
            card["staleReason"] = args.reason
        card["droppedAt"] = now_iso()

    _mutate_card(desk, args.id, apply)
    print(f"dropped {args.id}")
    return EXIT_OK


def cmd_note(desk: Path, args: argparse.Namespace) -> int:
    def apply(card: dict) -> None:
        if card.get("status") == "sent":
            raise StateRefusal(f"{args.id} is sent; notes on sent cards are the nightly review's job")
        existing = (card.get("note") or "").strip()
        card["note"] = f"{existing}\n{args.text}".strip() if existing else args.text

    _mutate_card(desk, args.id, apply)
    print(f"noted {args.id}")
    return EXIT_OK


def cmd_claim(desk: Path, args: argparse.Namespace) -> int:
    """approved -> sending, atomically."""

    def apply(card: dict) -> None:
        status = card.get("status")
        if status == "sending":
            raise StateRefusal(
                f"{args.id} is already sending: a previous tick died mid-send. "
                "Report it and re-read the thread; never resend."
            )
        if status not in CLAIMABLE:
            raise StateRefusal(f"{args.id} is {status}, not approved; claim refuses it")
        card["status"] = "sending"
        card["claimedAt"] = now_iso()

    _mutate_card(
        desk,
        args.id,
        apply,
        stale_seconds=args.stale_seconds,
        busy_message=f"{args.id} is claimed by another tick (held)",
    )
    print(f"claimed {args.id}")
    return EXIT_OK


def cmd_sent(desk: Path, args: argparse.Namespace) -> int:
    def apply(card: dict) -> None:
        if card.get("status") != "sending":
            raise StateRefusal(f"{args.id} is {card.get('status')}, not sending; nothing was sent")
        card["status"] = "sent"
        card["sentAt"] = now_iso()
        card["sentUrl"] = args.url

    _mutate_card(desk, args.id, apply)
    print(f"sent {args.id} {args.url}")
    return EXIT_OK


def cmd_stale(desk: Path, args: argparse.Namespace) -> int:
    if args.draft is not None and args.draft_file is not None:
        raise UsageError("pass either --draft or --draft-file, not both")
    new_draft: str | None = None
    if args.draft_file is not None:
        new_draft = read_text_file(args.draft_file)
    elif args.draft is not None:
        new_draft = args.draft

    def apply(card: dict) -> None:
        status = card.get("status")
        if status not in STALEABLE:
            raise StateRefusal(
                f"{args.id} is {status}; only an approved or sending card can be marked stale"
            )
        now = now_iso()
        card["status"] = "stale"
        card["staleReason"] = args.reason
        card["staleAt"] = now
        if new_draft is not None:
            card["draft"] = new_draft
            card["edited"] = None
            card["createdAt"] = now

    _mutate_card(desk, args.id, apply)
    print(f"stale {args.id}: {args.reason}")
    return EXIT_OK


def cmd_gc(desk: Path, args: argparse.Namespace) -> int:
    _require_non_negative(args.older_than_days, "--older-than-days")
    desk = Path(desk)
    archive = desk / "archive"
    cutoff = lockfile.utc_now() - timedelta(days=args.older_than_days)
    moved: list[str] = []
    for source, card in _iter_card_files(desk, ("sent", "dropped")):
        stamp = card.get("sentAt") or card.get("droppedAt") or card.get("createdAt")
        when = lockfile.parse_iso(str(stamp or ""))
        if when is None or when > cutoff:
            continue
        archive.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(source, archive / source.name)
        except OSError as error:
            raise UsageError(f"cannot archive {card['id']}: {error}") from error
        moved.append(str(card["id"]))
    print(json.dumps({"archived": moved, "count": len(moved)}, sort_keys=True))
    return EXIT_OK


# --------------------------------------------------------------------------
# render
# --------------------------------------------------------------------------


def _safe_http_url(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if val.startswith(("https://", "http://")):
        return val
    return None


def _render_card(card: dict) -> list[str]:
    parts: list[str] = []
    has_edited = card.get("edited") is not None
    draft = card.get("edited") if has_edited else card.get("draft")
    where = card.get("where") or card.get("repo") or ""
    number = card.get("number")
    if number and card.get("repo"):
        where = f"{card['repo']}#{number}"
    badge = card.get("verdictLabel") or card.get("verdict") or ""
    url = _safe_http_url(card.get("url"))
    where_html = (
        f'<a href="{html.escape(url, quote=True)}">{html.escape(str(where or url))}</a>'
        if url
        else html.escape(str(where))
    )
    parts.append('<article class="card">')
    parts.append(f"<h3>{html.escape(str(card.get('title') or card.get('id')))}</h3>")
    row_bits = [
        f'<span class="tag">{html.escape(str(card.get("status")))}</span>',
        f'<span class="tag">{html.escape(str(card.get("kind")))}</span>',
        f'<span class="tag">{html.escape(str(badge))}</span>',
    ]
    if card.get("sendWith") and card.get("sendWith") != "next-tick":
        row_bits.append(f'<span class="tag">{html.escape(str(card["sendWith"]))}</span>')
    if card.get("then"):
        row_bits.append(f'<span class="tag">then:{html.escape(str(card["then"]))}</span>')
    row_bits.extend(
        [
            f'<span>id {html.escape(str(card.get("id")))}</span>',
            f"<span>{where_html}</span>",
            f'<span>author {html.escape(str(card.get("author") or ""))}</span>',
            f'<span>created {html.escape(str(card.get("createdAt") or ""))}</span>',
            f'<span>version {html.escape(str(card.get("version")))}</span>',
        ]
    )
    if card.get("headSha"):
        row_bits.append(f'<span>head {html.escape(str(card["headSha"])[:12])}</span>')
    parts.append('<p class="row">' + "".join(row_bits) + "</p>")

    if card.get("summary"):
        parts.append(f'<p>{html.escape(str(card["summary"]))}</p>')
    if card.get("decision"):
        parts.append(f'<p><strong>Decision:</strong> {html.escape(str(card["decision"]))}</p>')
    if card.get("newTitle"):
        parts.append(f'<p><strong>New title:</strong> {html.escape(str(card["newTitle"]))}</p>')
    fix = card.get("fix")
    if isinstance(fix, dict):
        branch = fix.get("branch") or ""
        commit = fix.get("commit") or ""
        run_list = fix.get("run") if isinstance(fix.get("run"), list) else []
        not_run = fix.get("notRun") if isinstance(fix.get("notRun"), list) else []
        fix_bits = [bit for bit in (branch, commit) if bit]
        if fix_bits:
            parts.append(f'<p><strong>Fix:</strong> {html.escape(" @ ".join(map(str, fix_bits)))}</p>')
        if run_list:
            parts.append(
                f'<p class="meta"><strong>Run:</strong> {html.escape("; ".join(map(str, run_list)))}</p>'
            )
        if not_run:
            parts.append(
                f'<p class="meta"><strong>Not run:</strong> {html.escape("; ".join(map(str, not_run)))}</p>'
            )
    if card.get("staleReason"):
        parts.append(f'<p><strong>Stale:</strong> {html.escape(str(card["staleReason"]))}</p>')
    if card.get("note"):
        parts.append(f'<p><strong>Note:</strong> {html.escape(str(card["note"]))}</p>')
    last = card.get("lastComment")
    if isinstance(last, dict):
        parts.append(
            f'<p class="meta">last comment by {html.escape(str(last.get("author") or ""))} '
            f'at {html.escape(str(last.get("at") or ""))}</p>'
        )
        parts.append(f'<pre>{html.escape(str(last.get("text") or ""))}</pre>')
    draft_label = "edited draft" if has_edited else "draft"
    parts.append(f'<div class="draft"><p class="meta">{draft_label}</p>')
    parts.append(f"<pre>{html.escape(str(draft or ''))}</pre></div>")
    if card.get("sentUrl"):
        sent_safe = _safe_http_url(card["sentUrl"])
        sent_html = (
            f'<a href="{html.escape(sent_safe, quote=True)}">{html.escape(sent_safe)}</a>'
            if sent_safe
            else html.escape(str(card["sentUrl"]))
        )
        parts.append(
            f'<p class="meta">sent at {html.escape(str(card.get("sentAt") or ""))}: {sent_html}</p>'
        )
    parts.append("</article>")
    return parts


def render_page(cards: list[dict]) -> str:
    grouped: dict[str, list[dict]] = {name: [] for name in GROUP_ORDER}
    extra_statuses: list[str] = []
    for card in cards:
        status = str(card.get("status"))
        if status not in grouped:
            grouped[status] = []
            extra_statuses.append(status)
        grouped[status].append(card)
    total = len(cards)
    waiting = len(grouped.get("pending", [])) + len(grouped.get("stale", []))
    parts: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Reply Desk</title>",
        "<style>",
        _PAGE_CSS,
        "</style>",
        "</head>",
        "<body>",
        "<h1>Reply Desk</h1>",
        f'<p class="meta">{total} card(s), {waiting} waiting on you. '
        "Approve, edit or drop a card with <code>desk.py</code>, then run <code>desk.py render</code> again.</p>",
    ]
    if not cards:
        parts.append("<p>No cards. The loops have drafted nothing.</p>")
    for status in (*GROUP_ORDER, *sorted(extra_statuses)):
        group = grouped.get(status) or []
        if not group:
            continue
        title = GROUP_TITLES.get(status, f"Other ({status})")
        parts.append(f"<h2>{html.escape(title)} ({len(group)})</h2>")
        for card in group:
            parts.extend(_render_card(card))
    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def cmd_render(desk: Path, args: argparse.Namespace) -> int:
    desk = Path(desk)
    desk.mkdir(parents=True, exist_ok=True)
    cards = read_cards(desk)
    page = render_page(cards)
    lockfile.write_text(desk / "index.html", page)
    print(f"rendered {len(cards)} card(s) to {desk / 'index.html'}")
    return EXIT_OK


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desk.py",
        description="Reply Desk: the human approval gate for loop outbound actions.",
    )
    parser.add_argument(
        "--state",
        default=None,
        help="desk directory (default: the repo config's stateDir/desk, else $LOOP_STATE/desk)",
    )
    parser.add_argument("--repo-root", default=".", help="repository root used to find .loop/config.json")
    sub = parser.add_subparsers(dest="command", required=True)

    put = sub.add_parser("put", help="write one card, an array of cards, or JSONL")
    put.add_argument("--file", default="-", help="card file, or - for stdin")
    put.add_argument("--replace", action="store_true", help="overwrite a card in approved/sending/sent")
    put.set_defaults(func=cmd_put)

    listing = sub.add_parser("list", help="list cards")
    listing.add_argument("--status", default=None, help="comma-separated statuses")
    listing.add_argument("--json", action="store_true", help="emit JSON")
    listing.set_defaults(func=cmd_list)

    show = sub.add_parser("show", help="print one card as JSON")
    show.add_argument("id")
    show.set_defaults(func=cmd_show)

    approve = sub.add_parser("approve", help="human: pending|stale -> approved")
    approve.add_argument("id")
    approve.add_argument("--edited-file", default=None, help="replace the draft with this file's text")
    approve.add_argument("--note", default=None, help="maintainer feedback for the loop")
    approve.set_defaults(func=cmd_approve)

    drop = sub.add_parser("drop", help="human: stop a card")
    drop.add_argument("id")
    drop.add_argument("--reason", default=None)
    drop.set_defaults(func=cmd_drop)

    note = sub.add_parser("note", help="append maintainer feedback to a card")
    note.add_argument("id")
    note.add_argument("text")
    note.set_defaults(func=cmd_note)

    claim = sub.add_parser("claim", help="loop: approved -> sending, atomic")
    claim.add_argument("id")
    claim.add_argument("--stale-seconds", type=int, default=DEFAULT_STALE_SECONDS)
    claim.set_defaults(func=cmd_claim)

    sent = sub.add_parser("sent", help="loop: sending -> sent, record that the card was posted")
    sent.add_argument("id")
    sent.add_argument("--url", required=True)
    sent.set_defaults(func=cmd_sent)

    stale = sub.add_parser("stale", help="loop: approved|sending -> stale, back to the maintainer")
    stale.add_argument("id")
    stale.add_argument("--reason", required=True)
    stale.add_argument("--draft", default=None, help="optional fresh draft (clears edited and updates createdAt)")
    stale.add_argument("--draft-file", default=None, help="read fresh draft from file")
    stale.set_defaults(func=cmd_stale)

    render = sub.add_parser("render", help="write index.html")
    render.set_defaults(func=cmd_render)

    gc = sub.add_parser("gc", help="move old sent/dropped cards to archive/")
    gc.add_argument("--older-than-days", type=int, default=DEFAULT_GC_DAYS)
    gc.set_defaults(func=cmd_gc)

    return parser


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        desk = resolve_desk(args.state, Path(args.repo_root))
        return int(args.func(desk, args))
    except StateRefusal as error:
        print(f"refused: {error}", file=sys.stderr)
        return EXIT_STATE
    except UsageError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE
    except BrokenPipeError:
        return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
