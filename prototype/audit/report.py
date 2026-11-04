"""Build the Flinch Agent Audit report: one self-contained HTML file.

Usage (from prototype/):
  python -m audit.report --audit-id acme-2026-11 --out report.html
  python -m audit.report --audit-id acme-2026-11 --out report.html --findings extra.json --fpr 0.005

Inline CSS and an embedded font, no external requests, prints cleanly to PDF.
Every value goes through `el()`/`esc()`, which escape it, so session fields
sent by clients can never become markup.
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from server.config import Settings
from server.store import Store

from .data import (
    Calibration,
    RunLog,
    RunRecord,
    SessionRecord,
    attach_shots,
    calibration,
    day_of,
    get_audit,
    load_runs,
    load_sessions,
)
from .findings import family_name, family_phrase, raise_findings
from .models import Audit, Finding, ranked

FONT = Path(__file__).resolve().parent / "assets" / "JetBrainsMono-Bold.woff2"
REPLAY_S = 6.0
SAMPLES = 3


# ------------------------------------------------------------------ html helpers
class Safe(str):
    """Markup that has already been escaped. Concatenating two Safe values stays Safe;
    anything else gets escaped when it is joined in."""

    def __add__(self, other):
        return Safe(str.__add__(self, esc(other)))


def esc(v) -> Safe:
    return v if isinstance(v, Safe) else Safe(html.escape(str(v), quote=True))


def el(tag: str, *children, **attrs) -> Safe:
    a = "".join(f' {k.rstrip("_").replace("_", "-")}="{esc(v)}"' for k, v in attrs.items() if v is not None)
    return Safe(f"<{tag}{a}>{''.join(esc(c) for c in children if c is not None)}</{tag}>")


def void(tag: str, **attrs) -> Safe:
    """An element with no closing tag, such as img."""
    return Safe(el(tag, **attrs)[: -len(f"</{tag}>")])


def join(parts) -> Safe:
    return Safe("".join(esc(p) for p in parts))


def pct(x: float) -> str:
    return f"{x:.0%}"


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


# ------------------------------------------------------------------ styles
def css() -> str:
    font = ""
    if FONT.exists():
        data = base64.b64encode(FONT.read_bytes()).decode()
        font = (f"@font-face{{font-family:'JetBrains Mono';font-weight:700;"
                f"src:url(data:font/woff2;base64,{data}) format('woff2');}}")
    return font + """
:root{--ink:#11161d;--paper:#f3f1ea;--accent:#b8561f;--accent-2:#e89560;--muted:#5d6670;--line:#d9d4c7;}
*{box-sizing:border-box}
html{background:var(--paper)}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:880px;margin:0 auto;padding:40px 20px 56px}
h1,h2,h3,.num,.badge{font-family:"JetBrains Mono",ui-monospace,Menlo,Consolas,monospace;font-weight:700}
h1{font-size:30px;margin:0 0 6px;letter-spacing:-.5px}
h2{font-size:19px;margin:0 0 14px;padding-bottom:6px;border-bottom:2px solid var(--ink)}
h3{font-size:15px;margin:0 0 4px}
header{border-bottom:4px solid var(--accent);padding-bottom:18px;margin-bottom:28px}
.meta{color:var(--muted);font-size:13px}
section{margin:0 0 34px}
#summary p{font-size:18px;line-height:1.5;margin:0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:18px}
.stat{border:1px solid var(--line);border-radius:10px;padding:14px;background:#fbfaf6}
.num{display:block;font-size:26px;color:var(--accent)}
.label{font-size:13px;color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--muted)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.track{width:180px;max-width:30vw;background:var(--line);border-radius:5px}
.bar{height:9px;border-radius:5px;background:var(--accent-2);min-width:2px}
ol.findings{list-style:none;padding:0;margin:0}
.finding{border-left:4px solid var(--line);padding:4px 0 4px 14px;margin:0 0 16px;break-inside:avoid}
.finding p{margin:2px 0}
.sev-critical{border-color:var(--ink)}.sev-high{border-color:var(--accent)}.sev-medium{border-color:var(--accent-2)}
.badge{display:inline-block;font-size:11px;text-transform:uppercase;letter-spacing:.6px;padding:1px 7px;
  border-radius:99px;background:var(--line);color:var(--ink);margin-bottom:4px}
.sev-critical .badge{background:var(--ink);color:var(--paper)}
.sev-high .badge{background:var(--accent);color:var(--paper)}
.sev-medium .badge{background:var(--accent-2)}
.evidence{font-size:12px;color:var(--muted);word-break:break-all}
code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px}
.sample-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}
figure{margin:0;border:1px solid var(--line);border-radius:10px;padding:12px;background:#fbfaf6;break-inside:avoid}
figcaption{font-size:13px}
figcaption ul{margin:6px 0 0;padding-left:18px}
figcaption .kind{display:block;color:var(--muted)}
img.shot{width:100%;height:auto;display:block;border-radius:6px;margin-bottom:8px;border:1px solid var(--line)}
svg.hours{width:100%;height:auto;display:block;margin:4px 0 6px}
.hours .all{fill:var(--line)}.hours .flag{fill:var(--accent)}
.hours text{font:10px ui-monospace,Menlo,monospace;fill:var(--muted)}
.legend{font-size:13px;color:var(--muted)}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 4px 0 10px}
svg.replay{width:100%;height:auto;display:block;background:var(--paper);border-radius:6px;margin-bottom:8px}
.replay .trail{fill:none;stroke:var(--ink);stroke-width:1.6;stroke-linejoin:round;
  stroke-dasharray:1;stroke-dashoffset:1;animation:draw 6s linear forwards}
