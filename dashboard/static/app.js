/* Artifact X-5 LAN Dashboard Frontend */

const state = {
  overview: null,
  selectedUploadId: null,
  selectedUploadDetail: null,
  selectedSynthesisId: null,
  pendingFiles: [],
};

function showToast(msg, duration = 3200) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.add("hidden"), duration);
}

function escapeHtml(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderMd(mdText) {
  if (!mdText) return "<p class='muted'>(empty)</p>";
  if (window.marked && typeof window.marked.parse === "function") {
    return window.marked.parse(mdText);
  }
  return `<pre>${escapeHtml(mdText)}</pre>`;
}

if (window.mermaid) {
  window.mermaid.initialize({ startOnLoad: false, theme: "default", securityLevel: "strict", suppressErrors: true });
}

async function renderMermaidIn(containerEl) {
  if (window.renderMathInElement && containerEl) {
    window.renderMathInElement(containerEl, {
      delimiters: [
        { left: "$$", right: "$$", display: true },
        { left: "$", right: "$", display: false },
        { left: "\\(", right: "\\)", display: false },
        { left: "\\[", right: "\\]", display: true },
      ],
      throwOnError: false,
    });
  }
  if (!window.mermaid || !containerEl) return;
  const codeBlocks = containerEl.querySelectorAll("pre > code.language-mermaid");
  for (let i = 0; i < codeBlocks.length; i++) {
    const codeEl = codeBlocks[i];
    const preEl = codeEl.parentElement;
    const graphDef = codeEl.textContent || "";
    const wrapper = document.createElement("div");
    wrapper.className = "mermaid-box";
    wrapper.style.cssText = "background:#fff; border:1px solid #e2e8f0; border-radius:8px; padding:12px; margin:10px 0; overflow-x:auto;";
    const id = `mmd_${Date.now()}_${i}_${Math.floor(Math.random() * 1e6)}`;
    try {
      const { svg } = await window.mermaid.render(id, graphDef);
      wrapper.innerHTML = svg;
      preEl.replaceWith(wrapper);
    } catch {
      document.getElementById("d" + id)?.remove();
      // Leave raw code block if mermaid syntax fails
    }
  }
}

function formatTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

async function apiFetch(url, opts = {}) {
  const res = await fetch(url, opts);
  if (res.status === 401) {
    window.location.href = "/login";
    throw new Error("Unauthorized");
  }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

// ---------- Tabs ----------

function switchTab(tabName) {
  document.querySelectorAll(".nav-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("hidden", p.id !== `tab-${tabName}`);
  });
}

document.querySelectorAll(".nav-tab").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

// ---------- Data Loading ----------

async function loadOverview() {
  state.overview = await apiFetch("/api/overview");
  renderKPIs();
  renderQubits();
  renderMatrix();
  renderOverviewSynthesis();
  renderOverviewActivity();
  renderUploadsList();
  renderFitSources();
  renderSynthesesList();
  renderTrialsTable();
  renderCheckpoints();
  loadPhase1Runs();
}

// ---------- Overview Rendering ----------

function renderKPIs() {
  const k = state.overview.kpis;
  const liveScore = ((350 * k.best_ghz5 + 150 * k.best_w5) * k.efficiency).toFixed(1);
  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">Uploaded Results</div>
      <div class="kpi-value">${k.uploads_count}</div>
      <div class="kpi-sub">Auto-analyzed via Gemini</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Trials / Checkpoints</div>
      <div class="kpi-value">${k.trials_count} / ${k.checkpoints_count}</div>
      <div class="kpi-sub">Logged experiment history</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Tracked Q Cost</div>
      <div class="kpi-value">${k.tracked_q.toFixed(1)}</div>
      <div class="kpi-sub">Efficiency: ${(k.efficiency * 100).toFixed(1)}% (Q0=600)</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Best Scores (F')</div>
      <div class="kpi-value">${k.best_ghz5.toFixed(3)} / ${k.best_w5.toFixed(3)}</div>
      <div class="kpi-sub">GHZ-5 / W-5 · Est. Live: ${liveScore}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Confirmed Pairs</div>
      <div class="kpi-value">${k.confirmed_pairs_count} / 10</div>
      <div class="kpi-sub">AI: ${escapeHtml(k.preferred_model)}</div>
    </div>
  `;
}

function renderQubits() {
  const qubits = state.overview.schematic.qubits;
  document.getElementById("qubitGrid").innerHTML = qubits
    .map(
      (q) => `
      <div class="qubit-card">
        <div class="qubit-card-head">
          <span class="qubit-tag">Q${q.qubit_id}</span>
          <button class="btn btn-sm" onclick="openQubitModal(${q.qubit_id})">Edit</button>
        </div>
        <div class="param-list">
          <div class="param-item"><span>Freq (GHz)</span><strong>${escapeHtml(q.freq_ghz || "—")}</strong></div>
          <div class="param-item"><span>α (MHz)</span><strong>${escapeHtml(q.alpha_mhz || "—")}</strong></div>
          <div class="param-item"><span>T1 (µs)</span><strong>${escapeHtml(q.t1_us || "—")}</strong></div>
          <div class="param-item"><span>T2 (µs)</span><strong>${escapeHtml(q.t2_us || "—")}</strong></div>
          <div class="param-item"><span>Drive K_q</span><strong>${escapeHtml(q.drive_k || "—")}</strong></div>
          <div class="param-item"><span>Flux d_q</span><strong>${escapeHtml(q.flux_d || "—")}</strong></div>
        </div>
        ${q.c0_i != null && q.c0_q != null ? `<div class="small mono" style="margin-top:6px; color:var(--teal);">|0⟩ ref: (${Number(q.c0_i).toFixed(3)}, ${Number(q.c0_q).toFixed(3)})${q.c1_i != null && q.c1_q != null ? ` · |1⟩: (${Number(q.c1_i).toFixed(3)}, ${Number(q.c1_q).toFixed(3)})` : ""}</div>` : ""}
        ${q.best_iq ? `<div class="small mono" style="margin-top:6px; color:var(--teal);"><strong>Best IQ:</strong> ${escapeHtml(q.best_iq)}</div>` : ""}
        ${q.readout_notes ? `<div class="small muted" style="margin-top:6px;">Readout: ${escapeHtml(q.readout_notes)}</div>` : ""}
        ${q.anomalies ? `<div class="qubit-anomaly"><strong>Anomaly:</strong> ${escapeHtml(q.anomalies)}</div>` : ""}
      </div>
    `
    )
    .join("");
}

const PAIR_CYCLE = ["unknown", "suspected", "coupled", "uncoupled"];
const PAIR_LABELS = { unknown: "?", suspected: "~?", coupled: "CZ ✓", uncoupled: "✕" };

function renderMatrix() {
  const pairMap = {};
  for (const p of state.overview.schematic.pairs) {
    pairMap[p.pair_key] = p;
  }

  let html = `<table class="matrix-table"><thead><tr><th></th>`;
  for (let c = 0; c < 5; c++) html += `<th>Q${c}</th>`;
  html += `</tr></thead><tbody>`;

  for (let r = 0; r < 5; r++) {
    html += `<tr><th>Q${r}</th>`;
    for (let c = 0; c < 5; c++) {
      if (r === c) {
        html += `<td class="matrix-cell matrix-diag">—</td>`;
      } else {
        const a = Math.min(r, c);
        const b = Math.max(r, c);
        const p = pairMap[`${a}-${b}`] || { status: "unknown" };
        html += `<td class="matrix-cell pair-${p.status}" onclick="cyclePair(${a},${b},'${p.status}')" title="Q${a}-Q${b}: ${p.status}">${PAIR_LABELS[p.status]}</td>`;
      }
    }
    html += `</tr>`;
  }
  html += `</tbody></table>`;
  document.getElementById("connectivityMatrix").innerHTML = html;
}

window.cyclePair = async function (a, b, currentStatus) {
  const nextStatus = PAIR_CYCLE[(PAIR_CYCLE.indexOf(currentStatus) + 1) % PAIR_CYCLE.length];
  try {
    await apiFetch("/api/schematic/pair", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ q_a: a, q_b: b, status: nextStatus, notes: "" }),
    });
    showToast(`Pair Q${a}–Q${b} marked as ${nextStatus}`);
    await loadOverview();
  } catch (err) {
    showToast("Error: " + err.message);
  }
};

function renderOverviewSynthesis() {
  const synths = state.overview.syntheses;
  const el = document.getElementById("overviewLatestSynthesis");
  if (!synths.length) {
    el.innerHTML = `<p class="muted">No synthesis generated yet. Upload results or log trials, then click <strong>Summarize &amp; Propose Solution</strong>.</p>`;
    return;
  }
  const latest = synths[0];
  el.innerHTML = `
    <div style="display:flex; gap:8px; align-items:center; margin-bottom:10px; flex-wrap:wrap;">
      <span class="badge badge-purple">${escapeHtml(latest.gemini_model || "error")}</span>
      <span class="small muted">${formatTime(latest.created_at)}</span>
      <button class="btn btn-sm" onclick="openSynthesis(${latest.id})">Open Full View →</button>
    </div>
    <div>${renderMd(latest.full_markdown || latest.error_text)}</div>
  `;
  renderMermaidIn(el);
}

function renderOverviewActivity() {
  const items = [];
  for (const u of state.overview.uploads.slice(0, 5)) {
    items.push({
      time: u.uploaded_at,
      badge: `<span class="badge badge-blue">${escapeHtml(u.detected_kind)}</span>`,
      title: u.original_name,
      sub: `Qubits: ${u.qubits.length ? u.qubits.map((q) => "Q" + q).join(", ") : "—"} · AI: ${u.gemini_model || u.gemini_status}`,
      onclick: `switchTab('results'); selectUpload(${u.id});`,
    });
  }
  for (const c of state.overview.checkpoints.slice(0, 4)) {
    items.push({
      time: c.created_at,
      badge: `<span class="badge badge-teal">checkpoint</span>`,
      title: c.title,
      sub: `GHZ5=${c.ghz5_score} · W5=${c.w5_score} · Q=${c.total_q}`,
      onclick: `switchTab('checkpoints');`,
    });
  }
  items.sort((a, b) => (b.time || "").localeCompare(a.time || ""));
  const el = document.getElementById("overviewActivity");
  if (!items.length) {
    el.innerHTML = `<p class="muted small">No uploads or checkpoints yet.</p>`;
    return;
  }
  el.innerHTML = items
    .slice(0, 7)
    .map(
      (it) => `
      <div class="upload-item" style="margin-bottom:8px;" onclick="${it.onclick}">
        <div style="display:flex; justify-content:space-between; gap:8px; align-items:center;">
          ${it.badge}
          <span class="small muted">${formatTime(it.time)}</span>
        </div>
        <div class="upload-item-title" style="margin-top:4px;">${escapeHtml(it.title)}</div>
        <div class="small muted">${escapeHtml(it.sub)}</div>
      </div>
    `
    )
    .join("");
}

// ---------- Qubit Modal ----------

window.openQubitModal = function (qid) {
  const q = state.overview.schematic.qubits.find((x) => x.qubit_id === qid);
  if (!q) return;
  document.getElementById("qubitModalTitle").textContent = `Edit Qubit Q${qid}`;
  document.getElementById("editQubitId").value = qid;
  document.getElementById("eqFreq").value = q.freq_ghz || "";
  document.getElementById("eqAlpha").value = q.alpha_mhz || "";
  document.getElementById("eqT1").value = q.t1_us || "";
  document.getElementById("eqT2").value = q.t2_us || "";
  document.getElementById("eqDrive").value = q.drive_k || "";
  document.getElementById("eqFlux").value = q.flux_d || "";
  document.getElementById("eqC0I").value = q.c0_i ?? "";
  document.getElementById("eqC0Q").value = q.c0_q ?? "";
  document.getElementById("eqC1I").value = q.c1_i ?? "";
  document.getElementById("eqC1Q").value = q.c1_q ?? "";
  document.getElementById("eqReadout").value = q.readout_notes || "";
  document.getElementById("eqAnomalies").value = q.anomalies || "";
  document.getElementById("qubitModal").classList.remove("hidden");
};

function closeQubitModal() {
  document.getElementById("qubitModal").classList.add("hidden");
}
document.getElementById("closeQubitModal").addEventListener("click", closeQubitModal);
document.getElementById("cancelQubitModal").addEventListener("click", closeQubitModal);

document.getElementById("qubitEditForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const qid = document.getElementById("editQubitId").value;
  try {
    await apiFetch(`/api/schematic/qubit/${qid}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        freq_ghz: document.getElementById("eqFreq").value,
        alpha_mhz: document.getElementById("eqAlpha").value,
        t1_us: document.getElementById("eqT1").value,
        t2_us: document.getElementById("eqT2").value,
        drive_k: document.getElementById("eqDrive").value,
        flux_d: document.getElementById("eqFlux").value,
        c0_i: document.getElementById("eqC0I").value,
        c0_q: document.getElementById("eqC0Q").value,
        c1_i: document.getElementById("eqC1I").value,
        c1_q: document.getElementById("eqC1Q").value,
        readout_notes: document.getElementById("eqReadout").value,
        anomalies: document.getElementById("eqAnomalies").value,
      }),
    });
    closeQubitModal();
    showToast(`Saved Q${qid} parameters`);
    await loadOverview();
  } catch (err) {
    showToast("Error: " + err.message);
  }
});

