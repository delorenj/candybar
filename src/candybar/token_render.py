"""Charts and pages for the daily token-cost report. Deterministic: SVG by hand, PNG via rsvg-convert.

The chart method follows the dataviz skill: ranked horizontal bars in one hue for magnitude, a two-part
bar (categorical slots 1 and 2, with a legend) for direct-vs-subagent, an emphasis line (7-day rolling in the
accent, the daily value in the de-emphasis gray) for trends, a meter list for allowance. Thin marks, 4px
rounded data ends square at the baseline, hairline recessive grid, text in text inks, every value also in a
table. Light palette for mail (Gmail drops SVG, so mail gets PNG by Content-ID); the page gets the same SVG
inline, themed light/dark by CSS variables, with a native tooltip on every mark.
"""
from __future__ import annotations

import base64
import html
import json
import math
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

W = 720
FONT = "system-ui, -apple-system, 'Segoe UI', 'DejaVu Sans', sans-serif"
LIGHT = {"surface": "#ffffff", "ink": "#191919", "ink2": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2",
         "s1": "#257de0", "s2": "#f47230", "muted": "#c2c2c2", "track": "#cce3fd", "warn": "#fbb315", "crit": "#dc3c3d"}
DARK = {"surface": "#191919", "ink": "#efefef", "ink2": "#9c9c9c", "grid": "#303030", "axis": "#474747",
        "s1": "#338ced", "s2": "#e76624", "muted": "#5a5a5a", "track": "#0f4a96", "warn": "#fbb315", "crit": "#dc3c3d"}
CSS_CLASSES = {"bg": "surface", "ink": "ink", "ink2": "ink2", "grid": "grid", "axis": "axis",
               "s1": "s1", "s2": "s2", "muted": "muted", "track": "track", "warn": "warn", "crit": "crit"}


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def m(n) -> str:
    if n is None:
        return "-"
    n = float(n)
    if abs(n) >= 1e9:
        return f"{n / 1e9:.2f}B"
    if abs(n) >= 1e6:
        return f"{n / 1e6:.1f}M"
    if abs(n) >= 1e3:
        return f"{n / 1e3:.0f}k"
    return f"{n:.0f}"


def svg_style(p: dict) -> str:
    rules = [f".bg{{fill:{p['surface']}}}", f".ink{{fill:{p['ink']}}}", f".ink2{{fill:{p['ink2']}}}",
             f".grid{{stroke:{p['grid']}}}", f".axis{{stroke:{p['axis']}}}", f".s1{{fill:{p['s1']}}}",
             f".s2{{fill:{p['s2']}}}", f".muted{{fill:{p['muted']}}}", f".track{{fill:{p['track']}}}",
             f".l1{{stroke:{p['s1']};fill:none}}", f".l0{{stroke:{p['muted']};fill:none}}",
             f".warn{{fill:{p['warn']}}}", f".crit{{fill:{p['crit']}}}"]
    return "<style>text{font-family:" + FONT + "}" + "".join(rules) + "</style>"


def bar_path(x0: float, y: float, w: float, h: float, r: float = 4) -> str:
    """A bar from x0 rightwards: square at the baseline, 4px rounded data end."""
    if w <= 0:
        return ""
    r = min(r, w, h / 2)
    x1 = x0 + w
    return (f"M{x0:.1f},{y:.1f}H{x1 - r:.1f}Q{x1:.1f},{y:.1f} {x1:.1f},{y + r:.1f}V{y + h - r:.1f}"
            f"Q{x1:.1f},{y + h:.1f} {x1 - r:.1f},{y + h:.1f}H{x0:.1f}Z")


def nice_max(v: float, ticks: int = 4) -> float:
    """The smallest 1/2/2.5/5 x 10^k step whose ``ticks`` multiples cover v, times ticks."""
    if v <= 0:
        return 1.0
    raw = v / ticks
    mag = 10 ** math.floor(math.log10(raw))
    for f in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):     # finer steps: the longest bar fills most of the plot
        if f * mag >= raw:
            return f * mag * ticks
    return 10 * mag * ticks


@dataclass
class Chart:
    key: str
    title: str
    subtitle: str
    svg: str                       # class-styled SVG (no palette inside)
    table: list[list] = field(default_factory=list)   # header row first
    note: str = ""
    # the public page's version when the mail version names private things (first-message signatures)
    public: Chart | None = None

    def themed(self, palette: dict) -> str:
        return self.svg.replace("<!--STYLE-->", svg_style(palette), 1)

    def for_page(self) -> Chart:
        return self.public or self


def _frame(height: int, body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height}" width="{W}" height="{height}" '
            f'role="img"><!--STYLE--><rect class="bg" x="0" y="0" width="{W}" height="{height}"/>{body}</svg>')


def hbar(key, title, subtitle, items, fmt=m, label_w=230, note="", value_name="tokens") -> Chart:
    """Ranked horizontal bars, one hue. items: (label, value, tooltip)."""
    items = [i for i in items if i[1] is not None][:14]
    band, bar_h, top = 30, 18, 12
    height = top + band * max(len(items), 1) + 26
    vmax = nice_max(max((i[1] for i in items), default=0))
    plot_w = W - label_w - 90
    parts = []
    for k in range(5):
        x = label_w + plot_w * k / 4
        parts.append(f'<line class="grid" x1="{x:.1f}" y1="{top - 4}" x2="{x:.1f}" y2="{height - 22}" stroke-width="1"/>')
        parts.append(f'<text class="ink2" x="{x:.1f}" y="{height - 6}" font-size="11" text-anchor="middle">{esc(fmt(vmax * k / 4))}</text>')
    if not items:
        parts.append(f'<text class="ink2" x="{label_w}" y="{top + 18}" font-size="13">nothing recorded in this window</text>')
    for n, (label, value, tip) in enumerate(items):
        y = top + n * band + (band - bar_h) / 2
        w = plot_w * value / vmax
        lab = label if len(label) <= 32 else label[:31] + "…"
        parts.append(f'<g><title>{esc(tip or f"{label}: {fmt(value)}")}</title>'
                     f'<rect x="0" y="{top + n * band}" width="{W}" height="{band}" fill="transparent"/>'
                     f'<text class="ink" x="{label_w - 10}" y="{y + bar_h - 4}" font-size="13" text-anchor="end">{esc(lab)}</text>'
                     f'<path class="s1" d="{bar_path(label_w, y, max(w, 1.5), bar_h)}"/>'
                     f'<text class="ink" x="{label_w + w + 6:.1f}" y="{y + bar_h - 4}" font-size="12">{esc(fmt(value))}</text></g>')
    parts.append(f'<line class="axis" x1="{label_w}" y1="{top - 4}" x2="{label_w}" y2="{height - 22}" stroke-width="1"/>')
    table = [["", value_name, "detail"]] + [[i[0], fmt(i[1]), i[2] or ""] for i in items]
    return Chart(key, title, subtitle, _frame(height, "".join(parts)), table, note)


