"use strict";
// SentinelQA dashboard - dependency-free. All server data is escaped before rendering.

const $ = (s, el = document) => el.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SEV = ["critical", "high", "medium", "low", "info"];
const SEV_COLOR = { critical: "var(--critical)", high: "var(--serious)", medium: "var(--warning)", low: "var(--low)", info: "var(--info)" };
const SEV_ICON = { critical: "⛔", high: "▲", medium: "●", low: "○", info: "·" };
const state = { project: null, analysis: null, report: null, tab: "defects", poll: null, filters: { sev: "", cat: "", q: "" } };

const tokenInput = $("#token");
tokenInput.value = sessionStorage.getItem("sqa_token") || "";
tokenInput.addEventListener("change", () => { sessionStorage.setItem("sqa_token", tokenInput.value); boot(); });

const execInput = $("#execToken");
execInput.value = sessionStorage.getItem("sqa_exec") || "";
execInput.addEventListener("change", () => sessionStorage.setItem("sqa_exec", execInput.value));

async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (execInput.value) headers["X-Exec-Token"] = execInput.value;
  if (tokenInput.value) headers["X-API-Key"] = tokenInput.value;
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const r = await fetch(path, { ...opts, headers });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) { /* ignore */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r.text();
}

// ------------------------------------------------------------------ health & projects
async function boot() {
  try {
    const h = await api("/api/health");
    $("#health").innerHTML = [
      `LLM: ${esc(h.llm_provider)}${h.llm_provider !== "offline" ? " · " + esc(h.llm_model) : ""}`,
      `Sandbox: ${esc(h.sandbox.backend)} · network ${esc(h.sandbox.network)}`,
      h.execution_restricted ? "Demo mode: running tests needs an execution token" : "",
      `v${esc(h.version)}`,
    ].filter(Boolean).map((t) => `<span class="pill">${t}</span>`).join("");
  } catch (e) { $("#health").innerHTML = `<span class="pill">${esc(e.message)}</span>`; }
  loadProjects();
}

async function loadProjects() {
  let ps = [];
  try { ps = await api("/api/projects"); } catch (e) { $("#projects").innerHTML = `<li class="muted">${esc(e.message)}</li>`; return; }
  $("#projects").innerHTML = ps.length ? "" : `<li class="muted">No projects yet</li>`;
  for (const p of ps) {
    const li = document.createElement("li");
    li.innerHTML = `<span>${esc(p.name)}</span><span class="small muted">${p.analyses} run${p.analyses === 1 ? "" : "s"}</span>`;
    if (state.project && state.project.id === p.id) li.classList.add("active");
    li.onclick = () => openProject(p);
    $("#projects").appendChild(li);
  }
}

$("#uploadForm").onsubmit = async (ev) => {
  ev.preventDefault();
  const f = $("#zipFile").files[0];
  if (!f) return;
  const fd = new FormData(); fd.append("file", f);
  msg("Uploading…");
  try { const p = await api("/api/projects/upload", { method: "POST", body: fd }); msg("Uploaded ✓"); await loadProjects(); openProject(p); }
  catch (e) { msg(e.message, true); }
};
$("#gitForm").onsubmit = async (ev) => {
  ev.preventDefault();
  msg("Cloning…");
  try {
    const p = await api("/api/projects/git", { method: "POST", json: { url: $("#gitUrl").value.trim(), ref: $("#gitRef").value.trim() || null } });
    msg("Cloned ✓"); await loadProjects(); openProject(p);
  } catch (e) { msg(e.message, true); }
};
function msg(t, err) { const m = $("#formMsg"); m.textContent = t; m.style.color = err ? "var(--critical)" : ""; }