// ---------- Uploads & AI Analysis ----------

const dropZone = document.getElementById("dropZone");
const fileInput = document.getElementById("fileInput");
const selectedFilesLabel = document.getElementById("selectedFilesLabel");

dropZone.addEventListener("click", () => fileInput.click());
dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("dragover");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZone.classList.remove("dragover");
  state.pendingFiles = Array.from(e.dataTransfer.files);
  selectedFilesLabel.textContent = state.pendingFiles.map((f) => f.name).join(", ");
});
fileInput.addEventListener("change", () => {
  state.pendingFiles = Array.from(fileInput.files);
  selectedFilesLabel.textContent = state.pendingFiles.map((f) => f.name).join(", ");
});

document.getElementById("togglePasteBtn").addEventListener("click", () => {
  document.getElementById("fileUploadBox").classList.toggle("hidden");
  document.getElementById("pasteUploadBox").classList.toggle("hidden");
});

document.getElementById("uploadSubmitBtn").addEventListener("click", async () => {
  if (!state.pendingFiles.length) {
    showToast("Select or drop at least one file first.");
    return;
  }
  const btn = document.getElementById("uploadSubmitBtn");
  btn.disabled = true;
  const notes = document.getElementById("uploadNotes").value;
  const author = document.getElementById("uploadAuthor").value || "team";
  let lastUploaded = null;

  try {
    for (let i = 0; i < state.pendingFiles.length; i++) {
      const f = state.pendingFiles[i];
      btn.textContent = `Analyzing ${i + 1}/${state.pendingFiles.length}: ${f.name}...`;
      const fd = new FormData();
      fd.append("file", f);
      fd.append("notes", notes);
      fd.append("uploaded_by", author);
      fd.append("run_ai", "true");
      lastUploaded = await apiFetch("/api/uploads", { method: "POST", body: fd });
    }
    state.pendingFiles = [];
    fileInput.value = "";
    selectedFilesLabel.textContent = "";
    document.getElementById("uploadNotes").value = "";
    showToast("Upload & Gemini analysis complete!");
    await loadOverview();
    if (lastUploaded) {
      await selectUpload(lastUploaded.id);
    }
  } catch (err) {
    showToast("Upload error: " + err.message, 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = "Upload & Analyze with Gemini";
  }
});

document.getElementById("pasteSubmitBtn").addEventListener("click", async () => {
  const content = document.getElementById("pasteContent").value;
  if (!content.trim()) {
    showToast("Paste JSON or text content first.");
    return;
  }
  const btn = document.getElementById("pasteSubmitBtn");
  btn.disabled = true;
  btn.textContent = "Analyzing with Gemini...";
  try {
    const res = await apiFetch("/api/uploads/paste", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: document.getElementById("pasteName").value || "pasted_result.json",
        content,
        notes: document.getElementById("pasteNotes").value,
        uploaded_by: document.getElementById("pasteAuthor").value || "team",
        run_ai: true,
      }),
    });
    document.getElementById("pasteContent").value = "";
    showToast("Saved & analyzed with Gemini!");
    await loadOverview();
    await selectUpload(res.id);
  } catch (err) {
    showToast("Error: " + err.message, 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = "Save & Analyze with Gemini";
  }
});