.replay .click{fill:var(--accent);opacity:0;animation:pop .2s linear forwards}
.replay .start{fill:none;stroke:var(--accent-2);stroke-width:2}
@keyframes draw{to{stroke-dashoffset:0}}
@keyframes pop{to{opacity:1}}
.nopath{font-size:13px;color:var(--muted);padding:30px 0;text-align:center}
#method p,#next li{margin:0 0 8px}
footer{border-top:1px solid var(--line);padding-top:12px;font-size:12px;color:var(--muted)}
@media (prefers-reduced-motion:reduce){
  .replay .trail{animation:none;stroke-dashoffset:0}.replay .click{animation:none;opacity:1}
}
@media print{
  body{font-size:11pt}
  main{max-width:none;padding:0}
  .replay .trail{animation:none;stroke-dashoffset:0}.replay .click{animation:none;opacity:1}
  section{break-inside:auto}h2{break-after:avoid}
  .stat,figure{background:none}
  @page{margin:16mm}
}
"""


# ------------------------------------------------------------------ pieces
def rate_phrase(cal: Calibration) -> str:
    return f"a threshold set to flag {cal.fpr:.1%} of real people" if cal.fpr is not None else \
        "a default threshold that is not yet calibrated on human data"


def family_rows(records: list[SessionRecord]) -> dict[str, list[SessionRecord]]:
    by: dict[str, list[SessionRecord]] = defaultdict(list)
    for r in records:
        by[r.family].append(r)
    return dict(sorted(by.items()))


def summary(a: Audit, records: list[SessionRecord], cal: Calibration) -> list[str]:
    """Exactly three sentences."""
    n = len(records)
    flagged = [r for r in records if r.flagged]
    if a.type == "red_team":
        fams = family_rows(records)
        env_names = sorted({r.env for r in records})
        envs = (f"the {' and '.join(env_names)} environment{'s' if len(env_names) > 1 else ''}"
                if env_names else "the agreed environment")
        first = (f"With written permission from {a.customer} (scope {a.scope_ref}), we ran "
                 f"{plural(n, 'attacker session')} of {plural(len(fams), 'kind')} against {envs} "
                 f"from {a.start:%b %d} to {a.end:%b %d, %Y}.")
        second = f"Flinch flagged {len(flagged)} of {n} for review, using {rate_phrase(cal)}."
        worst = max(fams.items(), key=lambda kv: (sum(not r.flagged for r in kv[1]) / len(kv[1]), kv[0]), default=None)
        passed = sum(not r.flagged for r in worst[1]) if worst else 0
        third = (f"{family_name(worst[0])} got through most often: {passed} of {len(worst[1])} passed as human."
                 if passed else "Every kind of attacker we tried was flagged.")
        return [first, second, third]
    first = (f"We scored {plural(n, 'real session')} on {a.customer} from {a.start:%b %d} to "
             f"{a.end:%b %d, %Y}, without blocking anyone.")
    agents = sum(r.summary.verdict == "agent" for r in flagged)
    share = pct(len(flagged) / n) if n else "0%"
    second = (f"{share} looked automated ({len(flagged) - agents} like scripts and {agents} like AI agents), "
              f"using {rate_phrase(cal)}.")
    reasons = Counter(r.summary.reasons[0] for r in flagged if r.summary.reasons)
    if reasons:
        top = reasons.most_common(1)[0][0]
        third = f"The most common reason for a flag: {top[0].lower()}{top[1:]}."
    else:
        third = "No single source of automated traffic stood out."
    return [first, second, third]


def stat(value: str, label: str) -> Safe:
    return el("div", el("span", value, class_="num"), el("span", label, class_="label"), class_="stat")


def table(head: list[str], rows: list[list], numeric: set[int]) -> Safe:
    th = join(el("th", h, class_="n" if i in numeric else None) for i, h in enumerate(head))
    body = join(el("tr", *[el("td", c, class_="n" if i in numeric else None) for i, c in enumerate(row)])
                for row in rows)
    return el("table", el("thead", el("tr", th)), el("tbody", body))


def numbers(a: Audit, records: list[SessionRecord], runs: list[RunRecord] | None = None) -> Safe:
    n = len(records)
    flagged = [r for r in records if r.flagged]
    if a.type == "red_team":
        passed = n - len(flagged)
        undetected = sum(r.done and not r.flagged for r in records)
        tiles = [stat(f"{n:,}", "attacker sessions"), stat(pct(len(flagged) / n) if n else "0%", "flagged for review"),
                 stat(f"{passed:,}", "passed as human"), stat(f"{undetected:,}", "finished the task undetected")]
        if runs:
            tiles.append(stat(f"{sum(r.stopped_by_target for r in runs)} of {len(runs)}",
                              "attacker runs stopped by your defenses"))
        by_attacker: dict[str, list[RunRecord]] = defaultdict(list)
        for r in runs or []:
            by_attacker[r.attacker].append(r)
        rows = []
        for fam, rs in family_rows(records).items():
            hits = [r.hits for r in rs if r.hits is not None]
            row = [family_name(fam), len(rs), sum(r.flagged for r in rs), sum(not r.flagged for r in rs),
                   sum(r.done for r in rs), f"{sum(hits) / len(hits):.1f}" if hits else "n/a"]
            if runs:
                fr = by_attacker.get(fam, [])
                row += [f"{sum(r.success for r in fr)} of {len(fr)}",
                        f"{sum(r.stopped_by_target for r in fr)} of {len(fr)}"]
            rows.append(row)
        head = ["Attacker", "Sessions", "Flagged", "Passed as human", "Finished the task", "Avg targets hit"]
        if runs:
            head += ["Runs that completed the task", "Stopped by your defenses"]
        return join([el("div", *tiles, class_="stats"), table(head, rows, set(range(1, len(head))))])
    agents = sum(r.summary.verdict == "agent" for r in flagged)
    tiles = [stat(f"{n:,}", "sessions scored"), stat(pct(len(flagged) / n) if n else "0%", "look automated"),
             stat(f"{len(flagged) - agents:,}", "look like scripts"), stat(f"{agents:,}", "look like AI agents")]
    days: dict[date, list[SessionRecord]] = defaultdict(list)
    for r in records:
        days[day_of(r.created)].append(r)
    rows = []
    for d, rs in sorted(days.items()):
        share = sum(r.flagged for r in rs) / len(rs)
        rows.append([f"{d:%a %b %d}", len(rs), sum(r.flagged for r in rs), pct(share),
                     el("div", el("div", class_="bar", style=f"width:{max(share * 100, 1):.0f}%"), class_="track")])
    tbl = table(["Day", "Sessions", "Flagged", "Share", ""], rows, {1, 2, 3})
    return join([el("div", *tiles, class_="stats"), tbl])


def finding_item(f: Finding) -> Safe:
    ev = (el("p", "Evidence sessions: ", Safe(", ".join(el("code", sid) for sid in f.evidence)), class_="evidence")
          if f.evidence else None)
    return el("li", el("span", f.severity, class_="badge"), el("h3", f.title), el("p", f.explanation), ev,
              class_=f"finding sev-{f.severity}")


def replay(path: list | None) -> Safe:
    """Pointer path as SVG. On screen it draws itself in order; printed, it shows whole."""
    if not path or len(path) < 2:
        return el("div", "Pointer path not kept for this session", class_="nopath")
    xs, ys, ts = [p[2] for p in path], [p[3] for p in path], [p[0] for p in path]
    pad = 20
    x0, y0, x1, y1 = min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    t0, span = ts[0], max(ts[-1] - ts[0], 1)
    pts = " ".join(f"{x:.0f},{y:.0f}" for x, y in zip(xs, ys))
    clicks = join(el("circle", cx=f"{p[2]:.0f}", cy=f"{p[3]:.0f}", r="5", class_="click",
                     style=f"animation-delay:{REPLAY_S * (p[0] - t0) / span:.2f}s")
                  for p in path if p[1] == "md")
    return el("svg", el("title", "Pointer path replay"),
              el("circle", cx=f"{xs[0]:.0f}", cy=f"{ys[0]:.0f}", r="7", class_="start"),
              el("polyline", points=pts, pathLength="1", class_="trail"), clicks,
              viewBox=f"{x0:.0f} {y0:.0f} {x1 - x0:.0f} {y1 - y0:.0f}", class_="replay", role="img",
              preserveAspectRatio="xMidYMid meet", xmlns="http://www.w3.org/2000/svg")


def pick_samples(records: list[SessionRecord]) -> list[SessionRecord]:
    """Up to SAMPLES flagged sessions (the top one of each kind first, preferring ones
    with a kept pointer path), plus the most human-looking session for contrast."""
    flagged = sorted((r for r in records if r.flagged),
                     key=lambda r: (r.path is None, -r.summary.score, r.summary.session_id))
    picks: list[SessionRecord] = []
    for r in flagged:  # one per kind first
        if len(picks) < SAMPLES and r.family not in {p.family for p in picks}:
            picks.append(r)
    picks += [r for r in flagged if r not in picks][:SAMPLES - len(picks)]
    humans = sorted((r for r in records if not r.flagged),
                    key=lambda r: (r.path is None, r.summary.score, r.summary.session_id))
    return picks + humans[:1]


def sample_figure(r: SessionRecord) -> Safe:
    s = r.summary
    reasons = el("ul", join(el("li", x) for x in s.reasons)) if s.reasons else el("p", "No single signal stood out.")
    # In a red-team audit every session is an attacker, so an unflagged one "passed as human".
    verdict = "Passed as human" if s.verdict == "human" and r.family not in ("human", "unlabeled") else \
        s.verdict.capitalize()
    caption = el("figcaption",
                 el("strong", f"{verdict} · score {s.score:.2f}"), " ",
                 el("code", s.session_id),
                 el("span", family_name(r.family) if r.family != "unlabeled" else "Real session", class_="kind"),
                 reasons)
    shot = void("img", src=r.shot, alt="Screenshot at the end of this session", class_="shot") if r.shot else None
    return el("figure", shot, replay(r.path), caption)


def method(a: Audit, cal: Calibration, retention_days: float, families: set[str] | None = None,
           runs: list[RunRecord] | None = None, runlog: RunLog | None = None, no_game_events: bool = False) -> Safe:
    if cal.fpr is not None:
        thr = (f"A session is flagged when its score is above {cal.threshold:.2f}. That threshold was set so that "
               f"{cal.fpr:.1%} of real human sessions would be flagged, measured on "
               f"{plural(cal.n_humans, 'human session')} the model did not train on.")
        if cal.n_humans and cal.n_humans * cal.fpr < 1:
            thr += (f" With {plural(cal.n_humans, 'human session')}, a rate this low can't be measured precisely, "
                    "so the real false-positive rate could be higher.")
    else:
        thr = ("The detector has not been calibrated on human data yet, so we can't state a false-positive rate. "
               f"Sessions are flagged when their score is {cal.threshold:.2f} or higher, using transparent rules.")
    scope = ("These results cover the attackers in our test kit. Real attackers may behave differently, and new AI "
             "agents appear often." if a.type == "red_team" else
             "Real traffic has no ground truth, so this audit measures how much traffic looks automated, not how "
             "much automation went unnoticed.")
    paras = [
        "Flinch looks only at how a session behaves: pointer movement, reaction and typing timing, and responses to "
        "small prompts in the game. It never records what was typed, which keys were pressed, or who the player is.",
        thr,
        "Scores are evidence for review, not proof. A high score means a session behaved like automation; it does "
        "not identify a person or prove intent. Flinch flags sessions and never blocks or bans anyone.",
        scope,
        f"Raw input is deleted {retention_days:g} days after a session. The pointer paths shown here are downsampled "
        "copies, kept only until this audit is closed.",
    ]
    if a.type == "shadow" and no_game_events:
        paras.append("This game doesn't report in-game moments to Flinch (such as when a target appears), so "
                     "reaction-time signals weren't available. Scores rely on pointer movement, timing, typing "
                     "rhythm and browser flags. Touch input is recorded but not yet scored on touch-specific signals.")
    if any(f.startswith("sim-") for f in families or ()):
        paras.append("Simulated AI agents reproduce the timing of screenshot-based AI agents (a pause of 2 to 3 "
                     "seconds per step while a model would think) without calling a model, so this test can run "
                     "offline. They are a stand-in, not a measurement of any real AI agent.")
    if runlog:
        blocked, refused = sum(r.blocked for r in runs or []), sum(r.refused for r in runs or [])
        paras.append(f"Every action our agents took was written to a tamper-evident log ({runlog.lines:,} entries, "
                     f"final hash {runlog.final_hash[:16]}). Agents stayed inside the signed scope: {blocked:,} "
                     f"requests outside it were blocked and {refused:,} clicks on forbidden actions were refused.")
    return join(el("p", p) for p in paras)


def next_steps(a: Audit, records: list[SessionRecord]) -> list[str]:
    if a.type == "red_team":
        steps = []
        fams = family_rows(records)
        leaky = sorted(((sum(not r.flagged for r in rs) / len(rs), f) for f, rs in fams.items()), reverse=True)
        if leaky and leaky[0][0] > 0:
            steps.append(f"Start with {family_phrase(leaky[0][1])}: they got through most often.")
        return steps + [
            "Run a shadow audit on real traffic to see how much of this is already happening.",
            "Add a live challenge at the moments that matter most, such as reward claims and ranked matches.",
            "Re-test after changes: we can run the same attackers against the same scope again.",
        ]
    return [
        "Review the evidence sessions listed under each finding.",
        "Turn on live scoring and send flagged sessions to a light challenge instead of a ban.",
        "Run a red-team audit to see how far stronger AI agents get in your game.",
    ]


def hours_chart(records: list[SessionRecord], tz: str) -> Safe:
    """Sessions per hour of day in the customer's time zone, with the flagged part highlighted."""
    zone = ZoneInfo(tz)
    allh, flagged = [0] * 24, [0] * 24
    for r in records:
        h = datetime.fromtimestamp(r.created, zone).hour
        allh[h] += 1
        flagged[h] += r.flagged
    top = max(allh) or 1
    w, h0, bar = 480, 120, 16
    bars = []
    for i in range(24):
        x = 12 + i * (bar + 3)
        ha, hf = h0 * allh[i] / top, h0 * flagged[i] / top
        bars.append(el("rect", x=f"{x}", y=f"{10 + h0 - ha:.1f}", width=f"{bar}", height=f"{ha:.1f}", class_="all"))
        if flagged[i]:
            bars.append(el("rect", x=f"{x}", y=f"{10 + h0 - hf:.1f}", width=f"{bar}", height=f"{hf:.1f}",
                           class_="flag"))
        if i % 3 == 0:
            bars.append(el("text", f"{i:02d}", x=f"{x + 2}", y=f"{h0 + 24}"))
    busiest = max(range(24), key=lambda i: allh[i])
    shares = [(flagged[i] / allh[i], i) for i in range(24) if allh[i] >= max(3, math.ceil(len(records) * 0.02))]
    worst = max(shares) if shares and max(shares)[0] > 0 else None
    note = f"Busiest hour: {busiest:02d}:00. " + (
        f"Highest share of automated sessions: {worst[1]:02d}:00 ({pct(worst[0])} of that hour's sessions)."
        if worst else "No hour had a notable share of automated sessions.")
    svg = el("svg", el("title", f"Sessions by hour of day, {tz}"), join(bars), viewBox=f"0 0 {w} {h0 + 30}",
             class_="hours", role="img", xmlns="http://www.w3.org/2000/svg")
    legend = el("p", f"Sessions by hour ({tz}):", el("i", style="background:var(--line)"), "all",
                el("i", style="background:var(--accent)"), "flagged", class_="legend")
    return join([legend, svg, el("p", note)])