// ------------------------------------------------------------------ project view
async function openProject(p) {
  state.project = p; clearInterval(state.poll);
  loadProjects();
  const view = $("#projectView").content.cloneNode(true);
  $(".pname", view).textContent = p.name;
  $(".psrc", view).textContent = `${p.source_type}: ${p.source_ref || ""}`;
  const form = $(".runForm", view);
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    const exec = form.exec.checked;
    if (exec && !confirm("Run this project's tests (and generated tests) inside the isolated sandbox?\n\nThe original code is never modified.")) return;
    let a;
    try { a = await api(`/api/projects/${p.id}/analyses`, { method: "POST", json: { llm_provider: form.llm.value, allow_execution: exec, repair: form.repair.checked } }); }
    catch (e) { alert(e.message); return; }
    openAnalysis(a.id);
    listRuns();
  };
  $("#main").innerHTML = ""; $("#main").appendChild(view);
  const runs = await listRuns();
  if (runs.length) openAnalysis(runs[0].id);
}

async function listRuns() {
  const runs = await api(`/api/analyses?project_id=${state.project.id}`);
  $(".runs").innerHTML = runs.length ? "Runs: " + runs.map((r) =>
    `<a data-id="${esc(r.id)}">${new Date(r.created_at * 1000).toLocaleString()} · ${esc(r.status)}${r.quality_before != null ? ` · ${r.quality_before}${r.quality_after != null ? "→" + r.quality_after : ""}` : ""}</a>`).join("") : "No runs yet.";
  $(".runs").querySelectorAll("a").forEach((a) => (a.onclick = () => openAnalysis(a.dataset.id)));
  return runs;
}

async function openAnalysis(id) {
  clearInterval(state.poll);
  const tick = async () => {
    const a = await api(`/api/analyses/${id}`);
    state.analysis = a;
    if (a.status === "queued" || a.status === "running") { renderProgress(a); return; }
    clearInterval(state.poll);
    if (a.status === "failed") { $(".analysis").innerHTML = `<div class="banner err"><div><b>Analysis failed</b><div class="small">${esc(a.error)}</div></div></div>`; return; }
    state.report = await api(`/api/analyses/${id}/report`);
    renderAnalysis();
    listRuns();
  };
  await tick();
  if (state.analysis && ["queued", "running"].includes(state.analysis.status)) state.poll = setInterval(tick, 1200);
}

function renderProgress(a) {
  $(".analysis").innerHTML = `<div class="card"><b>${esc(a.stage || a.status)}</b>
    <div class="progress"><div style="width:${Math.round((a.progress || 0) * 100)}%"></div></div>
    <div class="small muted">${Math.round((a.progress || 0) * 100)}%</div></div>`;
}

// ------------------------------------------------------------------ analysis view
function kpi(label, value, sub, up) {
  return `<div class="kpi"><div class="label">${label}</div><div class="value">${value}</div><div class="delta ${up ? "up" : ""}">${sub || "&nbsp;"}</div></div>`;
}