document.getElementById("uploadSearch").addEventListener("input", renderUploadsList);

function renderUploadsList() {
  const q = (document.getElementById("uploadSearch").value || "").toLowerCase();
  const uploads = state.overview.uploads.filter((u) => {
    const hay = `${u.original_name} ${u.detected_kind} ${u.notes} ${u.qubits.join(" ")}`.toLowerCase();
    return hay.includes(q);
  });
  document.getElementById("uploadsCountBadge").textContent = uploads.length;
  const listEl = document.getElementById("uploadList");
  if (!uploads.length) {
    listEl.innerHTML = `<p class="muted small">No uploaded results match.</p>`;
    return;
  }
  listEl.innerHTML = uploads
    .map(
      (u) => `
      <div class="upload-item ${u.id === state.selectedUploadId ? "active" : ""}" onclick="selectUpload(${u.id})">
        <div style="display:flex; justify-content:space-between; gap:6px; align-items:center;">
          <span class="badge badge-blue">${escapeHtml(u.detected_kind)}</span>
          <span class="small muted">${formatTime(u.uploaded_at)}</span>
        </div>
        <div class="upload-item-title" style="margin-top:4px;">${escapeHtml(u.original_name)}</div>
        <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:6px;">
          ${u.qubits.length ? `<span class="badge badge-gray">Q: ${u.qubits.join(",")}</span>` : ""}
          ${u.cost != null ? `<span class="badge badge-amber">Q=${u.cost}</span>` : ""}
          ${u.gemini_model ? `<span class="badge badge-purple">${escapeHtml(u.gemini_model)}</span>` : `<span class="badge badge-red">${escapeHtml(u.gemini_status)}</span>`}
        </div>
      </div>
    `
    )
    .join("");
}

window.selectUpload = async function (id) {
  state.selectedUploadId = id;
  renderUploadsList();
  const detail = await apiFetch(`/api/uploads/${id}`);
  state.selectedUploadDetail = detail;
  renderUploadDetail(detail);
};

function getSweepPreviewWarnings(u) {
  const s = u.summary || {};
  if (s.kind !== "sweep" || !Array.isArray(s.sweep_points) || !s.sweep_points.length) {
    return [];
  }
  const warnings = [];
  const fname = (u.original_name || "").toLowerCase();
  const xlabel = (s.x_label || "").toLowerCase();
  const xs = s.sweep_points
    .map((p) => Number(p.x))
    .filter((v) => Number.isFinite(v))
    .sort((a, b) => a - b);

  let dxRatio = 1;
  if (xs.length >= 3) {
    const diffs = [];
    for (let i = 1; i < xs.length; i++) {
      const d = xs[i] - xs[i - 1];
      if (d > 1e-12) diffs.push(d);
    }
    if (diffs.length >= 2) {
      dxRatio = Math.max(...diffs) / Math.min(...diffs);
    }
  }

  const isRefinedRabiGrid =
    xs.length === 5 &&
    [0.92, 1.0, 1.08, 3.0, 5.0].every((target, idx) => Math.abs(xs[idx] - target) <= 0.05);

  if (fname.includes("rabi_refined") || isRefinedRabiGrid) {
    warnings.push(
      "Step 5 Refined Rabi file: this preview plots raw unclassified Mean I/Q vs effective π-multiples (0.92π, 1π, 1.08π, 3π, 5π), all near |1⟩ — not a full 0→2π Rabi sinusoid. Use the Phase 1 tab (fit_refined_rabi) for calibrated pi_amp."
    );
  }
  if (fname.includes("ramsey") || (xlabel === "durations_ns" && dxRatio > 4)) {
    warnings.push(
      `Sparse / non-uniform single-quadrature Ramsey sweep (max Δx / min Δx = ${dxRatio.toFixed(1)}×): raw Mean I/Q and generic 1D Rabi/Ramsey curve fits will severely alias fast detunings. Use the Phase 1 tab (fit_quadrature_ramsey on X+Y) for calibrated Δf and T2*.`
    );
  }
  return warnings;
}

function renderWarningBannerHtml(warnings, title = "Data & Fit Warning") {
  if (!warnings || !warnings.length) return "";
  return `
    <div class="warning-banner">
      <div class="warning-banner-head">
        <strong>⚠️ ${escapeHtml(title)}</strong>
        <button class="btn btn-sm" onclick="switchTab('phase1')">Open Phase 1 Analysis →</button>
      </div>
      <ul>
        ${warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}
      </ul>
    </div>`;
}

