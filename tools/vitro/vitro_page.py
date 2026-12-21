"""`vitro page`: one self-contained HTML report a judge can read (specs/verifier stage 2-4).

No network requests, no external files. Inline CSS, inline SVG, one small inline script
for the problem filter. Readable at 390, 768 and 1440 px; text contrast >= 4.5:1.
"""
from __future__ import annotations

import html
import json
from datetime import datetime

PLAIN = {
    "not_a_download": "The room file is not a whole Band download",
    "filtered": "The room download is filtered",
    "too_few_seats": "Fewer than three seats",
    "no_reciprocal_pair": "No two seats talk to each other",
    "both_room_forms": "Both room.json and room-N.json are present",
    "delivery_failed": "A message did not reach a seat",
    "unattributed_commit": "A commit made by no seat",
    "outside_activity": "A commit outside its seat's working time",
    "one_seat_carries": "One seat did almost all of the work",
    "stage_order": "A stage changed after the next stage's spec arrived",
    "human_after_start": "A human spoke after the work started",
    "seal_broken": "A seal does not check out",
    "same_key_required": "Seals signed with more than one key",
    "unsealed_tail": "Stage code changed after the last seal",
    "self_approved": "A seat approved its own work",
    "unknown_commit": "A verdict names a commit that does not exist",
    "reject_ignored": "A rejection the authors did not act on",
    "unsealed_accept": "An approval with no seal",
}
LANE_COLORS = ["#7dd3fc", "#a7f3d0", "#fcd34d", "#f9a8d4", "#c4b5fd", "#fdba74", "#86efac", "#93c5fd", "#fca5a5"]

CSS = """
:root{--bg:#07090a;--panel:#0f1417;--line:#22303a;--text:#e8eef2;--muted:#a9b8c3;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171;--accent:#7dd3fc}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Inter,Roboto,sans-serif}
main{max-width:1180px;margin:0 auto;padding:28px 20px 80px}
header.top{display:flex;align-items:center;gap:14px;margin-bottom:22px}
header.top svg{flex:none}
h1{font-size:22px;margin:0;letter-spacing:.2px}h2{font-size:16px;margin:0 0 12px;color:var(--text);letter-spacing:.3px;text-transform:uppercase}
.sub{color:var(--muted);font-size:13px}
section{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin:16px 0}
.verdict{display:flex;flex-wrap:wrap;gap:18px;align-items:center}
.badge{font-weight:700;font-size:20px;padding:8px 16px;border-radius:8px;border:2px solid currentColor}
.CLEAN{color:var(--ok)}.CHECK{color:var(--warn)}.SERIOUS{color:var(--bad)}
.kpis{display:flex;flex-wrap:wrap;gap:22px}.kpi b{display:block;font-size:20px}.kpi span{color:var(--muted);font-size:12px}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.4px}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.bar{height:8px;border-radius:4px;background:var(--accent);min-width:2px}
.barcell{width:28%}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:8px}
.mono{font-family:ui-monospace,"JetBrains Mono",Consolas,monospace;font-size:12.5px;word-break:break-all}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line);color:var(--muted)}
.yes{color:var(--ok)}.no{color:var(--bad)}.na{color:var(--muted)}
select,button{max-width:100%;background:#0b1013;color:var(--text);border:1px solid var(--line);border-radius:6px;padding:6px 10px;font:inherit}
select:focus-visible,button:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
ul.problems{list-style:none;padding:0;margin:10px 0 0}ul.problems li{padding:8px 0;border-bottom:1px solid var(--line)}
.code{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:var(--muted)}
a{color:var(--accent)}
.empty{color:var(--muted);font-style:italic}
@media (max-width:640px){.barcell{display:none}th.hide-s,td.hide-s{display:none}main{padding:18px 12px 60px}.badge{font-size:17px}}
@media (prefers-reduced-motion:no-preference){section{animation:rise .5s ease-out both}@keyframes rise{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}}
"""

MARK = ('<svg width="40" height="40" viewBox="0 0 64 64" aria-hidden="true">'
        '<rect x="6" y="10" width="34" height="44" rx="5" fill="none" stroke="#7dd3fc" stroke-width="3"/>'
        '<rect x="24" y="10" width="34" height="44" rx="5" fill="none" stroke="#a7f3d0" stroke-width="3" opacity=".85"/>'
        '<circle cx="32" cy="32" r="5" fill="#fcd34d"/></svg>')


