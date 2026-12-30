"""Quality report rendering (JSON, Markdown, standalone HTML)."""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SEV_ORDER = ["critical", "high", "medium", "low", "info"]


def _visible(findings: list[dict]) -> list[dict]:
    return [f for f in findings if not f.get("suppressed")]


def to_markdown(r: dict[str, Any], title: str = "Project") -> str:
    q0, q1 = r.get("quality_before", {}), r.get("quality_after")
    ex = r.get("execution") or {}
    findings = _visible(r["findings"])
    L: list[str] = []
    L.append(f"# SentinelQA Quality Report - {title}")
    L.append(f"_Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} · SentinelQA "
             f"{r['meta']['version']} · LLM: {r['meta']['llm_provider']} ({r['meta']['llm_model']})_\n")
    L.append("## Summary\n")
    s = r["summary"]
    L.append(f"- **Files analysed:** {s['files']} ({s['source_files']} source, {s['test_files']} test) · "
             f"**Functions:** {s['functions']} · **SLOC:** {s['sloc']}")
    L.append(f"- **Quality score:** {q0.get('overall')} ({q0.get('grade')})"
             + (f" → **{q1['overall']} ({q1['grade']})** after verified fixes" if q1 else ""))
    sc = q0.get("severity_counts", {})
    L.append("- **Findings:** " + ", ".join(f"{sc.get(k, 0)} {k}" for k in SEV_ORDER))
    L.append(f"- **Duplication:** {r['duplication']['duplication_pct']}% · "
             f"**Avg maintainability index:** {r['metrics']['avg_maintainability_index']}")
    gt = r["generated_tests"]
    L.append(f"- **Generated tests:** {gt['count']} (" + ", ".join(f"{k}: {v}" for k, v in gt["engines"].items()) + ")")
    if ex.get("status") == "completed":
        b, a = ex["baseline"], ex["after"]
        L.append(f"- **Tests before:** {b['passed']}/{b['total']} passed, coverage {b['coverage'].get('percent', '-')}%")
        L.append(f"- **Tests after verified fixes:** {a['passed']}/{a['total']} passed, coverage "
                 f"{a['coverage'].get('percent', '-')}%")
        L.append(f"- **Sandbox:** {ex['isolation']['backend']} · network {ex['isolation']['network']} · "
                 f"{ex['sandbox_runs']} isolated runs")
    else:
        L.append("- **Execution:** not approved - tests generated but not run.")

    llm = r.get("llm") or {}
    if llm.get("calls"):
        L.append(f"- **LLM calls:** {llm['calls']} ({llm['successful']} successful, {llm['failed']} failed"
                 f"{', ' + str(llm['unusable_replies']) + ' replies unusable' if llm['unusable_replies'] else ''})")
    else:
        L.append("- **LLM calls:** 0 - every result below comes from the offline engines")

    L.append("\n## Score breakdown\n")
    L.append("| Component | Before | After |\n|---|---|---|")
    for k, v in q0.get("components", {}).items():
        av = q1["components"].get(k) if q1 else None
        L.append(f"| {k} | {'-' if v is None else v} | {'-' if av is None else av} |")

    L.append("\n## Defects by severity\n")
    for sev in SEV_ORDER:
        group = [f for f in findings if f["severity"] == sev and f["category"] != "test_failure"]
        if not group:
            continue
        L.append(f"### {sev.title()} ({len(group)})\n")
        L.append("| Rule | Location | Issue | Recommendation |\n|---|---|---|---|")
        for f in sorted(group, key=lambda x: (x["file"], x["line"])):
            loc = f"`{f['file']}:{f['line']}`" + (f" `{f['symbol']}`" if f.get("symbol") else "")
            msg = (f["title"] + ": " + f["message"]).replace("|", "\\|").replace("\n", " ")
            rec = (f.get("recommendation") or "").replace("|", "\\|")
            L.append(f"| {f['rule_id']}{' / ' + f['cwe'] if f.get('cwe') else ''} | {loc} | {msg} | {rec} |")
        L.append("")

    if ex.get("status") == "completed":
        L.append("## Failed tests - root-cause analysis\n")
        for fa in ex["failure_analysis"]:
            L.append(f"- **{fa['test']}** - `{fa['exception']}` in "
                     f"`{fa.get('symbol') or '?'}` ({fa.get('file') or '?'}:{fa.get('line') or '?'}, "
                     f"confidence {fa['confidence']:.2f})  \n  {fa['explanation']}")
        L.append("\n## Suggested fixes\n")
        for fx in ex["fixes"]:
            status = "✅ verified" if fx["verified"] else ("❌ not verified" if fx["verified"] is False else "• untested")
            L.append(f"### {fx['file']} · `{fx.get('symbol') or 'module'}` - {status} ({fx['strategy']})\n")
            L.append(fx["description"] + "\n")
            v = fx.get("verification") or {}
            if v:
                L.append(f"Fixed tests: {len(v.get('fixed_tests', []))} · regressions: {len(v.get('regressions', []))}\n")
            L.append("```diff\n" + fx["diff"].strip() + "\n```\n")
        rem = ex.get("remaining_failures", [])
        L.append(f"## Remaining failures after verification ({len(rem)})\n")
        L.extend(f"- {t}" for t in rem)
        if rem:
            L.append("\nThese need a human or an LLM-backed run (e.g. unimplemented functions, "
                     "fixes needing new logic).")

    if llm.get("calls"):
        L.append("\n## LLM usage\n")
        L.append("| Purpose | Calls | Usable | Unusable reply | Failed |\n|---|---|---|---|---|")
        L.extend(f"| {p} | {c['calls']} | {c['ok']} | {c['unusable']} | {c['failed']} |"
                 for p, c in llm["by_purpose"].items())
        L.append(f"\nTokens: {llm['input_tokens']} in, {llm['output_tokens']} out · retries: {llm['retries']}\n")
        L.extend(f"- Error ({n}x): `{e.replace('`', '').replace(chr(10), ' ')}`" for e, n in llm["errors"].items())
        rejected = [s for s in llm["suggestions"] if not s["accepted"]]
        L.append(f"\n### Rejected LLM suggestions ({len(rejected)})\n")
        L.extend(f"- **{s['kind']}** for `{s['symbol']}`: {s['reason']}" for s in rejected)

    d = r["dependencies"]
    L.append("\n## Dependencies\n")
    L.append(f"- External packages: {', '.join(d['external']) or 'none'}")
    L.append(f"- Undeclared: {', '.join(d['undeclared']) or 'none'} · Import cycles: {len(d['cycles'])}")
    L.append("\n## Coverage by file\n")
    cov = (ex.get("after") or {}).get("coverage", {}).get("files", {}) if ex else {}
    if cov:
        L.append("| File | Coverage | Missing lines |\n|---|---|---|")
        for f, c in sorted(cov.items()):
            L.append(f"| {f} | {c['percent']}% | {c['missing']} |")
    L.append("\n---\n_The platform never modifies the submitted code. Fixes are applied only to sandboxed copies; "
             "apply `verified_fixes.patch` yourself after review._")
    return "\n".join(L)