function renderUploadDetail(u) {
  const card = document.getElementById("uploadDetailCard");
  const s = u.summary || {};
  const hasIqPlot = s.kind === "experiment" && s.per_qubit && Object.keys(s.per_qubit).length > 0;
  const hasSweepPlot = s.kind === "sweep" && Array.isArray(s.sweep_points) && s.sweep_points.length > 0;
  const sweepWarnings = hasSweepPlot ? getSweepPreviewWarnings(u) : [];

  let statsHtml = "";
  if (hasIqPlot) {
    statsHtml = `
      <table class="data-table" style="margin-bottom:14px;">
        <thead><tr><th>Qubit</th><th>Shots</th><th>Mean I</th><th>Mean Q</th><th>Std I / Q</th><th>Elongation</th><th>Calibrate</th></tr></thead>
        <tbody>
          ${Object.entries(s.per_qubit)
            .map(
              ([q, st]) => `
            <tr>
              <td class="mono"><strong>Q${escapeHtml(q)}</strong></td>
              <td class="mono">${st.shots}</td>
              <td class="mono">${st.mean_i}</td>
              <td class="mono">${st.mean_q}</td>
              <td class="mono">${st.std_i} / ${st.std_q}</td>
              <td class="mono">${st.elongation_ratio}</td>
              <td><button class="btn btn-sm" onclick="saveIqCenters(${Number(q)}, ${st.mean_i}, ${st.mean_q}, null, null)">Set |0⟩ Ref</button></td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`;
  } else if (s.kind === "calibration" && s.report) {
    statsHtml = `
      <div class="kpi-card" style="margin-bottom:14px;">
        <div class="kpi-label">Calibration Report</div>
        <div class="kpi-value">${escapeHtml(s.report.parameter)} = ${s.report.value} ± ${s.report.uncertainty}</div>
      </div>`;
  }

  card.innerHTML = `
    <div class="card-header">
      <div>
        <h2 class="card-title">${escapeHtml(u.original_name)}</h2>
        <div class="small muted">Uploaded ${formatTime(u.uploaded_at)} by ${escapeHtml(u.uploaded_by || "team")} · ${u.raw_size_bytes} bytes</div>
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        ${hasIqPlot || hasSweepPlot ? `<button class="btn btn-sm btn-primary" onclick="openInFittingWorkbench(${u.id}, '${s.kind}')">📈 Fit / Analyze Data</button>` : ""}
        <button class="btn btn-sm" id="reanalyzeBtn" onclick="reanalyzeUpload(${u.id})">↻ Re-analyze AI</button>
        <button class="btn btn-sm btn-danger" onclick="deleteUpload(${u.id})">Delete</button>
      </div>
    </div>

    <div style="display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px;">
      <span class="badge badge-blue">${escapeHtml(u.detected_kind)}</span>
      ${u.qubits.length ? `<span class="badge badge-teal">Qubits: ${u.qubits.map((q) => "Q" + q).join(", ")}</span>` : ""}
      ${u.query_numbers.length ? `<span class="badge badge-gray">Query #${u.query_numbers.join(", #")}</span>` : ""}
      ${u.shots ? `<span class="badge badge-gray">${u.shots} shots</span>` : ""}
      ${u.cost != null ? `<span class="badge badge-amber">Cost: ${u.cost} Q</span>` : ""}
      ${u.gemini_model ? `<span class="badge badge-purple">Gemini: ${escapeHtml(u.gemini_model)}</span>` : ""}
    </div>

    ${u.notes ? `<p class="small" style="background:var(--surface-alt); padding:8px 10px; border-radius:8px; border:1px solid var(--border);"><strong>Notes:</strong> ${escapeHtml(u.notes)}</p>` : ""}

    ${renderWarningBannerHtml(sweepWarnings, "Preview Plot Warning (Raw Mean I/Q)")}
    ${hasIqPlot || hasSweepPlot ? `<div id="resultPlot" class="plot-box"></div>` : ""}
    ${statsHtml}

    ${
      u.extracted_findings && (u.extracted_findings.qubits || u.extracted_findings.pairs)
        ? `<div style="background:var(--teal-soft); border:1px solid #99f6e4; border-radius:8px; padding:10px 12px; margin-bottom:12px; display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
            <div class="small"><strong>AI Extracted Schematic Updates:</strong> Gemini found structured qubit parameters / coupling evidence in this result.</div>
            <button class="btn btn-sm btn-primary" onclick="applyAiSchematic(${u.id})">✓ Apply to Schematic</button>
          </div>`
        : ""
    }

    <div style="border-top:1px solid var(--border); padding-top:14px; margin-top:10px;">
      <h3 style="margin:0 0 8px; font-size:0.98rem;">Gemini AI Analysis</h3>
      ${
        u.gemini_status === "error"
          ? `<div class="form-error">Gemini error: ${escapeHtml(u.gemini_error)}</div>`
          : `<div class="markdown-body" id="uploadMdBody">${renderMd(u.gemini_analysis)}</div>`
      }
    </div>
  `;

  renderMermaidIn(document.getElementById("uploadMdBody"));

  if (hasIqPlot && window.Plotly) {
    const traces = Object.entries(s.per_qubit).map(([q, st]) => ({
      x: st.scatter_i || [],
      y: st.scatter_q || [],
      mode: "markers",
      type: "scatter",
      name: `Q${q}`,
      marker: { size: 5, opacity: 0.65 },
    }));
    Plotly.newPlot(
      "resultPlot",
      traces,
      {
        title: "Raw IQ Clouds (per shot)",
        xaxis: { title: "I", zeroline: true },
        yaxis: { title: "Q", scaleanchor: "x", scaleratio: 1 },
        margin: { t: 40, r: 20, b: 45, l: 50 },
        paper_bgcolor: "#ffffff",
        plot_bgcolor: "#ffffff",
      },
      { responsive: true }
    );
  } else if (hasSweepPlot && window.Plotly) {
    const xs = s.sweep_points.map((p) => p.x);
    const traces = [];
    for (const q of s.qubits || []) {
      traces.push({
        x: xs,
        y: s.sweep_points.map((p) => p.means?.[String(q)]?.mean_i ?? null),
        mode: "lines+markers",
        name: `Q${q} mean I`,
      });
      traces.push({
        x: xs,
        y: s.sweep_points.map((p) => p.means?.[String(q)]?.mean_q ?? null),
        mode: "lines+markers",
        line: { dash: "dot" },
        name: `Q${q} mean Q`,
      });
    }
    Plotly.newPlot(
      "resultPlot",
      traces,
      {
        title: `Sweep Mean I/Q vs ${s.x_label || "point"}`,
        xaxis: { title: s.x_label || "point" },
        yaxis: { title: "Mean IQ" },
        margin: { t: 40, r: 20, b: 45, l: 55 },
        paper_bgcolor: "#ffffff",
        plot_bgcolor: "#ffffff",
      },
      { responsive: true }
    );
  }
}

window.reanalyzeUpload = async function (id) {
  const btn = document.getElementById("reanalyzeBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Analyzing...";
  }
  try {
    const updated = await apiFetch(`/api/uploads/${id}/analyze`, { method: "POST" });
    showToast(`Re-analyzed with ${updated.gemini_model || "Gemini"}`);
    await loadOverview();
    renderUploadDetail(updated);
  } catch (err) {
    showToast("Error: " + err.message, 4500);
  }
};

window.deleteUpload = async function (id) {
  if (!confirm("Delete this uploaded result?")) return;
  try {
    await apiFetch(`/api/uploads/${id}`, { method: "DELETE" });
    state.selectedUploadId = null;
    document.getElementById("uploadDetailCard").innerHTML = `<div class="muted" style="padding:36px; text-align:center;">Deleted. Select another upload.</div>`;
    showToast("Upload deleted");
    await loadOverview();
  } catch (err) {
    showToast("Error: " + err.message);
  }
};

// ---------- Synthesize & Propose New Solution ----------

async function triggerSynthesis(focusPrompt = "") {
  switchTab("proposals");
  const btns = [
    document.getElementById("headerSynthesizeBtn"),
    document.getElementById("overviewSynthesizeBtn"),
    document.getElementById("runSynthesizeBtn"),
  ];
  btns.forEach((b) => {
    if (b) b.disabled = true;
  });
  const detailCard = document.getElementById("synthesisDetailCard");
  detailCard.innerHTML = `<div style="padding:36px; text-align:center;"><strong>Synthesizing all discoveries with Gemini (trying gemini-4-hydrogen first)...</strong><p class="small muted">This may take 5–25 seconds.</p></div>`;

  try {
    const res = await apiFetch("/api/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ focus_prompt: focusPrompt }),
    });
    showToast(res.status === "ok" ? `Proposal generated with ${res.gemini_model}` : "Synthesis returned an error");
    await loadOverview();
    openSynthesis(res.id);
  } catch (err) {
    detailCard.innerHTML = `<div class="form-error">${escapeHtml(err.message)}</div>`;
    showToast("Synthesis error: " + err.message, 5000);
  } finally {
    btns.forEach((b) => {
      if (b) b.disabled = false;
    });
  }
}

document.getElementById("headerSynthesizeBtn").addEventListener("click", () => {
  triggerSynthesis(document.getElementById("synthFocusInput").value || "");
});
document.getElementById("overviewSynthesizeBtn").addEventListener("click", () => {
  triggerSynthesis("");
});
document.getElementById("runSynthesizeBtn").addEventListener("click", () => {
  triggerSynthesis(document.getElementById("synthFocusInput").value || "");
});

function renderSynthesesList() {
  const synths = state.overview.syntheses;
  const el = document.getElementById("synthesisList");
  if (!synths.length) {
    el.innerHTML = `<p class="muted small">No proposals generated yet.</p>`;
    return;
  }
  el.innerHTML = synths
    .map(
      (s) => `
      <div class="upload-item ${s.id === state.selectedSynthesisId ? "active" : ""}" onclick="openSynthesis(${s.id})">
        <div style="display:flex; justify-content:space-between; gap:6px; align-items:center;">
          <span class="badge ${s.status === "ok" ? "badge-purple" : "badge-red"}">${escapeHtml(s.gemini_model || "error")}</span>
          <span class="small muted">${formatTime(s.created_at)}</span>
        </div>
        <div class="upload-item-title" style="margin-top:4px;">${escapeHtml(s.focus_prompt || "Full Progress Synthesis & Proposal")}</div>
        <div class="small muted">Inputs: ${s.input_stats?.uploads ?? 0} uploads · ${s.input_stats?.trials ?? 0} trials · ${s.input_stats?.checkpoints ?? 0} checkpoints</div>
      </div>
    `
    )
    .join("");
}

window.openSynthesis = function (id) {
  switchTab("proposals");
  state.selectedSynthesisId = id;
  renderSynthesesList();
  const s = state.overview.syntheses.find((x) => x.id === id);
  if (!s) return;
  const detailCard = document.getElementById("synthesisDetailCard");
  detailCard.innerHTML = `
    <div class="card-header">
      <div>
        <h2 class="card-title">${escapeHtml(s.focus_prompt || "Full Progress Synthesis & Proposed Solution")}</h2>
        <div class="small muted">${formatTime(s.created_at)} · Model: <span class="mono">${escapeHtml(s.gemini_model || "error")}</span></div>
      </div>
      <div style="display:flex; gap:8px; flex-wrap:wrap;">
        ${s.status === "ok" ? `<button class="btn btn-sm btn-primary" id="loadSynthSchematicBtn" onclick="applySynthesisToSchematic(${s.id})">⬇ Load to Schematic</button>` : ""}
        <button class="btn btn-sm btn-danger" onclick="deleteSynthesis(${s.id})">Delete Report</button>
      </div>
    </div>
    ${
      s.status === "error"
        ? `<div class="form-error">${escapeHtml(s.error_text)}</div>`
        : `<div class="markdown-body">${renderMd(s.full_markdown)}</div>`
    }
  `;
  renderMermaidIn(detailCard);
};

window.applySynthesisToSchematic = async function (id) {
  const btn = document.getElementById("loadSynthSchematicBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Extracting via Gemini...";
  }
  try {
    const res = await apiFetch(`/api/syntheses/${id}/apply-schematic`, { method: "POST" });
    const qCount = Object.keys(res.extracted?.qubits || {}).length;
    const pCount = (res.extracted?.pairs || []).length;
    showToast(`Loaded into Schematic (${qCount} qubit(s), ${pCount} pair(s) via ${res.model})!`, 4500);
    await loadOverview();
  } catch (err) {
    showToast("Extract error: " + err.message, 5000);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "⬇ Load to Schematic";
    }
  }
};

window.deleteSynthesis = async function (id) {
  if (!confirm("Delete this AI report?")) return;
  try {
    await apiFetch(`/api/syntheses/${id}`, { method: "DELETE" });
    state.selectedSynthesisId = null;
    document.getElementById("synthesisDetailCard").innerHTML = `<div class="muted" style="padding:36px; text-align:center;">Report deleted. Select another report or generate a new one.</div>`;
    showToast("Report deleted");
    await loadOverview();
  } catch (err) {
    showToast("Delete error: " + err.message, 4500);
  }
};

// ---------- Apply AI Schematic Updates ----------

window.applyAiSchematic = async function (uploadId) {
  const detail = state.selectedUploadDetail && state.selectedUploadDetail.id === uploadId
    ? state.selectedUploadDetail
    : await apiFetch(`/api/uploads/${uploadId}`);
  const payload = detail.extracted_findings || {};
  try {
    const res = await apiFetch("/api/schematic/apply-ai", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    showToast(`Applied AI updates: ${res.applied_qubits} qubit(s), ${res.applied_pairs} pair(s)`);
    await loadOverview();
  } catch (err) {
    showToast("Error applying schematic: " + err.message, 4500);
  }
};

// ---------- Physics Curve Fitting & IQ Analysis Workbench ----------

function renderFitSources() {
  const sel = document.getElementById("fitSourceSelect");
  if (!sel || !state.overview) return;
  const prev = sel.value;
  const fittable = state.overview.uploads.filter(
    (u) => u.detected_kind === "sweep" || u.detected_kind === "experiment"
  );
  sel.innerHTML =
    `<option value="custom">Custom X / Y Data (paste below)</option>` +
    fittable
      .map(
        (u) =>
          `<option value="${u.id}">[#${u.id}] ${escapeHtml(u.original_name)} (${u.detected_kind}, Q:${u.qubits.join(",")})</option>`
      )
      .join("");
  if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
    sel.value = prev;
  }
  toggleFitSourceFields();
}