def stacked(key, title, subtitle, items, names=("direct", "subagents"), label_w=200, note="") -> Chart:
    """Two-part bars (slot 1 then slot 2, 2px surface gap), legend on top. items: (label, a, b)."""
    items = items[:12]
    band, bar_h, top = 30, 18, 40
    height = top + band * max(len(items), 1) + 26
    vmax = nice_max(max((a + b for _, a, b in items), default=0))
    plot_w = W - label_w - 90
    parts = [(f'<rect class="s1" x="{label_w}" y="10" width="12" height="12" rx="2"/>'
             f'<text class="ink2" x="{label_w + 18}" y="21" font-size="12">{esc(names[0])}</text>'
             f'<rect class="s2" x="{label_w + 120}" y="10" width="12" height="12" rx="2"/>'
             f'<text class="ink2" x="{label_w + 138}" y="21" font-size="12">{esc(names[1])}</text>')]
    for k in range(5):
        x = label_w + plot_w * k / 4
        parts.append(f'<line class="grid" x1="{x:.1f}" y1="{top - 4}" x2="{x:.1f}" y2="{height - 22}" stroke-width="1"/>')
        parts.append(f'<text class="ink2" x="{x:.1f}" y="{height - 6}" font-size="11" text-anchor="middle">{m(vmax * k / 4)}</text>')
    for n, (label, a, b) in enumerate(items):
        y = top + n * band + (band - bar_h) / 2
        wa, wb = plot_w * a / vmax, plot_w * b / vmax
        tip = f"{label}: {m(a + b)} total, {m(a)} {names[0]}, {m(b)} {names[1]} ({b / (a + b):.0%})" if a + b else label
        seg_a = f'<rect class="s1" x="{label_w}" y="{y}" width="{max(wa - (2 if wb > 0 else 0), 0):.1f}" height="{bar_h}"/>' if wb > 0 \
            else f'<path class="s1" d="{bar_path(label_w, y, max(wa, 1.5), bar_h)}"/>'
        seg_b = f'<path class="s2" d="{bar_path(label_w + wa, y, wb, bar_h)}"/>' if wb > 0 else ""
        parts.append(f'<g><title>{esc(tip)}</title>'
                     f'<rect x="0" y="{top + n * band}" width="{W}" height="{band}" fill="transparent"/>'
                     f'<text class="ink" x="{label_w - 10}" y="{y + bar_h - 4}" font-size="13" text-anchor="end">{esc(label[:28])}</text>'
                     f'{seg_a}{seg_b}<text class="ink" x="{label_w + wa + wb + 6:.1f}" y="{y + bar_h - 4}" font-size="12">'
                     f'{m(a + b)}</text></g>')
    parts.append(f'<line class="axis" x1="{label_w}" y1="{top - 4}" x2="{label_w}" y2="{height - 22}" stroke-width="1"/>')
    table = [["", "total", names[0], names[1], f"{names[1]} share"]] + \
        [[l, m(a + b), m(a), m(b), f"{b / (a + b):.0%}" if a + b else "-"] for l, a, b in items]
    return Chart(key, title, subtitle, _frame(height, "".join(parts)), table, note)


