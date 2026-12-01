"""Status/log formatting, trial verdicts, SVG chart, HTML report, and Markdown summary."""

from __future__ import annotations

import html
import json
from typing import Any, Dict, List, Optional, Set

from autoresearch_lib.common import (
    COUNT_ORDER,
    FAILED,
    RECENT,
    ar_hint,
    fmt,
    gain,
    minutes_left,
    pct,
    short,
    threshold,
)
from autoresearch_lib.state import Session, State, effective


def format_counts(counts: Dict[str, int]) -> str:
    """Format trial status counts in canonical display order."""
    ordered = [f"{counts[k]} {k}" for k in COUNT_ORDER if counts.get(k)]
    extras = [f"{v} {k}" for k, v in counts.items() if k not in COUNT_ORDER and v]
    return ", ".join(ordered + extras)


def format_secondary(metrics: Dict[str, float], baseline_metrics: Optional[Dict[str, float]] = None) -> str:
    base = baseline_metrics or {}
    return "  ".join(
        f"{k} {fmt(v)}" + (f" (base {fmt(base[k])})" if k in base else "")
        for k, v in metrics.items()
    )


def progress_line(state: State, session: Session) -> str:
    _ = session
    assert state.baseline is not None
    parts = [f"{len(state.trials)}" + (f"/{state.max_iterations}" if state.max_iterations else "") + " trials"]
    tally = format_counts(state.counts())
    if tally:
        parts.append(tally)
    left = minutes_left(state.deadline)
    if left is not None:
        parts.append(f"{max(left, 0):.0f} min left")
    parts.append(f"best {fmt(state.best_metric)} ({pct(state.best_metric, state.baseline['metric'])} vs baseline)")
    return " | ".join(parts)


def status_payload(state: State, session: Session) -> Dict[str, Any]:
    assert state.config is not None and state.baseline is not None
    status, reason = effective(state, session)
    config = state.config
    counts = state.counts()
    return {
        "state": status,
        "reason": reason,
        "goal": config["goal"],
        "branch": config["branch"],
        "segment": config["segment"],
        "metric": config["metric"],
        "baseline": state.baseline["metric"],
        "best": state.best_metric,
        "best_commit": state.best_commit,
        "target": state.target,
        "trials": len(state.trials),
        "counts": counts,
        "streak": state.streak(),
        "max_iterations": state.max_iterations,
        "patience": state.patience,
        "deadline": state.deadline,
        "minutes_left": None if state.deadline is None else round(max(minutes_left(state.deadline) or 0, 0), 1),
        "next_run": state.next_run,
        "noise_floor": state.noise_floor(),
    }


def trial_row(trial: Dict[str, Any], notes: Dict[int, List[str]], *, status_override: Optional[str] = None) -> str:
    status = status_override or str(trial["status"])
    value = fmt(trial.get("metric")) if trial.get("metric") is not None else "-"
    change = pct(trial.get("metric"), trial.get("best_before")) if trial.get("metric") is not None else "-"
    text = trial["description"]
    if trial.get("revisits"):
        text = f"[revisits #{trial['revisits']}] {text}"
    if trial["status"] in FAILED and trial.get("reason"):
        text += f" ({trial['reason']})"
    row = f"  #{trial['run']:<4} {status:<13} {value:>14} {change:>9}  {short(trial.get('commit')):<7}  {text}"
    for note in notes.get(trial["run"], []):
        row += f"\n{'':>8}note: {note}"
    return row


