"""Report generation: SUMMARY.json, CSVs, TEST_REPORT.html, TEST_REPORT.pdf."""
import collections
import html
import json
from pathlib import Path

from .core import (BLOCKED, ERROR, FAIL, PASS, SKIPPED, SEVERITIES, make_bugs, write_csv)


def counts(results):
    c = collections.Counter(r.status for r in results)
    return {k: c.get(k, 0) for k in (PASS, FAIL, ERROR, BLOCKED, SKIPPED)}


def server_reliability(run):
    rows = []
    servers = sorted({e["server"] for e in run.server_events})
    for s in servers:
        for kind in ("REAL", "SIMULATED"):
            ev = [e for e in run.server_events if e["server"] == s and e["kind"] == kind]
            if not ev:
                continue
            ok = sum(1 for e in ev if e["outcome"] == "ok")
            by = collections.Counter(e["outcome"] for e in ev)
            secs = [e["seconds"] for e in ev if e.get("seconds")]
            rows.append(dict(server=s, kind=kind, attempts=len(ev), ok=ok, dead=by.get("dead", 0), timeout=by.get("timeout", 0),
                             error=by.get("error", 0), other=len(ev) - ok - by.get("dead", 0) - by.get("timeout", 0) - by.get("error", 0),
                             success_rate_percent=round(100 * ok / len(ev), 1), avg_seconds=round(sum(secs) / len(secs), 1) if secs else "",
                             note="SIMULATED results measure the application's handling against a mock host, NOT the real host's reliability"
                             if kind == "SIMULATED" else "real host"))
    return rows


def readiness(run, bugs):
    app = [b for b in bugs if b["origin"] == "application"]
    sev = collections.Counter(b["severity"] for b in app)
    real = [r for r in run.results if r.kind == "REAL"]
    real_ok = [r for r in real if r.status == PASS]
    real_blocked = [r for r in real if r.status == BLOCKED]
    if sev["CRITICAL"] or sev["HIGH"]:
        verdict = "NOT READY"
        why = f"{sev['CRITICAL']} critical and {sev['HIGH']} high-severity application bug(s) found."
    elif sev["MEDIUM"]:
        verdict = "CONDITIONAL"
        why = f"{sev['MEDIUM']} medium-severity application bug(s) should be reviewed before release."
    else:
        verdict = "READY (on the evidence collected)" if real_ok else "READY FOR SIMULATED SCENARIOS ONLY"
        why = "No critical/high/medium application bugs among the executed tests."
    caveat = ""
    if real and len(real_blocked) == len(real):
        caveat = ("None of the real-world tests could run (no access to the websites from this machine/session): "
                  "the verdict covers only simulated and offline behaviour. Real download reliability is UNVERIFIED.")
    elif real_blocked:
        caveat = f"{len(real_blocked)} of {len(real)} real-world tests were blocked; real-world coverage is partial."
    elif not real:
        caveat = "No real-world tests were selected in this run."
    return dict(verdict=verdict, reason=why, caveat=caveat, application_bugs_by_severity=dict(sev))


def recommendations(run, bugs):
    recs = []
    for b in bugs:
        if b["origin"] == "application":
            recs.append(f"[{b['severity']}] {b['feature']}: {b['suggested_fix'] if b['suggested_fix'] != 'needs investigation' else b['description']}")
    for lim in run.limitations[:15]:
        recs.append("Limitation: " + lim)
    blocked = [r for r in run.results if r.status == BLOCKED]
    if blocked:
        recs.append(f"{len(blocked)} test(s) were BLOCKED - re-run on a machine with the missing prerequisites to cover them.")
    return recs


def build_summary(run, bugs):
    res = run.results
    by_cat = collections.defaultdict(list)
    for r in res:
        by_cat[r.category].append(r)
    cats = {k: dict(total=len(v), **counts(v)) for k, v in sorted(by_cat.items())}
    by_kind = {k: counts([r for r in res if r.kind == k]) for k in ("REAL", "SIMULATED", "STATIC")}
    dl = run.downloads
    real_dl = [d for d in dl if d.get("real_or_simulated") == "REAL"]
    return dict(
        started=run.started, finished=run.finished, mode=run.mode, report_dir=str(run.dir), totals=dict(total=len(res), **counts(res)),
        by_kind=by_kind, by_category=cats,
        downloads=dict(attempts=len(dl), real_attempts=len(real_dl), real_valid=sum(1 for d in real_dl if d.get("validation") == "valid"),
                       simulated_attempts=len(dl) - len(real_dl)),
        bugs=dict(total=len(bugs), application=sum(1 for b in bugs if b["origin"] == "application"),
                  by_severity={s: sum(1 for b in bugs if b["severity"] == s and b["origin"] == "application") for s in SEVERITIES},
                  test_infrastructure=sum(1 for b in bugs if b["origin"] != "application")),
        readiness=readiness(run, bugs), environment=run.facts.get("environment", {}), limitations=run.limitations,
        note="SIMULATED results are never counted as real-world downloads.")