def patterns(records: list[SessionRecord], tz: str) -> Safe:
    """The most common reasons behind flags, and when sessions happened."""
    flagged = [r for r in records if r.flagged]
    counts = Counter(x for r in flagged for x in r.summary.reasons)
    if counts:
        rows = [[reason, n, pct(n / len(flagged))] for reason, n in counts.most_common(6)]
        top = join([el("h3", "Top patterns in flagged sessions"),
                    table(["Pattern", "Sessions", "Share of flagged"], rows, {1, 2})])
    else:
        top = el("p", "No sessions were flagged, so there are no patterns to show.")
    return join([top, el("h3", "Time of day"), hours_chart(records, tz)])


# ------------------------------------------------------------------ assembly
def render(a: Audit, records: list[SessionRecord], findings: list[Finding], cal: Calibration,
           retention_days: float, generated: date, runs: list[RunRecord] | None = None,
           runlog: RunLog | None = None, tz: str = "UTC") -> str:
    kind = "Red-team audit" if a.type == "red_team" else "Shadow audit"
    header = el("header",
                el("h1", "Flinch Agent Audit"),
                el("div", f"{a.customer} · {kind} · {a.start:%b %d} to {a.end:%b %d, %Y}", class_="meta"),
                el("div", f"Audit {a.id}" + (f" · scope {a.scope_ref}" if a.scope_ref else ""), class_="meta"))
    sections = [
        ("summary", "Summary", el("p", join(el("span", s + " ", class_="sentence") for s in summary(a, records, cal)))),
        ("numbers", "Key numbers", numbers(a, records, runs)),
        *([("patterns", "Patterns", patterns(records, tz))] if a.type == "shadow" else []),
        ("findings", "Findings", el("ol", join(finding_item(f) for f in ranked(findings)), class_="findings")),
        ("samples", "Sample sessions",
         el("div", join(sample_figure(r) for r in pick_samples(records)), class_="sample-grid")
         if records else el("p", "No sessions to show.")),
        ("method", "Method and limits", method(a, cal, retention_days, {r.family for r in records}, runs, runlog,
                                               no_game_events=all(math.isnan(r.f.get("rt_mean", math.nan))
                                                                  for r in records))),
        ("next", "Next steps", el("ul", join(el("li", s) for s in next_steps(a, records)))),
    ]
    body = join(el("section", el("h2", title), content, id=sid) for sid, title, content in sections)
    footer = el("footer", f"Generated {generated:%b %d, %Y} by Flinch. Scores are evidence for review, not proof.")
    return ("<!doctype html>\n" + el("html",
            join([Safe('<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
                       'initial-scale=1">'), el("title", f"Flinch Agent Audit · {a.customer}"),
                  el("style", Safe(css())), Safe("</head>")]),
            el("body", el("main", header, body, footer)), lang="en"))