def format_status(state: State, session: Session, *, as_json: bool = False) -> str:
    assert state.config is not None and state.baseline is not None
    payload = status_payload(state, session)
    if as_json:
        return json.dumps(payload, indent=2, ensure_ascii=False)
    config = state.config
    metric = config["metric"]
    ar = ar_hint(session.rel(session.launcher))
    lines = [
        f"agent-autoresearch: {config['goal']}",
        (
            f"state {payload['state'].upper()}"
            + (f" ({payload['reason']})" if payload["reason"] else "")
            + f" | branch {config['branch']} | segment {config['segment']}"
        ),
    ]
    target = f" | target {fmt(state.target)}" if state.target is not None else ""
    lines.append(
        f"metric {metric['name']} ({metric['direction']} is better) | baseline {fmt(state.baseline['metric'])} | "
        f"best {fmt(state.best_metric)} ({pct(state.best_metric, state.baseline['metric'])}) @ {short(state.best_commit)}{target}"
    )
    lines.append("progress: " + progress_line(state, session) + f" | {state.streak()} without a keep")
    floor = state.noise_floor()
    if floor is not None:
        lines.append(f"noise floor (MAD): {fmt(floor)}" + (" (deterministic)" if floor == 0 else ""))
    checks = f"`{config['checks']}`" if config.get("checks") else "none"
    lines.append(
        f"measure: `{config['measure']}` x{config['runs']} (timeout {config['timeout']}s, "
        f"min delta {fmt(threshold(config, state.best_metric))}) | checks: {checks}"
    )
    lines.append(f"scope: {', '.join(config['scope'])} | protected: {', '.join(config['protect']) or 'none'}")
    recent = state.trials[-RECENT:]
    if recent:
        lines.append(f"recent trials ({len(recent)} of {len(state.trials)}; full list: {ar} log):")
        for trial in recent:
            lines.append(trial_row(trial, state.notes, status_override=state.effective_status(trial)))
    if session.pending_pid.exists():
        lines.append(f"a detached trial may be running; collect it with `{ar} wait`")
    lines.append(f"files: {session.rel(session.program)} | {session.rel(session.ideas)} | {session.rel(session.log)}")
    if payload["state"] == "active":
        lines.append(f'next: continue the loop: one hypothesis, edit in scope, `{ar} trial --description "..."`.')
    else:
        lines.append(f"next: the session is {payload['state']}; report results (`{ar} report`) or `{ar} resume` to continue.")
    return "\n".join(lines)


def _tsv_baseline_row(entry: Dict[str, Any], keys: List[str], *, label: str) -> str:
    bm = entry.get("metrics") or {}
    return "\t".join(
        [
            "0",
            short(entry.get("commit")),
            str(entry["metric"]),
            "baseline",
            *[str(bm.get(k, "")) for k in keys],
            label,
        ]
    )


def _tsv_trial_row(trial: Dict[str, Any], keys: List[str], status_label: str) -> str:
    metrics = trial.get("metrics") or {}
    return "\t".join(
        [
            str(trial["run"]),
            short(trial.get("commit")),
            "" if trial.get("metric") is None else str(trial["metric"]),
            status_label,
            *[str(metrics.get(k, "")) for k in keys],
            trial["description"].replace("\t", " "),
        ]
    )


def format_log(
    state: State,
    entries: List[Dict[str, Any]],
    *,
    show_all: bool = False,
    as_tsv: bool = False,
    as_json: bool = False,
) -> str:
    assert state.config is not None and state.baseline is not None
    trials = [e for e in entries if e.get("type") == "trial"] if show_all else state.trials
    if as_json:
        return json.dumps(trials, indent=2, ensure_ascii=False)

    all_undone: Set[str] = (
        {e["commit"] for e in entries if e.get("type") == "undo" and e.get("commit")}
        if show_all
        else state.undone_commits
    )

    def effective_label(trial: Dict[str, Any]) -> str:
        commit = trial.get("commit")
        if trial.get("status") == "keep" and commit and commit in all_undone:
            return "undone"
        return str(trial["status"])

    if as_tsv:
        keys: List[str] = []
        for trial in trials:
            for key in trial.get("metrics") or {}:
                if key not in keys:
                    keys.append(key)
        name = state.config["metric"]["name"]
        lines = ["\t".join(["run", "commit", name, "status", *keys, "description"])]
        if show_all:
            for entry in entries:
                if entry.get("type") == "baseline":
                    seg = entry.get("segment", 0)
                    lines.append(_tsv_baseline_row(entry, keys, label=f"baseline (segment {seg})"))
                elif entry.get("type") == "trial":
                    lines.append(_tsv_trial_row(entry, keys, effective_label(entry)))
        else:
            lines.append(_tsv_baseline_row(state.baseline, keys, label="baseline"))
            for trial in trials:
                lines.append(_tsv_trial_row(trial, keys, effective_label(trial)))
        return "\n".join(lines)

    if show_all:
        all_notes: Dict[int, List[str]] = {}
        for entry in entries:
            if entry.get("type") == "note":
                all_notes.setdefault(entry.get("run") or 0, []).append(entry["text"])
        lines = []
        for entry in entries:
            if entry.get("type") == "baseline":
                seg = entry.get("segment", 0)
                lines.append(f"baseline (segment {seg}) {fmt(entry['metric'])} @ {short(entry.get('commit'))}")
            elif entry.get("type") == "trial":
                lines.append(trial_row(entry, all_notes, status_override=effective_label(entry)))
        return "\n".join(lines)

    lines = [f"baseline {fmt(state.baseline['metric'])} @ {short(state.baseline['commit'])}"]
    for trial in trials:
        lines.append(trial_row(trial, state.notes, status_override=effective_label(trial)))
    return "\n".join(lines)