function renderAnalysis() {
  const r = state.report, a = state.analysis, ex = r.execution || {};
  const q0 = r.quality_before, q1 = r.quality_after;
  const done = ex.status === "completed";
  const b = done ? ex.baseline : null, af = done ? ex.after : null;
  const visible = r.findings.filter((f) => !f.suppressed);
  let html = "";
  if (!done) {
    html += `<div class="banner"><div><b>Execution not approved.</b> ${r.generated_tests.count} tests were generated but nothing was run.
      Approve to run the project's tests and the generated tests in the isolated sandbox, analyse failures and verify fixes.</div>
      <button id="approveBtn">Approve sandboxed execution</button></div>`;
  }
  html += `<div class="kpis">
    ${kpi("Quality score", `${q1 ? q1.overall : q0.overall}<span class="grade">${esc(q1 ? q1.grade : q0.grade)}</span>`, q1 ? `was ${q0.overall} (${esc(q0.grade)}) before fixes` : "static + metrics only", q1 && q1.overall > q0.overall)}
    ${kpi("Open findings", visible.length, `${q0.severity_counts.critical} critical · ${q0.severity_counts.high} high`)}
    ${done ? kpi("Tests passing", `${af.passed}/${af.total}`, `was ${b.passed}/${b.total} at baseline`, af.passed > b.passed) : kpi("Generated tests", r.generated_tests.count, Object.entries(r.generated_tests.engines).map(([k, v]) => `${k} ${v}`).join(" · "))}
    ${done ? kpi("Coverage", `${af.coverage.percent ?? "-"}%`, `was ${b.coverage.percent ?? "-"}%`, (af.coverage.percent || 0) > (b.coverage.percent || 0)) : ""}
    ${done ? kpi("Verified fixes", ex.fixes.filter((f) => f.verified).length, `${ex.sandbox_runs} isolated sandbox runs`) : ""}
    ${r.llm ? kpi("LLM calls", r.llm.calls, r.llm.calls ? `${r.llm.successful} successful, ${r.llm.failed} failed` : "offline engines only") : ""}
    ${kpi("Duplication", `${r.duplication.duplication_pct}%`, `MI ${r.metrics.avg_maintainability_index}`)}
  </div>`;
  html += `<div class="grid2"><div class="card"><h3>Findings by severity</h3>${sevChart(visible)}</div>
    <div class="card"><h3>Score components</h3>${componentTable(q0, q1)}</div></div>`;
  const tabs = [["defects", `Defects (${visible.length})`], ["failures", `Failed tests (${done ? ex.failure_analysis.length : "-"})`],
    ["fixes", `Fixes (${done ? ex.fixes.length : "-"})`], ["tests", `Generated tests (${r.generated_tests.count})`],
    ["coverage", "Coverage"], ["deps", "Dependencies"], ["learning", "Learning"], ["report", "Report"]];
  html += `<div class="tabs">${tabs.map(([k, l]) => `<button data-tab="${k}" class="${state.tab === k ? "active" : ""}">${l}</button>`).join("")}</div><div class="tabpanel" id="tabpanel"></div>`;
  $(".analysis").innerHTML = html;
  const ab = $("#approveBtn");
  if (ab) ab.onclick = async () => {
    if (!confirm("Approve running the tests in the isolated sandbox? Fixes are only applied to throw-away copies.")) return;
    try { await api(`/api/analyses/${a.id}/approve-execution`, { method: "POST" }); }
    catch (e) { alert(e.message); return; }
    openAnalysis(a.id);
  };
  $(".tabs").querySelectorAll("button").forEach((btn) => (btn.onclick = () => { state.tab = btn.dataset.tab; renderAnalysis(); }));
  renderTab();
}

function sevChart(findings) {
  const counts = Object.fromEntries(SEV.map((s) => [s, findings.filter((f) => f.severity === s).length]));
  const max = Math.max(1, ...Object.values(counts));
  return `<div class="hbar">${SEV.map((s) => `
    <div><span class="sev-dot" style="background:${SEV_COLOR[s]}"></span>${SEV_ICON[s]} ${s}</div>
    <div class="track" title="${s}: ${counts[s]}"><div class="fill" style="width:${(counts[s] / max) * 100}%;background:${SEV_COLOR[s]}"></div></div>
    <div class="num">${counts[s]}</div>`).join("")}</div>`;
}

function componentTable(q0, q1) {
  const rows = Object.keys(q0.components).map((k) => {
    const v0 = q0.components[k], v1 = q1 ? q1.components[k] : null;
    const d = v0 != null && v1 != null ? v1 - v0 : null;
    return `<tr><td>${esc(k)}</td><td>${v0 ?? "-"}</td><td>${v1 ?? "-"}</td><td class="${d > 0 ? "status-ok" : ""}">${d == null ? "" : (d > 0 ? "+" : "") + d.toFixed(1)}</td></tr>`;
  }).join("");
  return `<table><tr><th>Component</th><th>Before</th><th>After fixes</th><th>Δ</th></tr>${rows}</table>`;
}

function renderTab() {
  const p = $("#tabpanel"), r = state.report, ex = r.execution || {};
  const fn = { defects: tabDefects, failures: tabFailures, fixes: tabFixes, tests: tabTests, coverage: tabCoverage, deps: tabDeps, learning: tabLearning, report: tabReport }[state.tab];
  fn(p, r, ex);
}