def multiples(key, title, subtitle, panels, note="") -> Chart:
    """Small multiples, 2 columns. panels: (name, [(date, value)], [(date, rolling or None)])."""
    cols, pw, ph, gap = 2, (W - 30) / 2, 120, 26
    rows = (len(panels) + 1) // 2
    height = 34 + rows * (ph + gap)
    parts = [('<line class="l0" x1="20" y1="16" x2="40" y2="16" stroke-width="2"/><text class="ink2" x="46" y="20" font-size="12">daily</text>'
             '<line class="l1" x1="100" y1="16" x2="120" y2="16" stroke-width="2"/><text class="ink2" x="126" y="20" font-size="12">7-day rolling mean</text>')]
    for i, (name, daily, rolling) in enumerate(panels):
        cx = 10 + (i % cols) * (pw + 10)
        cy = 34 + (i // cols) * (ph + gap)
        vals = [v for _, v in daily] + [v for _, v in rolling if v is not None]
        vmax = max(vals, default=0) or 1
        n = max(len(daily) - 1, 1)
        x = lambda k, cx=cx, n=n: cx + 8 + (pw - 16) * k / n
        y = lambda v, cy=cy, vmax=vmax: cy + 22 + (ph - 40) * (1 - v / vmax)
        last = daily[-1][1] if daily else 0
        parts.append(f'<text class="ink" x="{cx + 8}" y="{cy + 12}" font-size="12" font-weight="600">{esc(name)}</text>'
                     f'<text class="ink2" x="{cx + pw - 8}" y="{cy + 12}" font-size="11" text-anchor="end">max {m(vmax)} · last {m(last)}</text>'
                     f'<line class="axis" x1="{cx + 8}" y1="{cy + ph - 18}" x2="{cx + pw - 8}" y2="{cy + ph - 18}" stroke-width="1"/>')
        if daily:
            parts.append(f'<text class="ink2" x="{cx + 8}" y="{cy + ph - 4}" font-size="10">{daily[0][0][5:]}</text>'
                         f'<text class="ink2" x="{cx + pw - 8}" y="{cy + ph - 4}" font-size="10" text-anchor="end">{daily[-1][0][5:]}</text>')
            pts = " ".join(f"{x(k):.1f},{y(v):.1f}" for k, (_, v) in enumerate(daily))
            parts.append(f'<polyline class="l0" points="{pts}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
            rp = [(k, v) for k, (_, v) in enumerate(rolling) if v is not None]
            if rp:
                parts.append(f'<polyline class="l1" points="{" ".join(f"{x(k):.1f},{y(v):.1f}" for k, v in rp)}" stroke-width="2" '
                             f'stroke-linejoin="round" stroke-linecap="round"/>')
                k, v = rp[-1]
                parts.append(f'<circle class="s1" cx="{x(k):.1f}" cy="{y(v):.1f}" r="4" stroke="var(--surface,#fff)" stroke-width="2"/>')
            for k, (d, v) in enumerate(daily):
                parts.append(f'<g><title>{esc(f"{name} {d}: {m(v)}")}</title><rect x="{x(k) - 6:.1f}" y="{cy + 18}" width="12" '
                             f'height="{ph - 36}" fill="transparent"/></g>')
    table = [["series"] + [d[5:] for d, _ in (panels[0][1] if panels else [])]] + \
        [[name] + [m(v) for _, v in daily] for name, daily, _ in panels]
    return Chart(key, title, subtitle, _frame(int(height), "".join(parts)), table, note)


def meters(key, title, subtitle, pools, note="") -> Chart:
    band, top, label_w = 34, 10, 230
    height = top + band * max(len(pools), 1) + 10
    plot_w = W - label_w - 150
    parts = []
    for n, p in enumerate(pools):
        y = top + n * band + 8
        u = p.get("utilization_percent")
        stale = p.get("stale")
        label = f"{p.get('label') or p.get('account')} · {p.get('window')}"
        tip = f"{label}: {u}% used, observed {p.get('observed_at')} ({p.get('age_hours')}h before the window end), resets {p.get('reset_at')}"
        cls = "crit" if (u or 0) >= 90 else "warn" if (u or 0) >= 75 else "s1"
        parts.append(f'<g><title>{esc(tip)}</title><text class="ink" x="{label_w - 10}" y="{y + 13}" font-size="13" text-anchor="end">{esc(label)}</text>'
                     f'<rect class="track" x="{label_w}" y="{y}" width="{plot_w}" height="16" rx="4"/>'
                     f'<rect class="{cls}" x="{label_w}" y="{y}" width="{plot_w * min(u or 0, 100) / 100:.1f}" height="16" rx="4"/>'
                     f'<text class="ink" x="{label_w + plot_w + 8}" y="{y + 13}" font-size="12">{u if u is not None else "-"}%'
                     f'{" · stale " + str(int(p.get("age_hours") or 0)) + "h" if stale else ""}</text></g>')
    if not pools:
        parts.append('<text class="ink2" x="20" y="30" font-size="13">no provider allowance observation available</text>')
    table = [["pool", "used", "observed", "stale", "resets"]] + \
        [[f"{p.get('label') or p.get('account')} {p.get('window')}", f"{p.get('utilization_percent')}%", p.get("observed_at"), "yes" if p.get("stale") else "no", p.get("reset_at")] for p in pools]
    return Chart(key, title, subtitle, _frame(height, "".join(parts)), table, note)


# --- the report's chart set ------------------------------------------------------------------------


def rolling(vals: list[float], k: int = 7) -> list[float | None]:
    return [None if i < k - 1 else sum(vals[i - k + 1:i + 1]) / k for i in range(len(vals))]


def charts_for(s: dict, hist: list[dict]) -> list[Chart]:
    out = []
    tot = s["totals"]["hermes_input"] or 1
    out.append(hbar("workflows", "1 · Where Hermes tokens went",
                    f"Every session counted once, under the workflow its root session started. Sums to {m(s['totals']['hermes_input'])}.",
                    [(w["label"], w["input"], (f"{w['label']}: {m(w['input'])} ({w['share']:.0%}); {m(w['direct'])} direct, "
                      f"{m(w['children'])} in subagents; {w['sessions']} sessions, {w['calls']} calls")) for w in s["workflows"]]))
    sch = s["scheduled"]
    jobs = [j for j in sch["jobs"] if j["tokens"]]
    out.append(hbar("scheduled", "2 · Scheduled jobs (Candybar), tokens each job reported",
                    f"{m(sch['candybar_tokens'])} reported by {len(jobs)} job(s) over {sum(j['runs'] for j in jobs)} runs = {sch['candybar_tokens'] / tot:.1%} of the Hermes total. "
                    f"{len(sch['unmetered'])} agentic job(s) ran but report no tokens.",
                    [(j["name"], j["tokens"], (f"{j['name']}: {m(j['tokens'])} over {j['runs']} runs ({j['token_runs']} spent tokens); "
                      f"schedule {j['schedule']}")) for j in jobs],
                    note="Overlaps the workflow chart: these runs are Hermes cron or oneshot sessions there. Hermes cron sessions by job: "
                         + ", ".join(f"{c['trigger']} ({c['profile']}) {m(c['input'])}" for c in sch["hermes_cron"][:6])))
    pm = s["pm"]
    lab = lambda p: p.get("label") or p["project"]
    dirs = pm.get("directors_active")
    who = f"{pm['desks_active']} PM and director desks" + (f" ({dirs} directors)" if dirs is not None else "")
    out.append(hbar("pm-source", "3 · PM and director desks: all sessions by trigger",
                    f"{who} spent {m(pm['total'])} ({pm['share']:.0%} of Hermes), subagents included.",
                    [(src, v, f"{src}: {m(v)} ({v / (pm['total'] or 1):.0%} of PM)") for src, v in pm["by_source"].items()],
                    note=("By desk class: " + ", ".join(f"{k} {m(v)}" for k, v in (pm.get("by_class") or {}).items()))
                    if pm.get("by_class") else ""))
    out.append(hbar("pm-top", f"4 · PM outliers: top {min(10, pm['desks_active'])} desks",
                    "Share of all PM tokens (directors included, shown by profile); the long tail is folded into Other.",
                    [(lab(p), p["input"], f"{lab(p)} ({p.get('class', 'pm')}): {m(p['input'])}, {p['share']:.0%} of PM") for p in pm["top"]],
                    fmt=m))
    out.append(stacked("pm-subagents", "5 · PM subagents, grouped under their PM",
                       f"delegate_task children resolved through parent_session_id. {pm['child_share']:.0%} of PM tokens went to subagents.",
                       [(lab(p), p["direct"], p["children"]) for p in pm["projects"][:12]], names=("PM session", "its subagents")))
    tri = s["triage"]
    out.append(hbar("triage", "6 · Triage, per ticket", triage_stats(tri),
                    [(f"{t['ticket']}" + (f" [{t['size']}]" if t.get("size") else ""), t["input"],
                      (f"{t['ticket']} ({t['profile']}, {t.get('path') or 'bloodbank'} path): {m(t['input'])} inclusive, "
                      f"{m(t['direct'])} root, {m(t['children'])} in subagents; {t['roots']} triage session(s), {t['calls']} calls; "
                      f"size {t.get('size', 'not observed')}")) for t in tri["tickets"][:12]],
                    note=triage_note(tri)))
    disp = s["dispatch"]
    out.append(hbar("dispatch", "7 · Dispatch / implementation, per ticket",
                    f"{disp['n']} tickets · mean {m(disp['mean'])} · median {m(disp['median'])}",
                    [(t["ticket"], t["input"], f"{t['ticket']} ({t['profile']}): {m(t['input'])}, {m(t['children'])} in subagents")
                     for t in disp["tickets"][:12]]))
    out.append(hbar("specialists", "8 · Named specialists (not PM or director desks)",
                    "Penny, Peter Griffin and the other named agents, all their workflows together.",
                    [(x["profile"], x["input"], f"{x['profile']} ({x['class']}): " + ", ".join(f"{k} {m(v)}" for k, v in x["workflows"].items()))
                     for x in s["specialists"][:12]]))
    cr = s["crank"]
    inter = s["interactive"]
    out.append(hbar("crank-chat", "9 · Crank officers and interactive chat",
                    f"Crank: {cr['sessions']} officer fires, {m(cr['input'])} ({m(cr['per_fire'])} per fire). Chat: telegram/cli sessions by desk.",
                    [(f"crank · {x['profile']}", x["input"], f"crank officer on {x['profile']}: {x['sessions']} fires") for x in cr["by_profile"][:4]]
                    + [(f"chat · {x['profile']}", x["input"], f"interactive on {x['profile']}: {x['sessions']} sessions, {x['calls']} calls") for x in inter[:6]]))
    out.append(hbar("aux", "10 · Auxiliary model calls inside sessions",
                    "background_review, compression, title generation: already inside the totals above (an overlapping diagnostic).",
                    [(a["task"], a["input"], f"{a['task']}: {m(a['input'])} in, {m(a['output'])} out, {a['calls']} calls") for a in s["aux"]]))
    gw = s.get("gateway") or {}
    if gw.get("available"):
        out.append(hbar("gateway", "11 · Gateway consumers (all clients, not just Hermes)",
                        f"{gw['requests']:,} requests and {m(gw['output_tokens'])} output tokens through the AutomaticAI gateway. "
                        "Requests per consumer key; input is kept per account only.",
                        [(c["name"], c["requests"], f"{c['name']}: {c['requests']:,} requests, {m(c['output_tokens'])} output tokens")
                         for c in gw["consumers"][:12]], fmt=lambda v: f"{v:,.0f}", value_name="requests",
                        note="Hindsight's memory ladder is the hindsight-ladder key; claude-code is Jarad's Claude Code. "
                             "Overlaps Hermes: Hermes desks are hermes-* keys."))
    al = s.get("allowance") or {}
    out.append(meters("allowance", "12 · Subscription allowance per pool (provider-reported)",
                      "Context only: utilisation is what the provider reported, never derived from token counts.",
                      al.get("pools") or [], note=al.get("reason") or (
                          "No observation in the 10 days before the day's end for: " + ", ".join(al["missing"]) + "."
                          if al.get("missing") else "")))
    un = s.get("unclassified")
    if un is not None:
        sigs = un.get("signatures") or []
        title = "13 · Unclassified spend, by first-message signature"
        sub = (f"{m(un['input'])} ({un['share']:.0%} of Hermes) went to no named workflow (other bloodbank events, other "
               "sources). Each signature is a candidate for its own workflow.")
        mail = hbar("unclassified", title, sub,
                    [(f"{g['signature']}", g["input"], f"[{g['source']}] {g['signature']}: {m(g['input'])}, {g['sessions']} session(s)")
                     for g in sigs[:12]], label_w=300,
                    note="Signature = the first 6 words of the root session's first message, ticket keys and numbers masked.")
        mail.public = hbar("unclassified", title, sub,
                           [(f"#{g['id']} · {g['source']}", g["input"], (f"signature #{g['id']} ({g['source']}): {m(g['input'])}, "
                             f"{g['sessions']} session(s)")) for g in sigs[:12]],
                           note="Signature text is in the email and the private snapshot, never on this public page.")
        out.append(mail)
    # trends
    days = hist[-29:] + [s] if not hist or hist[-1]["date"] != s["date"] else hist[-30:]
    dates = [h["date"] for h in days]

    def series(fn):
        vals = [fn(h) for h in days]
        return list(zip(dates, vals)), list(zip(dates, rolling(vals)))

    wfv = lambda *keys: (lambda h: sum(w["input"] for w in h["workflows"] if w["key"] in keys))
    panels = [("Hermes total", *series(lambda h: h["totals"]["hermes_input"])),
              ("PM + director desks", *series(lambda h: h["pm"]["total"])),
              ("Dispatch", *series(wfv("dispatch"))), ("Triage", *series(wfv("triage"))),
              ("Unclassified", *series(wfv("bloodbank-other", "other"))), ("Oneshot + tool passes", *series(wfv("oneshot-pass", "tool-pass"))),
              ("Interactive chat", *series(wfv("interactive"))), ("Candybar-reported", *series(lambda h: h["scheduled"]["candybar_tokens"]))]
    out.append(multiples("trends", f"Trends · {len(days)} days", "Daily value in gray, 7-day rolling mean in blue. Same request-time basis every day.", panels))
    return out


# --- outputs ---------------------------------------------------------------------------------------


def png(svg: str, path: Path) -> Path:
    subprocess.run(["rsvg-convert", "-f", "png", "-z", "2", "-o", str(path)], input=svg.encode(), check=True, timeout=60)
    return path


def table_html(rows: list[list], cls="t") -> str:
    if len(rows) <= 1:
        return ""
    head = "".join(f"<th>{esc(c)}</th>" for c in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def saving(a: dict) -> str:
    return f"{m(a['saving_low'])}-{m(a['saving_high'])}" if a.get("saving_high") else "not estimated"


def triage_stats(tri: dict) -> str:
    """The triage subtitle: the inclusive per-ticket figures, then root-only, then the two paths."""
    p90 = m(tri["p90"]) if tri.get("p90") else "n<10"
    line = (f"{tri['n']} tickets · inclusive mean {m(tri['mean'])} · median {m(tri['median'])} · p90 {p90}"
            f" · {tri['retried']} re-triaged")
    root = tri.get("root") or {}
    if root.get("mean") is not None:
        line += f" · root-only mean {m(root['mean'])}"
    paths = tri.get("by_path") or {}
    if paths:
        line += " · " + ", ".join(f"{'sized runner' if k == 'sized' else 'bloodbank (legacy)'} n={v['n']} mean {m(v['mean'])}"
                                  for k, v in paths.items())
    return line + "."


def triage_note(tri: dict) -> str:
    parts = []
    if tri.get("definition"):
        parts.append("Per ticket = " + tri["definition"].split("= ", 1)[-1] + ".")
    if tri.get("by_size"):
        parts.append("By t-shirt size: " + ", ".join(f"{k} n={v['n']} mean {m(v['mean'])}" for k, v in tri["by_size"].items()) + ".")
    else:
        parts.append("Ticket sizes not observed for this day.")
    rec = tri.get("receipts") or {}
    if rec.get("receipts"):
        parts.append(f"Sized runner receipts: {rec['receipts']} ticket run(s), {rec['tickets']} tickets, {m(rec['total'])} incl. output, "
                     f"{rec['over_budget']} over budget; by size: "
                     + ", ".join(f"{k} n={v['n']} mean {m(v['mean'])}" + (f" (budget {m(v['budget'])})" if v.get("budget") else "")
                                 for k, v in rec["by_size"].items())
                     + "; outcomes: " + ", ".join(f"{k} {v}" for k, v in list(rec["outcomes"].items())[:4]) + ".")
    return " ".join(parts)


def kpis(s: dict) -> list[tuple[str, str, str]]:
    tr = s["analysis"]["trend"]["total"]
    if tr.get("dow") is not None:
        wow = f"{tr['dow']:+.0%} vs same day last week"
    elif tr.get("wow") is not None:
        wow = f"7-day sum {tr['wow']:+.0%} vs the 7 before"
    else:
        wow = tr.get("wow_basis", "")
    pm = s["pm"]
    tri = s["triage"]
    return [("Hermes tokens", m(s["totals"]["hermes_input"]), f"7-day mean {m(tr.get('rolling7'))} · {wow}"),
            ("PM + director desks", m(pm["total"]), f"{pm['share']:.0%} of Hermes · {pm['child_share']:.0%} in subagents"),
            ("Triage per ticket", m(tri["mean"]), f"median {m(tri['median'])} · {tri['n']} tickets"
             + (f" · sized runner mean {m(tri['by_path']['sized']['mean'])}" if (tri.get("by_path") or {}).get("sized") else "")),
            ("Scheduled (Candybar)", m(s["scheduled"]["candybar_tokens"]), f"{s['scheduled']['candybar_tokens'] / (s['totals']['hermes_input'] or 1):.1%} of Hermes"),
            ("Preamble per call", m(s["preamble"]["median"]), f"proxy, n={s['preamble']['n']}"),
            ("Gateway requests", f"{(s.get('gateway') or {}).get('requests', 0):,}" if (s.get("gateway") or {}).get("available") else "-",
             "all consumers")]


def trend_line(name: str, t: dict) -> str:
    """One unambiguous sentence: today vs the 7-day mean, vs the same weekday last week, and the 7-day sums."""
    parts = [f"{name}: {m(t['value'])} today, 7-day mean {m(t['rolling7'])}"]
    if t.get("same_day_last_week") is not None:
        parts.append(f"same day last week {m(t['same_day_last_week'])}" + (f" ({t['dow']:+.0%})" if t.get("dow") is not None else ""))
    if t.get("wow") is not None:
        parts.append(f"last 7 days {t['wow']:+.0%} vs the 7 days before")
    return "; ".join(parts) + "."


def synthesis(s: dict) -> dict:
    """Trend lines, anomaly flags and the watch list as short sentences."""
    tr = s["analysis"]["trend"]
    lines = []
    for key, name in [("total", "Hermes total"), ("pm", "PM + director desks"), ("wf:dispatch", "Dispatch"), ("wf:triage", "Triage"),
                      ("wf:oneshot-pass", "Oneshot passes"), ("candybar", "Candybar-reported")]:
        t = tr.get(key) or {}
        if t.get("rolling7") is None:
            continue
        lines.append(trend_line(name, t))
    anomalies = [a["detail"] for a in s["analysis"]["anomalies"] if a["rule"] != "ungated-pass"]
    ungated = [a["subject"] for a in s["analysis"]["anomalies"] if a["rule"] == "ungated-pass"]
    if ungated:
        more = f" and {len(ungated) - 8} more" if len(ungated) > 8 else ""
        anomalies.append(f"{len(ungated)} enabled agent pass(es) have no gate: {', '.join(ungated[:8])}{more}.")
    watch = [w for w in s.get("watch", []) if w["status"] != "resolved"]
    resolved = [w for w in s.get("watch", []) if w["status"] == "resolved" and w.get("resolved_on") == s["date"]]
    corrections = [f"{c['date']} (revision {c.get('from_revision') or '?'} → {c['to_revision']}): " + "; ".join(c["changes"])
                   for c in s.get("corrections") or []]
    return {"trend": lines, "anomalies": anomalies, "watch": watch, "resolved": resolved,
            "history_days": s["analysis"]["history_days"], "corrections": corrections}


def method_notes(s: dict) -> list[str]:
    w = s["window"]
    cov = s["coverage"]
    notes = [(f"Day: {s['date']} 06:00 to {w['end'][:10]} 05:59:59 America/New_York ({w['start']} to {w['end']} UTC, {w['hours']}h; "
             "one shared helper, delonet-daily-report report_window.py)."),
             "Method: " + s["basis"]["hermes"],
             f"Unit: {s['basis']['unit']}.",
             f"{s['spanning']['sessions']} sessions crossed a day boundary and contributed {m(s['spanning']['input'])} here by the even split.",
             ("Overlaps: the workflow chart is the only partition. PM, specialist, triage, scheduled, auxiliary, gateway and allowance "
             "views are slices or other ledgers and are never summed with it. The PM total counts PM desks and director desks."),
             f"Revision {s['basis'].get('revision', 1)}" + (" (provisional: every morning's run rebuilds the 7 days before it, so "
                                                              "sessions still running can move this day until it turns final)"
                                                              if s["basis"].get("provisional") else " (final)") + ".",
             (f"Coverage: Hermes {'complete' if cov['hermes']['complete'] else 'PARTIAL ' + '; '.join(cov['hermes']['errors'][:3])}; "
             f"Candybar {cov['candybar'].get('uncovered_jobs', 0)} busy row(s) without full history for this day; "
             f"gateway {'yes' if cov['gateway'].get('available') else 'no (' + str(cov['gateway'].get('reason')) + ')'}; "
             f"allowance newest {cov['allowance'].get('newest') or 'none'}; ticket sizes: {cov.get('ticket_sizes')}."),
             "No model ran to make this report (0 tokens)."]
    return notes


PAGE_CSS = """
:root{color-scheme:light;--surface:#ffffff;--plane:#f9f9f9;--ink:#191919;--ink2:#666666;--grid:#e7e7e7;--axis:#c2c2c2;
--s1:#257de0;--s2:#f47230;--muted:#c2c2c2;--track:#cce3fd;--warn:#fbb315;--crit:#dc3c3d;--ring:rgba(11,11,11,.10)}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--surface:#191919;--plane:#0b0b0b;--ink:#efefef;
--ink2:#9c9c9c;--grid:#303030;--axis:#474747;--s1:#338ced;--s2:#e76624;--muted:#5a5a5a;--track:#0f4a96;--ring:rgba(255,255,255,.10)}}
:root[data-theme="dark"]{color-scheme:dark;--surface:#191919;--plane:#0b0b0b;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--axis:#474747;
--s1:#338ced;--s2:#e76624;--muted:#5a5a5a;--track:#0f4a96;--ring:rgba(255,255,255,.10)}
*{box-sizing:border-box}body{margin:0;background:var(--plane);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:800px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:40px 0 8px}
.sub{color:var(--ink2);margin:0 0 16px}.card{background:var(--surface);border:1px solid var(--ring);border-radius:12px;padding:16px;margin:16px 0}
.card h3{margin:0;font-size:16px}.card p.s{margin:2px 0 10px;color:var(--ink2);font-size:13px}.note{color:var(--ink2);font-size:13px;margin-top:8px}
svg{width:100%;height:auto;display:block}.chart{overflow-x:auto}.chart svg{min-width:560px}svg text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
.bg{fill:var(--surface)}.ink{fill:var(--ink)}.ink2{fill:var(--ink2)}.grid{stroke:var(--grid)}.axis{stroke:var(--axis)}.s1{fill:var(--s1)}
.s2{fill:var(--s2)}.muted{fill:var(--muted)}.track{fill:var(--track)}.warn{fill:var(--warn)}.crit{fill:var(--crit)}
.l1{stroke:var(--s1);fill:none}.l0{stroke:var(--muted);fill:none}svg g:hover .s1,svg g:hover .s2{opacity:.8}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}.kpi{background:var(--surface);border:1px solid var(--ring);
border-radius:12px;padding:12px}.kpi .l{color:var(--ink2);font-size:13px}.kpi .v{font-size:26px;font-weight:600}.kpi .d{color:var(--ink2);font-size:12px}
details{margin-top:8px}summary{cursor:pointer;color:var(--ink2);font-size:13px}table.t{border-collapse:collapse;width:100%;font-size:13px;
font-variant-numeric:tabular-nums}table.t th,table.t td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--grid)}
.scroll{overflow-x:auto}ul{padding-left:20px}li{margin:4px 0}.tag{font-size:12px;color:var(--ink2)}
a{color:var(--s1)}button.theme{float:right;background:none;border:1px solid var(--ring);color:var(--ink2);border-radius:8px;padding:4px 10px;cursor:pointer}
"""


def page_html(s: dict, charts: list[Chart], links: dict) -> str:
    syn = synthesis(s)
    k = "".join(f'<div class="kpi"><div class="l">{esc(a)}</div><div class="v">{esc(b)}</div><div class="d">{esc(c)}</div></div>' for a, b, c in kpis(s))
    blocks = []
    for c in (x.for_page() for x in charts[:-1]):
        blocks.append(f'<section class="card" id="{c.key}"><h3>{esc(c.title)}</h3><p class="s">{esc(c.subtitle)}</p><div class="chart">{c.svg.replace("<!--STYLE-->", "")}</div>'
                      + (f'<p class="note">{esc(c.note)}</p>' if c.note else "")
                      + f'<details><summary>Table view</summary><div class="scroll">{table_html(c.table)}</div></details></section>')
    trend = charts[-1]
    watch_rows = [["status", "rule", "subject", "first seen", "last seen", "days flagged", "evidence"]] + \
        [[w["status"], w["rule"], w["subject"], w["first_seen"], w["last_seen"], w["occurrences"], w["evidence"]] for w in syn["watch"]]
    act_rows = [["owner", "action", "possible saving (tokens/day)", "basis"]] + \
        [[a["owner"], a["action"], saving(a), a["basis"]] for a in s["actions"]]
    link_html = " · ".join(f'<a href="{esc(u)}">{esc(n)}</a>' for n, u in links.items() if u)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Token Cost {esc(s['date'])}</title><style>{PAGE_CSS}</style></head><body><main>
<button class="theme" onclick="var r=document.documentElement;r.dataset.theme=(r.dataset.theme==='dark'||(!r.dataset.theme&&matchMedia('(prefers-color-scheme: dark)').matches))?'light':'dark'">theme</button>
<h1>Token cost · {esc(s['date'])}</h1><p class="sub">06:00 {esc(s['date'])} to 05:59 next day, America/New_York · generated {esc(s['generated'])} · {link_html}</p>
<div class="kpis">{k}</div>
<h2>Where the tokens went</h2>{''.join(blocks)}
<h2>Trends and anomalies</h2>
{('<section class="card"><h3>Corrections to earlier emails</h3><ul>' + ''.join(f'<li>{esc(x)}</li>' for x in syn['corrections']) + '</ul></section>') if syn['corrections'] else ''}
<section class="card"><h3>{esc(trend.title)}</h3><p class="s">{esc(trend.subtitle)}</p><div class="chart">{trend.svg.replace('<!--STYLE-->', '')}</div>
<details><summary>Table view</summary><div class="scroll">{table_html(trend.table)}</div></details></section>
<section class="card"><h3>Trend</h3><ul>{''.join(f'<li>{esc(x)}</li>' for x in syn['trend']) or '<li>not enough history yet</li>'}</ul>
<h3>Flags today</h3><ul>{''.join(f'<li>{esc(x)}</li>' for x in syn['anomalies']) or '<li>none</li>'}</ul>
<h3>Watch list ({len(syn['watch'])} open)</h3><div class="scroll">{table_html(watch_rows)}</div>
{('<p class="note">Resolved today: ' + esc(', '.join(f"{w['rule']} {w['subject']}" for w in syn['resolved'])) + '</p>') if syn['resolved'] else ''}
<p class="note">Robust z on log tokens vs the trailing 14 days (flag at |z| 3.5 and 1M+), new entrants, 10-point share shifts, triage
tickets over max(10M, 2x the per-ticket median). A watch item resolves after 3 clean days. History: {syn['history_days']} prior days.</p></section>
<h2>Recommended actions</h2><section class="card"><div class="scroll">{table_html(act_rows)}</div>
<p class="note">Savings are scenarios with their basis stated, never achieved savings. Tokens, not dollars: the subscriptions are flat.</p></section>
<h2>Method and coverage</h2><section class="card"><ul>{''.join(f'<li>{esc(x)}</li>' for x in method_notes(s))}</ul></section>
<script type="application/json" id="snapshot-summary">{json.dumps({'date': s['date'], 'totals': s['totals']}).replace('</', '<\\/')}</script>
</main></body></html>"""


def email_html(s: dict, charts: list[Chart], cids: dict, links: dict) -> str:
    syn = synthesis(s)
    ink, ink2, rule = "#191919", "#666666", "#e7e7e7"
    td = f'style="padding:4px 8px;border-bottom:1px solid {rule};font-size:13px;vertical-align:top"'
    tiles = "".join(f'<td style="padding:8px;border:1px solid {rule};border-radius:8px;width:33%"><div style="color:{ink2};font-size:12px">{esc(a)}</div>'
                    f'<div style="font-size:22px;font-weight:600;color:{ink}">{esc(b)}</div><div style="color:{ink2};font-size:11px">{esc(c)}</div></td>'
                    + ("</tr><tr>" if i == 2 else "") for i, (a, b, c) in enumerate(kpis(s)))
    blocks = []
    for c in charts:
        if c.key == "trends":
            continue
        blocks.append(f'<h3 style="font-size:15px;margin:24px 0 2px;color:{ink}">{esc(c.title)}</h3>'
                      f'<p style="margin:0 0 6px;color:{ink2};font-size:12px">{esc(c.subtitle)}</p>'
                      f'<img src="cid:{cids[c.key]}" width="640" alt="{esc(c.title)}" style="width:100%;max-width:640px;height:auto;display:block">'
                      + (f'<p style="margin:4px 0 0;color:{ink2};font-size:12px">{esc(c.note)}</p>' if c.note else ""))
    acts = "".join(f"<tr><td {td}>{esc(a['owner'])}</td><td {td}>{esc(a.get('action_private') or a['action'])}</td><td {td}>"
                   f"{esc(saving(a))}</td></tr>"
                   for a in s["actions"][:12])
    watch = "".join(f"<li>{esc(w['status'])} · {esc(w['rule'])} · {esc(w['subject'])} (since {esc(w['first_seen'])}, {w['occurrences']} day(s)): "
                    f"{esc(w['evidence'])}</li>" for w in syn["watch"][:12])
    link_html = " · ".join(f'<a href="{esc(u)}" style="color:#257de0">{esc(n)}</a>' for n, u in links.items() if u)
    dj = s.get("dev_journal") or {}
    trend_cid = cids.get("trends")
    return f"""<!doctype html><html><body style="margin:0;padding:0;background:#f9f9f9">
<div style="max-width:680px;margin:0 auto;padding:16px;background:#ffffff;font-family:system-ui,-apple-system,'Segoe UI',Arial,sans-serif;color:{ink}">
<h1 style="font-size:20px;margin:0">Token cost · {esc(s['date'])}</h1>
<p style="margin:2px 0 12px;color:{ink2};font-size:13px">06:00 {esc(s['date'])} to 05:59 next day (America/New_York). {link_html}</p>
{('<p style="margin:0 0 12px;color:' + ink2 + ';font-size:12px">' + esc(dj.get('note')) + '</p>') if dj.get('note') else ''}
{('<p style="margin:0 0 12px;color:' + ink2 + ';font-size:12px">The Dev Journal covers ' + esc(dj.get('window')) + '.</p>') if dj.get('window') else ''}
<table role="presentation" style="border-collapse:separate;border-spacing:6px;width:100%"><tr>{tiles}</tr></table>
<h2 style="font-size:17px;margin:24px 0 0">Where the tokens went</h2>
{''.join(blocks)}
<h2 style="font-size:17px;margin:32px 0 4px">Trends and anomalies</h2>
{('<p style="font-size:13px;margin:8px 0 2px"><b>Corrections to earlier emails</b> (those days were rebuilt since you saw them)</p><ul style="font-size:13px;padding-left:18px">'
  + ''.join(f'<li>{esc(x)}</li>' for x in syn['corrections']) + '</ul>') if syn['corrections'] else ''}
{f'<img src="cid:{trend_cid}" width="640" alt="trends" style="width:100%;max-width:640px;height:auto;display:block">' if trend_cid else ''}
<ul style="font-size:13px;padding-left:18px">{''.join(f'<li>{esc(x)}</li>' for x in syn['trend']) or '<li>not enough history yet</li>'}</ul>
<p style="font-size:13px;margin:8px 0 2px"><b>Flags today</b></p>
<ul style="font-size:13px;padding-left:18px">{''.join(f'<li>{esc(x)}</li>' for x in syn['anomalies']) or '<li>none</li>'}</ul>
<p style="font-size:13px;margin:8px 0 2px"><b>Watch list</b> ({len(syn['watch'])} open)</p>
<ul style="font-size:13px;padding-left:18px">{watch or '<li>empty</li>'}</ul>
<h2 style="font-size:17px;margin:32px 0 4px">Recommended actions</h2>
<table role="presentation" style="border-collapse:collapse;width:100%"><tr><th {td}>owner</th><th {td}>action</th><th {td}>possible saving/day</th></tr>{acts}</table>
<p style="color:{ink2};font-size:11px;margin-top:8px">Savings are scenarios, not achieved. Tokens, not dollars.</p>
<h2 style="font-size:15px;margin:28px 0 4px">Method</h2>
<ul style="font-size:11px;color:{ink2};padding-left:18px">{''.join(f'<li>{esc(x)}</li>' for x in method_notes(s))}</ul>
</div></body></html>"""


def text_summary(s: dict) -> str:
    syn = synthesis(s)
    lines = [f"Token cost {s['date']} (06:00-05:59 ET, {s['window']['start']} - {s['window']['end']}), revision {s['basis'].get('revision')}",
             "  " + " | ".join(f"{a} {b}" for a, b, _ in kpis(s)), "Workflows (partition):"]
    lines += [f"  {w['label']}: {m(w['input'])} ({w['share']:.0%}; subagents {m(w['children'])})" for w in s["workflows"]]
    lines.append("Top PM/director desks: " + ", ".join(f"{p.get('label') or p['project']} {m(p['input'])}" for p in s["pm"]["top"][:6]))
    lines.append("Specialists: " + ", ".join(f"{p['profile']} {m(p['input'])}" for p in s["specialists"][:5]))
    un = s.get("unclassified") or {}
    if un.get("signatures"):
        lines.append(f"Unclassified {m(un['input'])} ({un['share']:.0%}): " + "; ".join(
            f"'{g['signature']}' [{g['source']}] {m(g['input'])}" for g in un["signatures"][:4]))
    lines.append("Trend: " + " ".join(syn["trend"][:3]))
    if syn["corrections"]:
        lines.append("Corrections: " + " | ".join(syn["corrections"][:4]))
    lines.append("Flags: " + ("; ".join(syn["anomalies"][:6]) or "none"))
    lines.append(f"Watch: {len(syn['watch'])} open: " + "; ".join(f"{w['rule']} {w['subject']}" for w in syn["watch"][:6]))
    lines.append("Actions: " + " / ".join(f"[{a['owner']}] {(a.get('action_private') or a['action'])[:110]}" for a in s["actions"][:5]))
    if (s.get("artifact") or {}).get("entry_url"):
        lines.append(f"Full report: {s['artifact']['entry_url']}")
    return "\n".join(lines)


@dataclass
class Bundle:
    charts: list[Chart]
    pngs: dict            # key -> Path
    cids: dict            # key -> content id
    site: Path


def render_all(s: dict, hist: list[dict], work: Path, links: dict | None = None) -> Bundle:
    work.mkdir(parents=True, exist_ok=True)
    charts = charts_for(s, [h for h in hist if h["date"] < s["date"]])
    pngs, cids = {}, {}
    for c in charts:
        pngs[c.key] = png(c.themed(LIGHT), work / f"{c.key}.png")
        cids[c.key] = f"{c.key}-{s['date']}"
    site = work / "site"
    site.mkdir(exist_ok=True)
    links = links if links is not None else report_links(s)
    # The page carries every number in its tables; the raw snapshot (with first-message signatures) stays private.
    (site / "index.html").write_text(page_html(s, charts, links), encoding="utf-8")
    return Bundle(charts, pngs, cids, site)


def report_links(s: dict) -> dict:
    dj = s.get("dev_journal") or {}
    return {"Full interactive report": (s.get("artifact") or {}).get("entry_url"),
            f"Dev Journal {s['date']}": dj.get("url"), "its email": dj.get("email_url")}


def inline_attachments(bundle: Bundle) -> list[dict]:
    return [{"filename": f"{k}.png", "content": base64.b64encode(p.read_bytes()).decode(), "content_id": bundle.cids[k],
             "content_type": "image/png"} for k, p in bundle.pngs.items()]