def print_trial(session: Session, state: State, entry: Dict[str, Any], result: Dict[str, Any]) -> None:
    assert state.config is not None and state.baseline is not None
    config = state.config
    name = config["metric"]["name"]
    run = entry["run"]
    status = entry["status"]
    best_before = entry["best_before"]
    ar = ar_hint(session.rel(session.launcher))
    if entry.get("metric") is not None:
        head = (
            f"#{run} {status.upper()}  {name} {fmt(entry['metric'])}  "
            f"(best was {fmt(best_before)}: {pct(entry['metric'], best_before)}; "
            f"baseline {pct(entry['metric'], state.baseline['metric'])})"
        )
    else:
        head = f"#{run} {status.upper()}  {entry.get('reason', '')}"
    if entry.get("metric") is not None and status in FAILED and entry.get("reason"):
        head += f"  [{entry['reason']}]"
    print(head)
    if entry.get("kept_as") == "simplification":
        print("  kept as a simplification: metric not worse, code simpler")
    if entry.get("metrics"):
        print("  secondary: " + format_secondary(entry["metrics"], state.baseline.get("metrics")))
    if status in FAILED:
        if result.get("tail"):
            print("  output tail:")
            print("    " + result["tail"].replace("\n", "\n    "))
        log = (entry.get("checks") or {}).get("log") if status == "checks_failed" else entry["logs"][-1]
        print(f"  full log: {log}")
    details = []
    if entry.get("checks"):
        details.append(f"checks {'pass' if entry['checks']['ok'] else 'FAIL'} {entry['checks']['seconds']}s")
    details.append(f"measure {entry['duration']:.1f}s")
    if status == "keep":
        details.append(f"commit {short(entry['commit'])}")
        if entry.get("folded_commits"):
            details.append(f"{entry['folded_commits']} manual commit(s) folded in")
    else:
        details.append(f"reverted to {short(entry['parent'])}")
        details.append(f"patch {entry['patch']} (re-apply: {ar} restore {run})")
    print("  " + " | ".join(details))
    floor = state.noise_floor()
    if floor and entry.get("metric") is not None and status == "keep":
        ratio = abs(gain(entry["metric"], best_before, state.direction)) / floor if floor else 0
        print(
            f"  noise floor (MAD) {fmt(floor)}; this gain = {ratio:.1f}x noise"
            + ("  -> run `recheck` before building on it" if ratio < 2 else "")
        )
    print("  session: " + progress_line(state, session))
    status_now, reason = effective(state, session)
    if status_now != "active":
        print(f"next: STOP. The session is {status_now} ({reason}). Run `{ar} report`, then summarize for the user.")
        return
    hints = []
    if status == "keep":
        hints.append(
            "build on this. Does it remove the reason an earlier discard failed? "
            "If so, revisit it: `restore N`, adapt, `trial --revisits N`."
        )
    elif status in FAILED:
        hints.append(
            f"if the idea still has merit, fix it: `{ar} restore {run}`, repair, trial again; otherwise move on."
        )
    else:
        hints.append(f'record why it lost (`{ar} note --run {run} "..."`), then try the next hypothesis.')
    streak = state.streak()
    if streak >= 3:
        hints.append(
            f"{streak} trials in a row without a keep: re-read program.md and the measure output, "
            "then try something structurally different."
        )
    if len(state.trials) % 5 == 0:
        hints.append('update the "What\'s been tried" section of .autoresearch/program.md.')
    print("next: keep going. " + " ".join(hints))