function toggleFitSourceFields() {
  const isCustom = document.getElementById("fitSourceSelect").value === "custom";
  document.getElementById("customFitInputs").classList.toggle("hidden", !isCustom);
}

document.getElementById("fitSourceSelect").addEventListener("change", toggleFitSourceFields);

window.openInFittingWorkbench = function (uploadId, kind) {
  switchTab("fitting");
  renderFitSources();
  document.getElementById("fitSourceSelect").value = String(uploadId);
  toggleFitSourceFields();
  const u = state.overview.uploads.find((x) => x.id === uploadId);
  if (kind === "experiment") {
    document.getElementById("fitModelSelect").value = "iq_gmm";
  } else if (u && (u.original_name || "").toLowerCase().includes("ramsey")) {
    document.getElementById("fitModelSelect").value = "ramsey";
  } else {
    document.getElementById("fitModelSelect").value = "rabi";
  }
  if (u && u.qubits && u.qubits.length) {
    document.getElementById("fitQubitSelect").value = String(u.qubits[0]);
  }
  document.getElementById("runWorkbenchFitBtn").click();
};

document.getElementById("loadSampleRabiBtn").addEventListener("click", () => {
  document.getElementById("fitSourceSelect").value = "custom";
  toggleFitSourceFields();
  document.getElementById("fitModelSelect").value = "rabi";
  const xs = [];
  const ys = [];
  for (let i = 0; i <= 20; i++) {
    const a = +(i * 0.05).toFixed(3);
    const y = +(0.9 * Math.cos(2 * Math.PI * 1.2 * a) * Math.exp(-a / 2.5) + 0.05 + 0.03 * Math.sin(i * 3.7)).toFixed(4);
    xs.push(a);
    ys.push(y);
  }
  document.getElementById("customFitX").value = xs.join(", ");
  document.getElementById("customFitY").value = ys.join(", ");
  showToast("Loaded sample Rabi sweep — click Run Physics Fit");
});