def write_all(run, make_pdf=True):
    d = run.dir
    bugs = make_bugs(run)
    summary = build_summary(run, bugs)
    rel = server_reliability(run)
    (d / "SUMMARY.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (d / "ALL_TEST_RESULTS.json").write_text(json.dumps(dict(
        summary=summary, results=[r.__dict__ for r in run.results], downloads=run.downloads, performance=run.perf,
        server_reliability=rel, bugs=bugs, inventory=run.inventory), indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    rows = []
    for r in run.results:
        x = {k: v for k, v in r.__dict__.items() if k not in ("logs", "traceback")}
        x["logs"] = "see logs/" + "".join(ch if ch.isalnum() or ch in "_.-" else "_" for ch in r.id) + ".log"
        x["traceback_first_line"] = (r.traceback.strip().splitlines() or [""])[-1][:300]
        rows.append(x)
    write_csv(d / "ALL_TEST_RESULTS.csv", rows, ["id", "category", "feature", "description", "kind", "start", "end", "duration", "expected",
                                                  "actual", "status", "error", "traceback_first_line", "logs", "screenshots", "tags", "severity", "origin"])
    write_csv(d / "BUG_REGISTER.csv", bugs, ["bug_id", "severity", "origin", "feature", "test_id", "description", "reproduction_steps", "expected",
                                              "actual", "error_details", "evidence", "probable_root_cause", "suggested_fix"])
    write_csv(d / "SERVER_RELIABILITY.csv", rel, ["server", "kind", "attempts", "ok", "dead", "timeout", "error", "other", "success_rate_percent", "avg_seconds", "note"])
    write_csv(d / "DOWNLOAD_RESULTS.csv", run.downloads, ["test_id", "real_or_simulated", "website", "content", "season", "episodes", "quality",
                                                          "release_version", "server", "url", "download_seconds", "size_bytes", "speed_mb_s", "sha256",
                                                          "validation", "validation_problems", "media_metadata", "destination", "retry_count", "result"])
    write_csv(d / "PERFORMANCE.csv", run.perf, ["test_id", "kind", "metric", "workload", "seconds", "peak_rss_mb", "avg_cpu_percent", "note"])
    (d / "INVENTORY.json").write_text(json.dumps(run.inventory, indent=1), encoding="utf-8")
    html_path = write_html(run, summary, bugs, rel)
    pdf_note = ""
    if make_pdf:
        try:
            write_pdf(run, summary, bugs, rel)
        except Exception as e:                                       # keep going: HTML + CSV + JSON already exist
            pdf_note = f"PDF not generated: {type(e).__name__}: {e} (install reportlab)"
            run.limitations.append(pdf_note)
    return summary, bugs, pdf_note


# ---------------------------------------------------------------------------------------------- HTML
CSS = """body{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#f4f5f7;color:#1c1e21}
header{background:#1f2a44;color:#fff;padding:22px 32px}main{padding:20px 32px;max-width:1300px;margin:auto}
h1{margin:0;font-size:26px}h2{border-bottom:2px solid #1f2a44;padding-bottom:4px;margin-top:34px}
table{border-collapse:collapse;width:100%;background:#fff;font-size:13px;margin:10px 0}th,td{border:1px solid #d9dce1;padding:5px 8px;text-align:left;vertical-align:top}
th{background:#e8ebf2}.PASS{color:#0a7d33;font-weight:700}.FAIL{color:#c0152f;font-weight:700}.ERROR{color:#b35c00;font-weight:700}
.BLOCKED{color:#6b4fbb;font-weight:700}.SKIPPED{color:#777}.REAL{background:#d9f2e3;padding:1px 6px;border-radius:8px}.SIMULATED{background:#fff1c9;padding:1px 6px;border-radius:8px}
.STATIC{background:#e3e8f5;padding:1px 6px;border-radius:8px}.card{background:#fff;border:1px solid #d9dce1;padding:12px 16px;border-radius:6px;margin:8px 0}
.big{font-size:22px;font-weight:700}.grid{display:flex;gap:12px;flex-wrap:wrap}.grid .card{min-width:120px;text-align:center}
pre{background:#10131a;color:#d6deeb;padding:10px;overflow:auto;font-size:12px;max-height:280px}details{margin:4px 0}img{max-width:420px;border:1px solid #ccc;margin:4px}
.verdict{font-size:20px;font-weight:700;padding:10px 16px;border-radius:6px;display:inline-block}.NOT{background:#f8d7da}.COND{background:#fff3cd}.OK{background:#d4edda}"""