def render_chart(state: State) -> str:
    """Trials in order on x; dots per measured trial, a step line for active keeps."""
    assert state.baseline is not None
    order = [(0, 0, state.baseline["metric"], "baseline")]
    order += [(i, t["run"], t.get("metric"), state.effective_status(t)) for i, t in enumerate(state.trials, 1)]
    measured = [p for p in order if p[2] is not None]
    if len(order) < 2:
        return ""
    width, height, pad = 720, 260, 44
    values = [p[2] for p in measured]
    lo, hi = min(values), max(values)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    x_max = len(order) - 1

    def x(index: float) -> float:
        return pad + (width - 2 * pad) * index / x_max

    def y(value: float) -> float:
        return height - pad - (height - 2 * pad) * (value - lo) / (hi - lo)

    path = [f"M{x(0):.1f},{y(state.baseline['metric']):.1f}"]
    for index, _run, value, status in measured[1:]:
        if status == "keep":
            path.append(f"H{x(index):.1f}V{y(value):.1f}")
    path.append(f"H{x(x_max):.1f}")
    dots = []
    for index, run, value, status in order:
        if value is None:
            dots.append(
                f'<text x="{x(index):.1f}" y="{height - pad + 16}" fill="var(--bad)" '
                f'text-anchor="middle" font-size="12">x<title>#{run} {html.escape(status)}</title></text>'
            )
            continue
        color = {"keep": "var(--keep)", "baseline": "var(--ink)"}.get(status, "var(--muted)")
        dots.append(
            f'<circle cx="{x(index):.1f}" cy="{y(value):.1f}" r="4" fill="{color}">'
            f"<title>#{run} {html.escape(status)} {html.escape(fmt(value))}</title></circle>"
        )
    return (
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="metric per trial">'
        f'<line x1="{pad}" y1="{height - pad}" x2="{width - pad}" y2="{height - pad}" stroke="var(--line)"/>'
        f'<text x="{pad}" y="{pad - 12}" fill="var(--muted)" font-size="12">{html.escape(fmt(hi))}</text>'
        f'<text x="{pad}" y="{height - pad + 30}" fill="var(--muted)" font-size="12">'
        f"{html.escape(fmt(lo))} (trials in order on x)</text>"
        f'<path d="{" ".join(path)}" fill="none" stroke="var(--keep)" stroke-width="2"/>'
        + "".join(dots)
        + "</svg>"
    )


def render_html(state: State, ideas: str) -> str:
    assert state.config is not None and state.baseline is not None
    config = state.config
    name = config["metric"]["name"]
    rows = []
    for trial in state.trials:
        eff_status = state.effective_status(trial)
        notes = "<br>".join(html.escape(n) for n in state.notes.get(trial["run"], []))
        asi = trial.get("asi") or {}
        extra = "; ".join(f"{html.escape(k)}: {html.escape(str(v))}" for k, v in asi.items())
        detail = " ".join(x for x in (html.escape(trial.get("hypothesis") or ""), extra, notes) if x)
        safe_status = html.escape(eff_status, quote=True)
        rows.append(
            f'<tr class="{safe_status}"><td>#{trial["run"]}</td><td>{safe_status}</td>'
            f'<td class="num">{fmt(trial.get("metric"))}</td>'
            f'<td class="num">{pct(trial.get("metric"), trial.get("best_before")) if trial.get("metric") is not None else "-"}</td>'
            f'<td><code>{html.escape(short(trial.get("commit")), quote=True)}</code></td><td>{html.escape(trial["description"])}</td>'
            f'<td class="muted">{detail}</td></tr>'
        )
    summary = format_counts(state.counts())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Autoresearch Report</title>