def build(store: Store, audit_id: str, fpr: float = 0.01, extra: list[Finding] | None = None,
          generated: date | None = None) -> str:
    a = get_audit(store, audit_id)
    cal = calibration(store, fpr)
    records = load_sessions(store, a, cal)
    runs, runlog = load_runs(store, a.id) if a.type == "red_team" else ([], None)
    attach_shots(records, runs)
    customer = store.customer(a.customer_id) if a.customer_id else None
    findings = raise_findings(a, records, runs) + list(extra or [])
    return render(a, records, findings, cal, store.retention_s / 86400, generated or date.today(), runs, runlog,
                  tz=(customer or {}).get("tz") or "UTC")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build a Flinch Agent Audit report.")
    ap.add_argument("--audit-id", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--findings", type=Path, help="JSON list of extra findings written by an analyst")
    ap.add_argument("--fpr", type=float, default=0.01, help="human false-positive rate to report at")
    a = ap.parse_args()
    cfg = Settings.from_env()
    store = cfg.store()
    extra = TypeAdapter(list[Finding]).validate_python(json.loads(a.findings.read_text())) if a.findings else []
    a.out.write_text(build(store, a.audit_id, a.fpr, extra))
    print(f"Wrote {a.out}")


if __name__ == "__main__":
    main()