def e(x: object) -> str:
    return html.escape("" if x is None else str(x))


def _t(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _dur(s: float | None) -> str:
    if s is None:
        return "—"
    h, m = int(s // 3600), int(s % 3600 // 60)
    return f"{h} h {m:02d} m"


def _yn(v: object) -> str:
    if v is None:
        return '<span class="na">—</span>'
    return '<span class="yes">yes</span>' if v else '<span class="no">no</span>'


def _verdict(rep: dict, verdict: str) -> str:
    words = {"CLEAN": "Clean", "CHECK": "Check these", "SERIOUS": "Serious"}
    human = len(rep["human_messages"])
    acc = sum(v["kind"] == "accept" for v in rep.get("verdicts", []))
    rej = sum(v["kind"] == "reject" for v in rep.get("verdicts", []))
    return (f'<section data-testid="verdict" aria-label="Verdict"><div class="verdict">'
            f'<span class="badge {verdict}">{words[verdict]}</span>'
            f'<div class="kpis"><div class="kpi"><b>{len(rep["problems"])}</b><span>problems</span></div>'
            f'<div class="kpi"><b>{_dur(rep["delivery_seconds"])}</b><span>delivery time</span></div>'
            f'<div class="kpi"><b>{len(rep["seats"])}</b><span>seats</span></div>'
            f'<div class="kpi"><b>{human}</b><span>human messages</span></div>'
            f'<div class="kpi"><b>{len(rep["commits"])}</b><span>commits</span></div>'
            f'<div class="kpi"><b>{acc} / {rej}</b><span>accepted / rejected</span></div></div></div>'
            + ("" if human else '<p class="empty">This room holds no human message.</p>')
            + "</section>")


def _seats(rep: dict) -> str:
    rows = rep["share"]
    tot_s = sum(r["spoke"] for r in rows) or 1
    tot_l = sum(r["lines"] for r in rows) or 1
    body = "".join(
        f'<tr data-testid="seat-row"><td>{e(r["seat"])}</td><td class="num">{r["spoke"]}</td>'
        f'<td class="barcell"><div class="bar" style="width:{100 * r["spoke"] / tot_s:.1f}%" aria-label="{100 * r["spoke"] / tot_s:.0f}% of messages"></div></td>'
        f'<td class="num">{r["commits"]}</td><td class="num hide-s">{r["lines"]:,}</td>'
        f'<td class="barcell"><div class="bar" style="width:{100 * r["lines"] / tot_l:.1f}%;background:#a7f3d0" aria-label="{100 * r["lines"] / tot_l:.0f}% of lines"></div></td></tr>'
        for r in rows)
    empty = '' if rep["commits"] else '<p class="empty">This repository has no commits in scope.</p>'
    return ('<section aria-labelledby="h-seats"><h2 id="h-seats">Who did the work</h2><div class="scroll"><table>'
            '<thead><tr><th scope="col">Seat</th><th scope="col" class="num">Spoke</th><th scope="col" class="barcell">Share of messages</th>'
            '<th scope="col" class="num">Commits</th><th scope="col" class="num hide-s">Lines</th><th scope="col" class="barcell">Share of lines</th></tr></thead>'
            f'<tbody>{body}</tbody></table></div>{empty}</section>')


def _timeline(rep: dict, msgs_by_seat: dict) -> str:
    seats = [s["name"] for s in rep["seats"]]
    lanes = seats + ["human"]
    pts = [_t(s["first_activity"]) for s in rep["seats"] if s["first_activity"]] + \
          [_t(s["last_activity"]) for s in rep["seats"] if s["last_activity"]]
    if not pts:
        return '<section data-testid="timeline"><h2>Timeline</h2><p class="empty">No seat activity.</p></section>'
    t0, t1 = min(pts), max(pts)
    span = max((t1 - t0).total_seconds(), 1)
    width, lane_h, left = 1400, 26, 110
    height = lane_h * len(lanes) + 40

    def x(t: datetime) -> float:
        return left + (width - left - 10) * (t - t0).total_seconds() / span

    out = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-label="One lane per seat: messages, commits and stage material over time">']
    for i, name in enumerate(lanes):
        y = 20 + i * lane_h
        out.append(f'<text x="6" y="{y + 5}" fill="#a9b8c3" font-size="12">{e(name)}</text>'
                   f'<line x1="{left}" x2="{width - 10}" y1="{y}" y2="{y}" stroke="#22303a"/>')
    for i, name in enumerate(seats):
        y, col = 20 + i * lane_h, LANE_COLORS[i % len(LANE_COLORS)]
        for t in msgs_by_seat.get(name, []):
            out.append(f'<rect x="{x(t):.1f}" y="{y - 6}" width="1.4" height="12" fill="{col}" opacity=".7"/>')
    for c in rep["commits"]:
        if c["seat"] in seats:
            y = 20 + seats.index(c["seat"]) * lane_h
            out.append(f'<circle cx="{x(_t(c["at"])):.1f}" cy="{y}" r="3.2" fill="#fcd34d"><title>{e(c["sha"][:8])} {e(c["seat"])}</title></circle>')
    hy = 20 + len(seats) * lane_h
    for h in rep["human_messages"]:
        t = _t(h["at"])
        if t and t0 <= t <= t1:
            out.append(f'<circle cx="{x(t):.1f}" cy="{hy}" r="4" fill="#f87171"><title>human {e(h["at"])}</title></circle>')
    at_time: dict = {}
    for s in rep["stages"]:
        t = _t(s["material_at"])
        if t and t0 <= t <= t1:
            at_time.setdefault(t, []).append(str(s["stage"]))
    for t, nums in sorted(at_time.items()):
        label = ("stage " if len(nums) == 1 else "stages ") + ", ".join(nums) + " spec text"
        out.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="8" y2="{height - 14}" stroke="#7dd3fc" stroke-dasharray="4 4"/>'
                   f'<text x="{x(t) + 4:.1f}" y="{height - 4}" fill="#7dd3fc" font-size="12">{label}</text>')
    out.append("</svg>")
    return ('<section data-testid="timeline" aria-labelledby="h-tl"><h2 id="h-tl">Timeline</h2>'
            f'<p class="sub">{e(rep["seats"][0]["first_activity"] if rep["seats"] else "")} to {e(fmt(t1))}. '
            'Ticks are messages, yellow dots commits, red dots human messages, dashed lines the moment a stage\'s spec arrived. The frame scrolls sideways.</p>'
            f'<div class="scroll" tabindex="0" aria-label="Timeline, scrollable">{"".join(out)}</div></section>')


def fmt(t: datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M UTC")


def _problems(rep: dict) -> str:
    probs = rep["problems"]
    codes = sorted({p["code"] for p in probs})
    opts = '<option value="">All problems</option>' + "".join(f'<option value="{e(c)}">{e(PLAIN.get(c, c))}</option>' for c in codes)
    items = "".join(f'<li data-testid="problem" data-code="{e(p["code"])}"><b>{e(PLAIN.get(p["code"], p["code"]))}</b> '
                    f'<span class="code">{e(p["code"])}</span><div class="mono">{e(p["detail"])}</div></li>' for p in probs)
    body = (f'<label for="pf" class="sub">Show </label><select id="pf" data-testid="problem-filter" aria-label="Filter problems by kind">{opts}</select>'
            f'<ul class="problems">{items}</ul>') if probs else '<p class="empty">No problems found.</p><select id="pf" data-testid="problem-filter" aria-label="Filter problems by kind" disabled><option>All problems</option></select>'
    return f'<section aria-labelledby="h-pr"><h2 id="h-pr">Problems</h2>{body}</section>'


def _handoffs(rep: dict) -> str:
    d = rep["deliveries"]
    return ('<section data-testid="handoffs" aria-labelledby="h-ho"><h2 id="h-ho">Handoffs</h2><div class="kpis">'
            f'<div class="kpi"><b>{d["succeeded"]:,}</b><span>delivered</span></div>'
            f'<div class="kpi"><b>{d["failed"]:,}</b><span>failed</span></div>'
            f'<div class="kpi"><b>{d.get("open", 0):,}</b><span>delivered, turn end not recorded</span></div>'
            f'<div class="kpi"><b>{e(d["median_seconds"])} s</b><span>median delivery</span></div>'
            f'<div class="kpi"><b>{e(d["max_seconds"])} s</b><span>slowest delivery</span></div>'
            f'<div class="kpi"><b>{len(rep["reciprocal_pairs"])}</b><span>seat pairs that talk both ways</span></div></div></section>')


def _seals(rep: dict) -> str:
    rows = rep.get("seals", [])
    if not rows:
        return '<section data-testid="seals" aria-labelledby="h-se"><h2 id="h-se">Seals</h2><p class="empty">This repository has no seals.</p></section>'
    keys = ["message", "fingerprint", "commit", "signature", "order", "log"]
    head = "".join(f'<th scope="col">{k}</th>' for k in keys)
    body = "".join(f'<tr><td class="mono">{e(r["sealed_at"])}</td><td class="mono">{e((r["commit"] or "")[:10])}</td>'
                   + "".join(f"<td>{_yn(r['checks'].get(k))}</td>" for k in keys) + f"<td>{_yn(r['ok'])}</td></tr>" for r in rows)
    return (f'<section data-testid="seals" aria-labelledby="h-se"><h2 id="h-se">Seals</h2><div class="scroll"><table><thead><tr>'
            f'<th scope="col">Sealed at</th><th scope="col">Commit</th>{head}<th scope="col">OK</th></tr></thead><tbody>{body}</tbody></table></div></section>')


def _approvals(rep: dict) -> str:
    vs = rep.get("verdicts", [])
    if not vs:
        return '<section data-testid="approvals"><h2>Approvals</h2><p class="empty">No verdicts in the room.</p></section>'
    body = "".join(
        f'<tr><td class="mono hide-s">{e(v["at"])}</td><td>{e(v["seat"])}</td>'
        f'<td><span class="pill {"yes" if v["kind"] == "accept" else "no"}">{"ACCEPTED" if v["kind"] == "accept" else "REJECTED"}</span></td>'
        f'<td class="mono">{e((v["commit"] or "unknown")[:10])}</td><td>{e(", ".join(v["authors"]) or "—")}</td>'
        f'<td>{_yn(not v["self_approved"]) if v["kind"] == "accept" else "<span class=na>—</span>"}</td>'
        f'<td>{_yn(v["changed_after_reject"])}</td><td>{_yn(v["sealed"])}</td></tr>' for v in vs)
    return ('<section data-testid="approvals" aria-labelledby="h-ap"><h2 id="h-ap">Approvals</h2><div class="scroll"><table><thead><tr>'
            '<th scope="col" class="hide-s">When</th><th scope="col">By</th><th scope="col">Verdict</th><th scope="col">Commit</th>'
            '<th scope="col">Written by</th><th scope="col">Not self-approved</th><th scope="col">Work changed after</th><th scope="col">Sealed</th>'
            f'</tr></thead><tbody>{body}</tbody></table></div></section>')


SCRIPT = """document.getElementById('pf')&&document.getElementById('pf').addEventListener('change',function(){var v=this.value;document.querySelectorAll('[data-testid=problem]').forEach(function(li){li.hidden=!!v&&li.dataset.code!==v;});});"""


def render_page(rep: dict, verdict: str, msgs_by_seat: dict | None = None, title: str | None = None) -> str:
    msgs_by_seat = msgs_by_seat or {}
    rooms = rep.get("_rooms_public") or []
    room_line = ", ".join(e(r) for r in rooms) if rooms else e((rep.get("room") or {}).get("title"))
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{e(title or 'VITRO report')}</title><style>{CSS}</style></head><body><main>"
            f'<header class="top">{MARK}<div><h1>{e(title or "VITRO report")}</h1>'
            f'<div class="sub">Read from {room_line} and the git history. Generated by <span class="mono">tools/vitro</span>.</div></div></header>'
            + _verdict(rep, verdict) + _seats(rep) + _timeline(rep, msgs_by_seat) + _approvals(rep)
            + _seals(rep) + _problems(rep) + _handoffs(rep)
            + f"</main><script>{SCRIPT}</script></body></html>")


__all__ = ["render_page", "json"]