function tabDefects(p, r) {
  const f = state.filters;
  const cats = [...new Set(r.findings.map((x) => x.category))].sort();
  p.innerHTML = `<div class="filters">
    <select id="fSev"><option value="">All severities</option>${SEV.map((s) => `<option ${f.sev === s ? "selected" : ""}>${s}</option>`).join("")}</select>
    <select id="fCat"><option value="">All categories</option>${cats.map((c) => `<option ${f.cat === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>
    <input id="fQ" placeholder="Search file, rule, text…" value="${esc(f.q)}"></div><div id="dtable"></div>`;
  const draw = () => {
    const q = f.q.toLowerCase();
    const rows = r.findings.filter((x) => (!f.sev || x.severity === f.sev) && (!f.cat || x.category === f.cat) &&
      (!q || `${x.file} ${x.rule_id} ${x.title} ${x.message} ${x.symbol}`.toLowerCase().includes(q)))
      .sort((a, b) => SEV.indexOf(a.severity) - SEV.indexOf(b.severity) || a.file.localeCompare(b.file) || a.line - b.line);
    $("#dtable").innerHTML = `<table><tr><th>Severity</th><th>Issue</th><th>Location</th><th>Recommended fix</th><th>Feedback</th></tr>
      ${rows.map((x) => `<tr class="${x.suppressed ? "suppressed" : ""}">
        <td><span class="sev"><span class="sev-dot" style="background:${SEV_COLOR[x.severity]}"></span>${SEV_ICON[x.severity]} ${x.severity}</span></td>
        <td><b>${esc(x.title)}</b> <span class="tag">${esc(x.rule_id)}</span> <span class="tag">${esc(x.category)}</span> <span class="tag">${esc(x.source)}</span>${x.cwe ? ` <span class="tag">${esc(x.cwe)}</span>` : ""}
          <div class="small">${esc(x.message)}</div>${x.snippet ? `<pre>${esc(x.snippet)}</pre>` : ""}</td>
        <td class="small"><code>${esc(x.file)}:${x.line}</code><br>${esc(x.symbol || "")}</td>
        <td class="small">${esc(x.recommendation || "")}</td>
        <td class="fb small">${x.feedback ? esc(x.feedback.replace("_", " ")) :
          `<button class="ghost" data-fp="${esc(x.fingerprint)}" data-rule="${esc(x.rule_id)}" data-v="confirmed" title="Real issue">✓</button><button class="ghost" data-fp="${esc(x.fingerprint)}" data-rule="${esc(x.rule_id)}" data-v="false_positive" title="False positive">✗</button>`}</td></tr>`).join("")}</table>`;
    $("#dtable").querySelectorAll("button[data-v]").forEach((b) => (b.onclick = async () => {
      const res = await api("/api/feedback", { method: "POST", json: { analysis_id: state.analysis.id, fingerprint: b.dataset.fp, rule_id: b.dataset.rule, verdict: b.dataset.v } });
      const x = r.findings.find((y) => y.fingerprint === b.dataset.fp); if (x) x.feedback = b.dataset.v;
      b.parentElement.textContent = `${b.dataset.v.replace("_", " ")} · rule precision ${res.precision}`;
    }));
  };
  $("#fSev").onchange = (e) => { f.sev = e.target.value; draw(); };
  $("#fCat").onchange = (e) => { f.cat = e.target.value; draw(); };
  $("#fQ").oninput = (e) => { f.q = e.target.value; draw(); };
  draw();
}

function needExec(p) { p.innerHTML = `<p class="muted">Available after sandboxed execution is approved.</p>`; }

function tabFailures(p, r, ex) {
  if (ex.status !== "completed") return needExec(p);
  if (!ex.failure_analysis.length) { p.innerHTML = `<p>No failing tests at baseline 🎉</p>`; return; }
  const remaining = new Set(ex.remaining_failures);
  p.innerHTML = ex.failure_analysis.map((fa) => `<div class="cause">
    <div><b>${esc(fa.test.split("::").pop())}</b> <span class="tag">${esc(fa.exception)}</span> <span class="tag">${esc(fa.source)} · conf ${fa.confidence.toFixed(2)}</span>
      ${remaining.has(fa.test) ? `<span class="status-bad">still failing</span>` : `<span class="status-ok">✓ fixed by verified patch</span>`}</div>
    <div class="small muted">${esc(fa.test)}</div>
    <div class="kv" style="margin-top:6px"><div class="muted">Faulty code</div><div><code>${esc(fa.file || "?")}:${fa.line ?? "?"}</code> ${esc(fa.symbol || "")}</div>
      ${fa.expected != null ? `<div class="muted">Expected / actual</div><div><code>${esc(fa.expected)}</code> / <code>${esc(fa.actual)}</code></div>` : ""}
      <div class="muted">Likely cause</div><div>${esc(fa.explanation)}</div></div></div>`).join("");
}

function diffHtml(d) {
  return `<pre class="diff">${d.trimEnd().split("\n").map((l) => `<span class="${l.startsWith("+") && !l.startsWith("+++") ? "a" : l.startsWith("-") && !l.startsWith("---") ? "d" : l.startsWith("@@") ? "h" : ""}">${esc(l) || " "}</span>`).join("")}</pre>`;
}

function tabFixes(p, r, ex) {
  if (ex.status !== "completed") return needExec(p);
  const id = state.analysis.id;
  p.innerHTML = `<div class="filters"><a href="#" id="dlApproved">⬇ Download approved fixes (.patch)</a> · <a href="#" id="dlVerified">⬇ All verified fixes (.patch)</a>
    <span class="small muted">Patches are applied by you - the platform never edits the original code.</span></div>` +
    (ex.fixes.length ? ex.fixes.map((f) => `<div class="fix"><header>
      <div><b>${esc(f.file)}</b> · <code>${esc(f.symbol || "module")}</code> <span class="tag">${esc(f.strategy)}</span>
        ${f.verified ? `<span class="status-ok">✓ verified in sandbox</span>` : f.verified === false ? `<span class="status-bad">✗ not verified</span>` : `<span class="muted">untested</span>`}
        ${f.verification && f.verification.fixed_tests ? `<span class="small muted"> · fixes ${f.verification.fixed_tests.length} test(s), ${f.verification.regressions.length} regressions</span>` : ""}</div>
      <div>${f.decision ? `<b>${esc(f.decision)}</b>` : f.verified ? `<button data-fix="${esc(f.fix_id)}" data-d="approved">Approve</button> <button class="ghost" data-fix="${esc(f.fix_id)}" data-d="rejected">Reject</button>` : `<button class="ghost" data-fix="${esc(f.fix_id)}" data-d="rejected">Dismiss</button>`}</div></header>
      <div class="small" style="margin:6px 0">${esc(f.description)}</div>${diffHtml(f.diff)}</div>`).join("") : `<p class="muted">No fixes proposed.</p>`);
  p.querySelectorAll("button[data-fix]").forEach((b) => (b.onclick = async () => {
    try { await api(`/api/analyses/${id}/fixes/${b.dataset.fix}`, { method: "POST", json: { decision: b.dataset.d } });
      ex.fixes.find((x) => x.fix_id === b.dataset.fix).decision = b.dataset.d; renderTab(); } catch (e) { alert(e.message); }
  }));
  const dl = async (scope, name) => { const t = await api(`/api/analyses/${id}/patch?scope=${scope}`); const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([t || "# no changes\n"], { type: "text/x-diff" })); a.download = name; a.click(); };
  $("#dlApproved").onclick = (e) => { e.preventDefault(); dl("approved", "approved_fixes.patch"); };
  $("#dlVerified").onclick = (e) => { e.preventDefault(); dl("verified", "verified_fixes.patch"); };
}

function tabTests(p, r) {
  const files = Object.entries(r.generated_tests.code || {});
  p.innerHTML = `<p class="small muted">Engines: ${Object.entries(r.generated_tests.engines).map(([k, v]) => `${esc(k)} ${v}`).join(" · ")}.
    Spec tests are mined from docstring examples, property tests check determinism, input immutability and crash-freedom on boundary inputs,
    LLM tests encode intent from names/docstrings.</p>` +
    files.map(([f, code]) => `<h3><code>${esc(f)}</code></h3><pre>${esc(code)}</pre>`).join("");
}

function tabCoverage(p, r, ex) {
  if (ex.status !== "completed") return needExec(p);
  const files = Object.entries(ex.after.coverage.files || {}).sort((a, b) => a[1].percent - b[1].percent);
  p.innerHTML = `<p class="small muted">Line + branch coverage after verified fixes (generated and existing tests). Test files excluded.</p>
    <div class="hbar" style="grid-template-columns: 220px 1fr 60px">${files.map(([f, c]) => `
    <div title="${esc(f)}"><code>${esc(f)}</code></div><div class="track" title="${esc(f)}: ${c.percent}% · missing lines ${esc((c.missing_lines || []).join(", "))}">
    <div class="fill" style="width:${c.percent}%;background:var(--seq)"></div></div><div class="num">${c.percent}%</div>`).join("")}</div>`;
}

function tabDeps(p, r) {
  const d = r.dependencies;
  p.innerHTML = `<div class="kv"><div class="muted">External packages</div><div>${Object.entries(d.external).map(([k, v]) => `<span class="tag">${esc(k)} ×${v}</span>`).join(" ") || "none"}</div>
    <div class="muted">Declared requirements</div><div>${d.declared.map((x) => `<span class="tag">${esc(x)}</span>`).join(" ") || "none"}</div>
    <div class="muted">Undeclared</div><div>${d.undeclared.map((x) => `<span class="tag">${esc(x)}</span>`).join(" ") || "none"}</div>
    <div class="muted">Import cycles</div><div>${d.cycles.map((c) => esc(c.join(" → "))).join("<br>") || "none"}</div></div>
    <h3 style="margin-top:14px">Internal module graph</h3><table><tr><th>Module</th><th>Depends on</th></tr>
    ${Object.entries(d.graph).map(([m, deps]) => `<tr><td><code>${esc(m)}</code></td><td>${deps.map((x) => `<code>${esc(x)}</code>`).join(", ") || '<span class="muted">-</span>'}</td></tr>`).join("")}</table>`;
}

async function tabLearning(p) {
  const s = await api("/api/learning");
  const rows = Object.entries(s.repair_strategies).flatMap(([sig, kinds]) => Object.entries(kinds).map(([k, v]) => ({ sig, k, ...v })))
    .sort((a, b) => (b.rate ?? 0) - (a.rate ?? 0) || b.attempts - a.attempts).slice(0, 40);
  p.innerHTML = `<p class="small muted">The repair search orders candidates by their learned success rate per failure signature, and rule confidence
    is updated from your ✓/✗ feedback (rules that are consistently wrong in your codebase are auto-suppressed). Learned from ${s.runs_learned_from} runs.</p>
    <div class="grid2"><div><h3>Repair strategies</h3><table><tr><th>Failure signature</th><th>Mutation</th><th>Success</th></tr>
    ${rows.map((x) => `<tr><td>${esc(x.sig)}</td><td><code>${esc(x.k)}</code></td><td>${x.success}/${x.attempts}</td></tr>`).join("")}</table></div>
    <div><h3>Rule precision (from feedback)</h3><table><tr><th>Rule</th><th>Precision</th><th>Samples</th><th></th></tr>
    ${Object.entries(s.rule_precision).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v.precision}</td><td>${v.samples}</td><td>${v.suppressed ? "suppressed" : ""}</td></tr>`).join("") || `<tr><td colspan="4" class="muted">No feedback yet</td></tr>`}</table></div></div>`;
}

function tabReport(p) {
  const id = state.analysis.id;
  p.innerHTML = `<p>Final quality report: <a href="#" id="rHtml">open HTML</a> · <a href="#" id="rMd">download Markdown</a> · <a href="#" id="rJson">download JSON</a></p>`;
  const open = async (path, name, type) => {
    const t = await api(path); const blob = new Blob([typeof t === "string" ? t : JSON.stringify(t, null, 2)], { type });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob);
    if (name) a.download = name; else a.target = "_blank"; a.click();
  };
  $("#rHtml").onclick = (e) => { e.preventDefault(); open(`/api/analyses/${id}/report.html`, null, "text/html"); };
  $("#rMd").onclick = (e) => { e.preventDefault(); open(`/api/analyses/${id}/report.md`, "sentinelqa_report.md", "text/markdown"); };
  $("#rJson").onclick = (e) => { e.preventDefault(); open(`/api/analyses/${id}/report`, "sentinelqa_report.json", "application/json"); };
}

boot();