function parseNumberList(str) {
  return str
    .split(/[\s,;]+/)
    .map((s) => s.trim())
    .filter(Boolean)
    .map(Number)
    .filter((n) => Number.isFinite(n));
}

document.getElementById("runWorkbenchFitBtn").addEventListener("click", async () => {
  const errBox = document.getElementById("fitErrorBox");
  errBox.classList.add("hidden");
  const source = document.getElementById("fitSourceSelect").value;
  const model = document.getElementById("fitModelSelect").value;
  const qubit = Number(document.getElementById("fitQubitSelect").value);
  const signal = document.getElementById("fitSignalSelect").value;

  const btn = document.getElementById("runWorkbenchFitBtn");
  btn.disabled = true;
  btn.textContent = "Fitting...";

  try {
    let res;
    if (source === "custom") {
      if (model === "iq_gmm") {
        throw new Error("IQ GMM clustering requires selecting an uploaded single-experiment IQ file.");
      }
      const x = parseNumberList(document.getElementById("customFitX").value);
      const y = parseNumberList(document.getElementById("customFitY").value);
      if (x.length < 4 || x.length !== y.length) {
        throw new Error(`Need >= 4 matching X and Y values (got ${x.length} X and ${y.length} Y).`);
      }
      res = await apiFetch("/api/fit/custom", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model, x, y, x_label: "x", y_label: "y" }),
      });
    } else {
      res = await apiFetch(`/api/uploads/${source}/fit`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model, qubit, signal, n_clusters: 2 }),
      });
    }
    renderFitOutput(res, source !== "custom" ? Number(source) : null, qubit);
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Run Physics Fit";
  }
});