def esc(x):
    return html.escape(str(x if x is not None else ""))


def table(rows, cols, cls_col=None):
    h = "<table><tr>" + "".join(f"<th>{esc(c)}</th>" for c in cols) + "</tr>"
    for r in rows:
        h += "<tr>" + "".join(f"<td class='{esc(r.get(c)) if c == cls_col or c in ('status', 'kind') else ''}'>{esc(r.get(c))}</td>" for c in cols) + "</tr>"
    return h + "</table>" if rows else "<p><i>none</i></p>"


def write_html(run, s, bugs, rel):
    rd = s["readiness"]
    vcls = "NOT" if rd["verdict"].startswith("NOT") else "COND" if rd["verdict"].startswith("COND") else "OK"
    t = s["totals"]
    out = [f"<!doctype html><html><head><meta charset=utf-8><title>WitAnime Downloader - Test Report</title><style>{CSS}</style></head><body>",
           f"<header><h1>WitAnime Downloader - Automated Test Report</h1><div>{esc(run.started)} &rarr; {esc(run.finished)} &nbsp;|&nbsp; mode: {esc(run.mode)}</div></header><main>",
           "<h2>1. Overall results</h2><div class='grid'>"]
    for k in ("total", "PASS", "FAIL", "ERROR", "BLOCKED", "SKIPPED"):
        out.append(f"<div class='card'><div class='big {k}'>{t[k]}</div>{k}</div>")
    out.append("</div>")
    out.append("<h3>By test kind (real and simulated are never mixed)</h3>" + table(
        [dict(kind=k, **v) for k, v in s["by_kind"].items()], ["kind", "PASS", "FAIL", "ERROR", "BLOCKED", "SKIPPED"]))
    out.append(f"<h2>Release readiness</h2><div class='verdict {vcls}'>{esc(rd['verdict'])}</div><p>{esc(rd['reason'])}</p>"
               + (f"<p><b>Caveat:</b> {esc(rd['caveat'])}</p>" if rd["caveat"] else ""))
    out.append("<h2>2. Feature-by-feature results</h2>" + table(
        [dict(category=k, **v) for k, v in s["by_category"].items()], ["category", "total", "PASS", "FAIL", "ERROR", "BLOCKED", "SKIPPED"]))
    out.append("<h3>Feature inventory</h3>" + table(run.inventory.get("features", []), ["area", "feature", "status", "evidence", "how_tested"]))
    out.append("<h2>3. Bugs</h2>" + table(bugs, ["bug_id", "severity", "origin", "feature", "test_id", "description", "expected", "actual", "probable_root_cause", "suggested_fix"]))
    out.append("<h2>4. Download attempts</h2>" + table(run.downloads, ["test_id", "real_or_simulated", "server", "quality", "release_version", "size_bytes",
                                                                         "download_seconds", "validation", "validation_problems", "destination"]))
    out.append("<h2>5. Server reliability</h2>" + table(rel, ["server", "kind", "attempts", "ok", "dead", "timeout", "error", "success_rate_percent", "note"]))
    out.append("<h2>6. Performance</h2>" + table(run.perf, ["test_id", "kind", "metric", "workload", "seconds", "peak_rss_mb", "avg_cpu_percent", "note"]))
    out.append("<h2>7. All test cases</h2>")
    for r in run.results:
        shots = "".join(f"<a href='{esc(p)}'><img src='{esc(p)}'></a>" for p in r.screenshots)
        out.append(f"<details {'open' if r.status in (FAIL, ERROR) else ''}><summary><span class='{r.status}'>{r.status}</span> "
                   f"<b>{esc(r.id)}</b> [{esc(r.category)} / {esc(r.feature)}] <span class='{r.kind}'>{r.kind}</span> - {esc(r.description)} ({r.duration:.1f}s)</summary>"
                   f"<div class='card'><b>Expected:</b> {esc(r.expected)}<br><b>Actual:</b> {esc(r.actual)}<br>"
                   + (f"<b>Error:</b> {esc(r.error)}<br>" if r.error else "") + f"<b>Time:</b> {esc(r.start)} - {esc(r.end)}<br>"
                   + (f"<b>Reproduce:</b> <code>{esc(r.repro)}</code><br>" if r.status in (FAIL, ERROR) else "")
                   + (f"<pre>{esc(r.traceback)}</pre>" if r.traceback else "") + f"<details><summary>log</summary><pre>{esc(r.logs)}</pre></details>{shots}</div></details>")
    out.append("<h2>8. Environment and limitations</h2><pre>" + esc(json.dumps(s["environment"], indent=1)) + "</pre>"
               + "<ul>" + "".join(f"<li>{esc(x)}</li>" for x in run.limitations) + "</ul>")
    out.append("<h2>9. Recommendations</h2><ul>" + "".join(f"<li>{esc(x)}</li>" for x in recommendations(run, bugs)) + "</ul>")
    out.append("</main></body></html>")
    p = run.dir / "TEST_REPORT.html"
    p.write_text("".join(out), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------------------------- PDF
def write_pdf(run, s, bugs, rel):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    st = getSampleStyleSheet()
    small = st["BodyText"].clone("small", fontSize=7, leading=8.5)
    doc = SimpleDocTemplate(str(run.dir / "TEST_REPORT.pdf"), pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title="WitAnime Downloader Test Report")
    P = lambda t, style="BodyText": Paragraph(html.escape(str(t)).replace("\n", "<br/>"), st[style] if isinstance(style, str) else style)

    def tbl(rows, cols, widths=None):
        if not rows:
            return P("none")
        data = [[Paragraph(f"<b>{html.escape(c)}</b>", small) for c in cols]]
        for r in rows:
            data.append([Paragraph(html.escape(str(r.get(c, "") if r.get(c, "") is not None else ""))[:400], small) for c in cols])
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8ebf2")), ("GRID", (0, 0), (-1, -1), .25, colors.grey),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    rd, t = s["readiness"], s["totals"]
    story = [P("WitAnime Downloader - Automated Test Report", "Title"), P(f"{run.started}  ->  {run.finished}   |   mode: {run.mode}"), Spacer(1, 6),
             P(f"Total {t['total']}   PASS {t['PASS']}   FAIL {t['FAIL']}   ERROR {t['ERROR']}   BLOCKED {t['BLOCKED']}   SKIPPED {t['SKIPPED']}", "Heading3"),
             P(f"Release readiness: {rd['verdict']}", "Heading2"), P(rd["reason"])]
    if rd["caveat"]:
        story.append(P("Caveat: " + rd["caveat"]))
    story += [P("Results by kind (REAL / SIMULATED are never mixed)", "Heading2"),
              tbl([dict(kind=k, **v) for k, v in s["by_kind"].items()], ["kind", "PASS", "FAIL", "ERROR", "BLOCKED", "SKIPPED"]),
              P("Results by category", "Heading2"),
              tbl([dict(category=k, **v) for k, v in s["by_category"].items()], ["category", "total", "PASS", "FAIL", "ERROR", "BLOCKED", "SKIPPED"]),
              P("Bugs", "Heading2"),
              tbl(bugs, ["bug_id", "severity", "origin", "feature", "description", "actual", "suggested_fix"]),
              P("Server reliability", "Heading2"), tbl(rel, ["server", "kind", "attempts", "ok", "dead", "timeout", "error", "success_rate_percent"]),
              PageBreak(), P("Download attempts", "Heading2"),
              tbl(run.downloads, ["test_id", "real_or_simulated", "server", "quality", "size_bytes", "validation", "validation_problems"]),
              P("Performance", "Heading2"), tbl(run.perf, ["test_id", "metric", "workload", "seconds", "peak_rss_mb", "avg_cpu_percent"]),
              PageBreak(), P("All test cases", "Heading2"),
              tbl([dict(id=r.id, status=r.status, kind=r.kind, feature=r.feature, description=r.description, actual=r.actual[:160],
                        seconds=f"{r.duration:.1f}") for r in run.results], ["id", "status", "kind", "feature", "description", "actual", "seconds"]),
              P("Limitations and recommendations", "Heading2")]
    story += [P("- " + x) for x in recommendations(run, bugs)]
    doc.build(story)