<style>
:root {{ --bg:#fbfaf8; --ink:#1d1d1f; --muted:#6b6b70; --line:#d9d6d0; --keep:#1f7a4d; --bad:#b3261e; --card:#fff; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#141416; --ink:#ececee; --muted:#9a9aa1; --line:#33333a; --keep:#4cc38a; --bad:#ff6b5e; --card:#1c1c1f; }} }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:15px/1.5 -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width:1000px; margin:0 auto; padding:24px 16px 48px; }}
h1 {{ font-size:22px; margin:0 0 4px; }} .muted {{ color:var(--muted); }}
.cards {{ display:flex; flex-wrap:wrap; gap:12px; margin:16px 0; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:10px 14px; min-width:140px; }}
.card b {{ display:block; font-size:20px; font-variant-numeric:tabular-nums; }}
svg {{ width:100%; height:auto; background:var(--card); border:1px solid var(--line); border-radius:8px; }}
.table {{ overflow-x:auto; }} table {{ border-collapse:collapse; width:100%; margin-top:16px; font-size:14px; }}
th, td {{ text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }}
.num {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }}
tr.keep td:nth-child(2) {{ color:var(--keep); font-weight:600; }} tr.undone td:nth-child(2) {{ color:var(--muted); text-decoration:line-through; }} tr.crash td:nth-child(2), tr.timeout td:nth-child(2), tr.checks_failed td:nth-child(2) {{ color:var(--bad); }}
pre {{ white-space:pre-wrap; background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px; }}
</style></head><body><main>
<h1>{html.escape(config['goal'])}</h1>
<div class="muted">branch <code>{html.escape(config['branch'])}</code> | {html.escape(name)} ({html.escape(str(config['metric']['direction']), quote=True)} is better) | measure <code>{html.escape(config['measure'])}</code></div>
<div class="cards">
<div class="card"><span class="muted">baseline</span><b>{fmt(state.baseline['metric'])}</b></div>
<div class="card"><span class="muted">best</span><b>{fmt(state.best_metric)}</b><span class="muted">{pct(state.best_metric, state.baseline['metric'])}</span></div>
<div class="card"><span class="muted">trials</span><b>{len(state.trials)}</b><span class="muted">{html.escape(summary)}</span></div>
</div>
{render_chart(state)}
<div class="table"><table><thead><tr><th>run</th><th>status</th><th class="num">{html.escape(name)}</th><th class="num">vs best</th><th>commit</th><th>description</th><th>hypothesis / notes</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<h2>Ideas backlog</h2><pre>{html.escape(ideas)}</pre>
</main></body></html>
"""


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_summary(state: State, ideas: str) -> str:
    assert state.config is not None and state.baseline is not None
    config = state.config
    name = config["metric"]["name"]
    lines = [
        f"# Autoresearch: {config['goal']}",
        "",
        f"- Branch: `{config['branch']}` (base `{short(config['base_commit'])}`)",
        f"- Metric: `{name}` ({config['metric']['direction']} is better): baseline {fmt(state.baseline['metric'])} -> best {fmt(state.best_metric)} ({pct(state.best_metric, state.baseline['metric'])})",
        f"- Trials: {len(state.trials)} (" + format_counts(state.counts()) + ")",
        f"- Measure: `{config['measure']}`" + (f"; checks: `{config['checks']}`" if config.get("checks") else ""),
        "",
        "## Kept changes",
        "",
        "| # | commit | metric | vs previous best | description |",
        "|---|--------|--------|------------------|-------------|",
    ]
    active_commits = {entry.commit for entry in state.stack}
    kept = [t for t in state.trials if t["status"] == "keep" and t.get("commit") in active_commits]
    for trial in kept:
        lines.append(
            f"| {trial['run']} | `{short(trial['commit'])}` | {fmt(trial['metric'])} | "
            f"{pct(trial['metric'], trial['best_before'])} | {_md_cell(trial['description'])} |"
        )
    lost = [t for t in state.trials if state.effective_status(t) != "keep"]
    if lost:
        lines += ["", "## Dead ends", ""]
        for trial in lost:
            why = "; ".join(state.notes.get(trial["run"], [])) or trial.get("reason") or ""
            value = (
                f"{fmt(trial['metric'])} ({pct(trial['metric'], trial['best_before'])})"
                if trial.get("metric") is not None
                else state.effective_status(trial)
            )
            lines.append(f"- #{trial['run']} {trial['description']}: {value}" + (f" - {why}" if why else ""))
    open_ideas = [line for line in ideas.splitlines() if line.strip().startswith(("-", "*"))]
    if open_ideas:
        lines += ["", "## Open ideas", ""] + open_ideas
    lines += [
        "",
        "## Review and land",
        "",
        f"- Commits: `git log --oneline {short(config['base_commit'])}..{config['branch']}`",
        f"- Squash into one change: `git switch -c <name> {short(config['base_commit'])} && git merge --squash {config['branch']}`",
        "",
    ]
    return "\n".join(lines)