window.saveIqCenters = async function (qid, c0i, c0q, c1i, c1q) {
  const payload = { c0_i: c0i, c0_q: c0q };
  if (c1i != null && c1q != null) {
    payload.c1_i = c1i;
    payload.c1_q = c1q;
  }
  try {
    await apiFetch(`/api/schematic/qubit/${qid}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    showToast(
      c1i != null
        ? `Saved Q${qid} |0⟩ & |1⟩ IQ reference centers!`
        : `Saved Q${qid} |0⟩ IQ reference center!`
    );
    await loadOverview();
  } catch (err) {
    showToast("Error saving IQ centers: " + err.message, 4500);
  }
};

async function renderFitOutput(res, uploadId, qubit) {
  const eqEl = document.getElementById("fitEquationBox");
  const r2El = document.getElementById("fitR2Badge");
  const tblEl = document.getElementById("fitParamsTable");
  const warnEl = document.getElementById("fitWarningBox");
  if (warnEl) {
    if (Array.isArray(res.warnings) && res.warnings.length) {
      warnEl.innerHTML = `
        <div class="warning-banner-head">
          <strong>⚠️ Fit Reliability Warning</strong>
          <button class="btn btn-sm" onclick="switchTab('phase1')">Open Phase 1 Analysis →</button>
        </div>
        <ul>${res.warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul>`;
      warnEl.classList.remove("hidden");
    } else {
      warnEl.innerHTML = "";
      warnEl.classList.add("hidden");
    }
  }

  if (res.model === "iq_gmm") {
    const calTag = res.labeled_with_ref
      ? `<span class="badge badge-green">Calibrated via Q${qubit} |0⟩ ref</span>`
      : `<span class="badge badge-amber">Uncalibrated (save |0⟩ ref to label |0⟩/|1⟩)</span>`;
    eqEl.innerHTML = `2D Isotropic Gaussian Mixture (${res.n_clusters} clusters, ${res.n_shots} shots) ${calTag}`;
    r2El.textContent = `SNR = ${res.snr_d_over_sigma} · Fid ≈ ${(res.est_readout_fidelity * 100).toFixed(1)}%`;
    r2El.className = "badge badge-teal";
    const c0 = res.clusters[0];
    const c1 = res.clusters[1];
    tblEl.innerHTML = `
      <table class="data-table">
        <thead><tr><th>State</th><th>Center I</th><th>Center Q</th><th>σ</th><th>Population</th></tr></thead>
        <tbody>
          ${res.clusters
            .map(
              (c) => `
            <tr>
              <td class="mono"><strong>${escapeHtml(c.label || ("Cluster " + c.cluster))}</strong></td>
              <td class="mono">${c.center_i}</td>
              <td class="mono">${c.center_q}</td>
              <td class="mono">${c.sigma}</td>
              <td class="mono">${(c.population * 100).toFixed(1)}%</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
      <div class="small muted" style="margin-top:8px;">Separation distance: <span class="mono">${res.separation_distance}</span> · PCA axis: <span class="mono">[${res.pca_axis.join(", ")}]</span></div>
      ${
        c0 && c1
          ? `<div style="display:flex; gap:8px; flex-wrap:wrap; margin-top:10px;">
              <button class="btn btn-sm btn-primary" onclick="saveIqCenters(${qubit}, ${c0.center_i}, ${c0.center_q}, ${c1.center_i}, ${c1.center_q})">Save Top as |0⟩, 2nd as |1⟩</button>
              <button class="btn btn-sm" onclick="saveIqCenters(${qubit}, ${c1.center_i}, ${c1.center_q}, ${c0.center_i}, ${c0.center_q})">Swap &amp; Save (2nd=|0⟩, Top=|1⟩)</button>
            </div>`
          : ""
      }
    `;

    // Plot IQ scatter + GMM cluster centers
    if (window.Plotly && uploadId) {
      const detail = await apiFetch(`/api/uploads/${uploadId}`);
      const st = detail.summary?.per_qubit?.[String(qubit)];
      const traces = [];
      if (st) {
        traces.push({
          x: st.scatter_i || [],
          y: st.scatter_q || [],
          mode: "markers",
          name: `Q${qubit} shots`,
          marker: { size: 5, opacity: 0.45, color: "#2563eb" },
        });
      }
      traces.push({
        x: res.clusters.map((c) => c.center_i),
        y: res.clusters.map((c) => c.center_q),
        mode: "markers+text",
        text: res.clusters.map((c) => `${c.label || ("Cluster " + c.cluster)} (${(c.population * 100).toFixed(0)}%)`),
        textposition: "top center",
        name: "GMM Centers",
        marker: { size: 14, symbol: "x", color: "#dc2626", line: { width: 2 } },
      });
      Plotly.newPlot(
        "workbenchFitPlot",
        traces,
        {
          title: `IQ Readout Clustering (Q${qubit}) — SNR=${res.snr_d_over_sigma}`,
          xaxis: { title: "I", zeroline: true },
          yaxis: { title: "Q", scaleanchor: "x", scaleratio: 1 },
          margin: { t: 40, r: 20, b: 45, l: 50 },
        },
        { responsive: true }
      );
    }
    return;
  }

  // 1D Curve Fit Output
  eqEl.textContent = res.equation || res.model;
  r2El.textContent = `R² = ${res.r2}`;
  r2El.className = res.r2 >= 0.9 ? "badge badge-green" : res.r2 >= 0.7 ? "badge badge-amber" : "badge badge-red";

  tblEl.innerHTML = `
    <table class="data-table">
      <thead><tr><th>Parameter</th><th>Value</th><th>± Uncertainty</th><th>Unit</th></tr></thead>
      <tbody>
        ${res.params
          .map(
            (p) => `
          <tr>
            <td><strong>${escapeHtml(p.name)}</strong></td>
            <td class="mono">${p.value}</td>
            <td class="mono">${p.uncertainty != null ? "± " + p.uncertainty : "—"}</td>
            <td class="small muted">${escapeHtml(p.unit || "")}</td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>
  `;

  if (window.Plotly) {
    Plotly.newPlot(
      "workbenchFitPlot",
      [
        {
          x: res.data_x,
          y: res.data_y,
          mode: "markers",
          name: "Measured Data",
          marker: { size: 7, color: "#0f172a" },
        },
        {
          x: res.fit_x,
          y: res.fit_y,
          mode: "lines",
          name: `Fit (${res.model}, R²=${res.r2})`,
          line: { width: 2.5, color: "#2563eb" },
        },
      ],
      {
        title: `${res.model.toUpperCase()} Fit — R² = ${res.r2}`,
        xaxis: { title: res.x_label || "x" },
        yaxis: { title: res.y_label || "y" },
        margin: { t: 40, r: 20, b: 45, l: 55 },
      },
      { responsive: true }
    );
  }
}

// ---------- Trials Log ----------

document.getElementById("trialForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const qubits = document
    .getElementById("trialQubits")
    .value.split(",")
    .map((x) => x.trim())
    .filter((x) => x !== "" && !Number.isNaN(Number(x)))
    .map(Number);

  try {
    await apiFetch("/api/trials", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: document.getElementById("trialTitle").value,
        category: document.getElementById("trialCategory").value,
        qubits,
        status: document.getElementById("trialStatus").value,
        query_numbers: document.getElementById("trialQueries").value,
        cost_q: Number(document.getElementById("trialCost").value || 0),
        author: document.getElementById("trialAuthor").value,
        parameters_text: document.getElementById("trialParams").value,
        outcome_notes: document.getElementById("trialOutcome").value,
      }),
    });
    e.target.reset();
    showToast("Trial logged!");
    await loadOverview();
  } catch (err) {
    showToast("Error: " + err.message);
  }
});

document.getElementById("trialFilterStatus").addEventListener("change", renderTrialsTable);

const STATUS_BADGE = {
  planned: "badge-gray",
  running: "badge-blue",
  completed: "badge-green",
  failed: "badge-red",
};
const STATUS_CYCLE = ["planned", "running", "completed", "failed"];

function renderTrialsTable() {
  const filter = document.getElementById("trialFilterStatus").value;
  const rows = state.overview.trials.filter((t) => !filter || t.status === filter);
  const tbody = document.getElementById("trialsTableBody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">No trials logged yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows
    .map(
      (t) => `
      <tr>
        <td>
          <strong>${escapeHtml(t.title)}</strong>
          <div class="small muted">${escapeHtml(t.category)} · ${escapeHtml(t.author || "team")} · ${formatTime(t.created_at)}</div>
        </td>
        <td class="mono">${t.qubits.length ? t.qubits.map((q) => "Q" + q).join(", ") : "—"}</td>
        <td>
          <button class="badge ${STATUS_BADGE[t.status] || "badge-gray"}" style="border:none; cursor:pointer;" onclick="cycleTrialStatus(${t.id}, '${t.status}')" title="Click to change status">
            ${escapeHtml(t.status)}
          </button>
        </td>
        <td class="mono small">
          ${t.query_numbers ? `#${escapeHtml(t.query_numbers)}` : "—"}<br/>
          Q = ${Number(t.cost_q || 0).toFixed(2)}
        </td>
        <td class="small">
          ${t.parameters_text ? `<div><strong>Params:</strong> ${escapeHtml(t.parameters_text)}</div>` : ""}
          ${t.outcome_notes ? `<div><strong>Outcome:</strong> ${escapeHtml(t.outcome_notes)}</div>` : ""}
        </td>
        <td>
          <button class="btn btn-sm btn-danger" onclick="deleteTrial(${t.id})">Delete</button>
        </td>
      </tr>
    `
    )
    .join("");
}

window.cycleTrialStatus = async function (id, current) {
  const next = STATUS_CYCLE[(STATUS_CYCLE.indexOf(current) + 1) % STATUS_CYCLE.length];
  await apiFetch(`/api/trials/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: next }),
  });
  showToast(`Trial #${id} → ${next}`);
  await loadOverview();
};

window.deleteTrial = async function (id) {
  if (!confirm("Delete this trial entry?")) return;
  await apiFetch(`/api/trials/${id}`, { method: "DELETE" });
  showToast("Trial deleted");
  await loadOverview();
};

// ---------- Checkpoints ----------

document.getElementById("checkpointForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pairs = document
    .getElementById("cpPairs")
    .value.split(",")
    .map((s) => s.trim())
    .filter(Boolean);

  try {
    await apiFetch("/api/checkpoints", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: document.getElementById("cpTitle").value,
        ghz5_score: Number(document.getElementById("cpGhz5").value || 0),
        w5_score: Number(document.getElementById("cpW5").value || 0),
        total_q: Number(document.getElementById("cpQ").value || 0),
        discovered_pairs: pairs,
        author: document.getElementById("cpAuthor").value,
        summary: document.getElementById("cpSummary").value,
        key_findings_text: document.getElementById("cpFindings").value,
      }),
    });
    e.target.reset();
    showToast("Checkpoint saved!");
    await loadOverview();
  } catch (err) {
    showToast("Error: " + err.message);
  }
});