def to_html(r: dict[str, Any], title: str = "Project") -> str:
    md = to_markdown(r, title)
    data = html.escape(json.dumps(r, default=str))
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>SentinelQA - {html.escape(title)}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<script src="https://cdn.jsdelivr.net/npm/marked@12/marked.min.js"></script>
<style>body{{font:15px/1.55 system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;color:#1c2330}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0 20px}}td,th{{border:1px solid #dde2ea;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f4f6f9}}code{{background:#f1f3f6;padding:1px 4px;border-radius:4px;font-size:12.5px}}
pre{{background:#0f1720;color:#e6edf3;padding:12px;border-radius:8px;overflow:auto;font-size:12.5px}}h1{{font-size:26px}}h2{{margin-top:36px;border-bottom:1px solid #e5e8ee;padding-bottom:4px}}</style>
</head><body><div id="c"></div><script id="md" type="text/markdown">{html.escape(md)}</script>
<script id="data" type="application/json">{data}</script>
<script>const t=document.getElementById('md').textContent;document.getElementById('c').innerHTML=window.marked?marked.parse(t):'<pre>'+t.replace(/</g,'&lt;')+'</pre>';</script>
</body></html>"""


def write_reports(r: dict[str, Any], out_dir: Path, title: str) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {"json": out_dir / "report.json", "markdown": out_dir / "report.md", "html": out_dir / "report.html"}
    paths["json"].write_text(json.dumps(r, indent=2, default=str))
    paths["markdown"].write_text(to_markdown(r, title))
    paths["html"].write_text(to_html(r, title))
    return {k: str(v) for k, v in paths.items()}