function renderCheckpoints() {
  const cps = state.overview.checkpoints;
  const el = document.getElementById("checkpointsTimeline");
  if (!cps.length) {
    el.innerHTML = `<p class="muted small">No checkpoints recorded yet.</p>`;
    return;
  }
  el.innerHTML = cps
    .map((c) => {
      const eff = 1 / (1 + Number(c.total_q || 0) / 600);
      const live = ((350 * c.ghz5_score + 150 * c.w5_score) * eff).toFixed(1);
      return `
      <div class="cp-card">
        <div style="display:flex; justify-content:space-between; gap:10px; align-items:flex-start; flex-wrap:wrap;">
          <div>
            <strong style="font-size:1rem;">${escapeHtml(c.title)}</strong>
            <div class="small muted">${formatTime(c.created_at)} · by ${escapeHtml(c.author || "team")}</div>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
            <span class="badge badge-blue">GHZ-5: ${Number(c.ghz5_score).toFixed(3)}</span>
            <span class="badge badge-teal">W-5: ${Number(c.w5_score).toFixed(3)}</span>
            <span class="badge badge-amber">Q: ${Number(c.total_q).toFixed(1)} (eff ${(eff * 100).toFixed(1)}%)</span>
            <span class="badge badge-purple">Live: ${live}</span>
            <button class="btn btn-sm btn-danger" onclick="deleteCheckpoint(${c.id})">Delete</button>
          </div>
        </div>
        ${c.discovered_pairs.length ? `<div class="small" style="margin-top:8px;"><strong>Pairs:</strong> <span class="mono">${escapeHtml(c.discovered_pairs.join(", "))}</span></div>` : ""}
        ${c.summary ? `<p class="small" style="margin:8px 0 4px;">${escapeHtml(c.summary)}</p>` : ""}
        ${c.key_findings_text ? `<div class="small" style="background:var(--surface-alt); padding:8px 10px; border-radius:6px; margin-top:6px;"><strong>Key Discoveries:</strong> ${escapeHtml(c.key_findings_text)}</div>` : ""}
      </div>`;
    })
    .join("");
}

window.deleteCheckpoint = async function (id) {
  if (!confirm("Delete this checkpoint?")) return;
  await apiFetch(`/api/checkpoints/${id}`, { method: "DELETE" });
  showToast("Checkpoint deleted");
  await loadOverview();
};

// ---------- Phase 1 Per-Step Analysis ----------

async function loadPhase1Runs() {
  const select = document.getElementById("phase1RunSelect");
  const container = document.getElementById("phase1StepsContainer");
  if (!select || !container) return;
  try {
    const runs = await apiFetch("/api/phase1/runs");
    if (!runs.length) {
      select.innerHTML = `<option value="">No runs in results/phase1/</option>`;
      container.innerHTML = `<div class="card muted">No Phase 1 runs found in <span class="mono">results/phase1/</span>.</div>`;
      return;
    }
    const prev = select.value;
    select.innerHTML = runs
      .map((r) => `<option value="${escapeHtml(r.name)}">${escapeHtml(r.name)} (${r.steps.length} steps)</option>`)
      .join("");
    if (prev && runs.some((r) => r.name === prev)) {
      select.value = prev;
    }
    await loadPhase1RunDetail(select.value);
  } catch (err) {
    container.innerHTML = `<div class="card form-error">Failed to load Phase 1 runs: ${escapeHtml(err.message)}</div>`;
  }
}

async function loadPhase1RunDetail(runName) {
  const container = document.getElementById("phase1StepsContainer");
  if (!runName) return;
  try {
    const data = await apiFetch(`/api/phase1/run/${encodeURIComponent(runName)}`);
    if (!data.steps || !data.steps.length) {
      container.innerHTML = `<div class="card muted">No step data found for <span class="mono">${escapeHtml(runName)}</span>.</div>`;
      return;
    }
    container.innerHTML = data.steps
      .map((st) => {
        let bodyHtml = "";
        if (st.step === "step1_3_iq_classifier" && st.data && Object.keys(st.data).length) {
          bodyHtml = `
            <div style="overflow-x:auto;">
              <table class="data-table">
                <thead>
                  <tr><th>Qubit</th><th>|0⟩ Center</th><th>|1⟩ Center</th><th>SNR</th><th>Sigma</th><th>Elongation (0 / 1)</th><th>Anomalies</th></tr>
                </thead>
                <tbody>
                  ${Object.entries(st.data)
                    .map(([q, v]) => {
                      if (v.error) {
                        return `<tr><td class="mono"><strong>${escapeHtml(q)}</strong></td><td colspan="6" class="form-error">${escapeHtml(v.error)}</td></tr>`;
                      }
                      const anom = (v.anomalies || []).length
                        ? v.anomalies.map((a) => `<span class="badge badge-amber">${escapeHtml(a)}</span>`).join(" ")
                        : `<span class="badge badge-green">clean</span>`;
                      return `
                        <tr>
                          <td class="mono"><strong>${escapeHtml(q)}</strong></td>
                          <td class="mono small">(${Number(v.c0_i || 0).toFixed(3)}, ${Number(v.c0_q || 0).toFixed(3)})</td>
                          <td class="mono small">(${Number(v.c1_i || 0).toFixed(3)}, ${Number(v.c1_q || 0).toFixed(3)})</td>
                          <td class="mono"><strong>${Number(v.snr || 0).toFixed(2)}</strong></td>
                          <td class="mono">${Number(v.sigma || 0).toFixed(3)}</td>
                          <td class="mono">${Number(v.elongation_0 || 0).toFixed(2)} / ${Number(v.elongation_1 || 0).toFixed(2)}</td>
                          <td>${anom}</td>
                        </tr>`;
                    })
                    .join("")}
                </tbody>
              </table>
            </div>`;
        } else {
          bodyHtml = `<pre style="margin:0; max-height:360px; overflow:auto; background:#0f172a; color:#e2e8f0; padding:12px; border-radius:8px; font-size:0.82rem;">${escapeHtml(JSON.stringify(st.data, null, 2))}</pre>`;
        }
        return `
          <div class="card">
            <div class="card-header">
              <div>
                <h3 class="card-title">${escapeHtml(st.title)}</h3>
                <div class="small muted mono">${escapeHtml(st.function)}</div>
              </div>
              <span class="badge badge-blue">${escapeHtml(st.step)}</span>
            </div>
            ${bodyHtml}
          </div>`;
      })
      .join("");
  } catch (err) {
    container.innerHTML = `<div class="card form-error">Error loading run: ${escapeHtml(err.message)}</div>`;
  }
}

document.getElementById("phase1RunSelect")?.addEventListener("change", (e) => {
  loadPhase1RunDetail(e.target.value);
});
document.getElementById("phase1ReloadBtn")?.addEventListener("click", () => {
  loadPhase1Runs();
});

// ---------- Header Actions ----------

document.getElementById("syncResultsBtn").addEventListener("click", async () => {
  const btn = document.getElementById("syncResultsBtn");
  btn.disabled = true;
  btn.textContent = "Loading...";
  try {
    const res = await apiFetch("/api/sync-results", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ run_ai: false }),
    });
    showToast(`Loaded ${res.imported} new file(s) from results/ (${res.skipped} already loaded)`, 4000);
    await loadOverview();
  } catch (err) {
    showToast("Load error: " + err.message, 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = "📂 Load results/";
  }
});

document.getElementById("syncQhackBtn").addEventListener("click", async () => {
  const btn = document.getElementById("syncQhackBtn");
  btn.disabled = true;
  btn.textContent = "Syncing...";
  try {
    const res = await apiFetch("/api/sync-qhack", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ run_ai: false }),
    });
    showToast(
      `Synced ${res.synced_uploads} result(s), ${res.synced_trials} trial(s) (Server Q=${res.server_q_total})`,
      4500
    );
    await loadOverview();
  } catch (err) {
    showToast("Sync error: " + err.message, 5000);
  } finally {
    btn.disabled = false;
    btn.textContent = "🔄 Sync Chip Logs";
  }
});

document.getElementById("refreshBtn").addEventListener("click", async () => {
  await loadOverview();
  showToast("Refreshed");
});

document.getElementById("logoutBtn").addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST" });
  window.location.href = "/login";
});

// Boot
loadOverview().catch((err) => showToast("Load error: " + err.message, 5000));
