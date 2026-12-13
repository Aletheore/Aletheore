"use strict";
// Architecture map front end. No build step, no external requests. Everything that came from the scan (paths, names,
// messages, source text) goes through esc() before it is placed in markup.
(function () {
  const CARD_W = 236, CARD_H = 108, GAP_X = 110, GAP_Y = 30;
  const FILE_W = 270, FILE_H = 112, FILE_COLS = 3;
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode: state just isn't remembered */ } },
  };

  const state = {
    data: null, selected: null, mode: "breaks", impact: null, showTests: store.get("map.tests") === "1",
    view: "map",            // "map" | "files"
    detail: null,           // /api/node for the selected subsystem
    file: null, fn: null, line: null, source: null,
  };
  let impactSeq = 0, detailSeq = 0, sourceSeq = 0;

  function setPanel(collapsed) {
    document.body.classList.toggle("collapsed", collapsed);
    const tog = $("#tog");
    tog.textContent = collapsed ? "‹" : "›";
    tog.title = collapsed ? "Show panel ( ] )" : "Collapse panel ( ] )";
    store.set("map.panel", collapsed ? "collapsed" : "open");
  }

  const testsQuery = (first) => (state.showTests ? (first ? "?" : "&") + "tests=1" : "");
  const nodeById = (id) => state.data && state.data.nodes.find((n) => n.id === id);
  const currentFile = () => state.detail && state.file && state.detail.files.find((f) => f.path === state.file);

  // ---------------------------------------------------------------- map view
  function position(node) { return { x: node.col * (CARD_W + GAP_X), y: node.row * (CARD_H + GAP_Y) }; }

  function badges(n) {
    const out = [];
    if (n.secrets) out.push(`<span class="tag r">${n.secrets} secret${n.secrets > 1 ? "s" : ""}</span>`);
    if (n.churn > 400) out.push(`<span class="tag a">hot · ${n.churn}</span>`);
    if (n.endpoints) out.push(`<span class="tag">${n.endpoints} endpoints</span>`);
    if (n.dead) out.push(`<span class="tag">${n.dead} dead</span>`);
    if (!n.secrets && !n.dead && n.churn <= 400 && !n.endpoints) out.push('<span class="tag g">quiet</span>');
    out.push(`<span class="tag">${n.funcs} fns</span>`);
    return out.join("");
  }

  function drawEdge(e, byId, hotKeys) {
    const a = byId[e.a], b = byId[e.b];
    if (!a || !b) return "";
    const pa = position(a), pb = position(b);
    let x1, y1, x2, y2, d, dashed = "";
    if (pb.x > pa.x) {
      x1 = pa.x + CARD_W; y1 = pa.y + CARD_H / 2; x2 = pb.x; y2 = pb.y + CARD_H / 2;
      const mid = (x1 + x2) / 2;
      d = `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`;
    } else {
      // Same column or a back-edge: arc over the top and dash it.
      x1 = pa.x + CARD_W / 2; y1 = pa.y; x2 = pb.x + CARD_W / 2; y2 = pb.y;
      const top = Math.min(y1, y2) - 40;
      d = `M${x1},${y1} C${x1},${top} ${x2},${top} ${x2},${y2}`;
      dashed = ' stroke-dasharray="5 4"';
    }
    const hot = hotKeys && hotKeys.has(e.a + "\u0000" + e.b);
    const dim = hotKeys && !hot;
    const width = hot ? 2.6 : Math.min(1 + e.n / 18, 3);
    return `<path d="${d}" fill="none" stroke="${hot ? "#d92d4b" : "#aeb5c2"}" stroke-width="${width}" opacity="${dim ? 0.18 : 0.85}"${dashed}/>` +
      (dim ? "" : `<text class="elab" x="${(x1 + x2) / 2}" y="${(y1 + y2) / 2 - 4}" text-anchor="middle">${e.n} imports</text>`);
  }

  function renderMap() {
    const stage = $("#stage"), data = state.data;
    if (!data.nodes.length) {
      stage.style.width = stage.style.height = "auto";
      stage.innerHTML = '<div class="msg">No source files in this scan, so there is nothing to map.</div>';
      return;
    }
    const byId = {};
    data.nodes.forEach((n) => { byId[n.id] = n; });
    const cols = Math.max(...data.nodes.map((n) => n.col)) + 1;
    const rows = Math.max(...data.nodes.map((n) => n.row)) + 1;
    stage.style.width = cols * (CARD_W + GAP_X) + "px";
    stage.style.height = rows * (CARD_H + GAP_Y) + "px";
    const result = state.impact && state.impact[state.mode];
    const hotKeys = result ? new Set(result.edges.map((e) => e.a + "\u0000" + e.b)) : null;
    let html = '<svg width="100%" height="100%">' + data.edges.map((e) => drawEdge(e, byId, hotKeys)).join("") + "</svg>";
    data.nodes.forEach((n) => {
      const p = position(n);
      const hit = result && result.distance[n.id] !== undefined;
      const fade = result && !hit && n.id !== state.selected;
      html += `<div class="card${state.selected === n.id ? " sel" : ""}${hit ? " hit" : ""}${fade ? " fade" : ""}" style="left:${p.x}px;top:${p.y}px" data-id="${esc(n.id)}">` +
        `<span class="bar"></span><div class="t">${esc(n.name)}<small>${n.files} files</small></div>` +
        `<div class="p">${esc(n.path)}</div><div class="b">${hit ? `<span class="tag r">${result.distance[n.id] === 1 ? "direct" : result.distance[n.id] + " hops"}</span>` : ""}${badges(n)}</div></div>`;
    });
    stage.innerHTML = html;
    stage.querySelectorAll(".card").forEach((card) => {
      card.onclick = () => select(state.selected === card.dataset.id ? null : card.dataset.id);
      card.ondblclick = () => drill(card.dataset.id);
    });
  }

  // ---------------------------------------------------------------- files view
  function renderFiles() {
    const stage = $("#stage"), detail = state.detail;
    if (!detail) {
      stage.style.width = stage.style.height = "auto";
      stage.innerHTML = '<div class="msg">Loading files…</div>';
      return;
    }
    stage.style.width = FILE_COLS * (FILE_W + 20) + "px";
    stage.style.height = Math.ceil(detail.files.length / FILE_COLS) * (FILE_H + 16) + "px";
    stage.innerHTML = detail.files.map((f, i) => {
      const fns = f.funcs.filter((s) => s.kind === "function").length;
      const secrets = f.findings.filter((x) => x.kind === "secret").length;
      const other = f.findings.length - secrets;
      return `<div class="card file${state.file === f.path ? " sel" : ""}" style="left:${(i % FILE_COLS) * (FILE_W + 20)}px;top:${Math.floor(i / FILE_COLS) * (FILE_H + 16)}px;width:${FILE_W}px;height:${FILE_H}px" data-file="${esc(f.path)}">` +
        `<span class="bar" style="background:${f.churn > 150 ? "#d92d4b" : "#c9ced8"}"></span><div class="t">${esc(f.name)}</div><div class="p">${esc(f.path)}</div>` +
        `<div class="b"><span class="tag">${fns} fns</span>${f.churn ? `<span class="tag a">churn ${f.churn}</span>` : ""}` +
        `${secrets ? `<span class="tag r">${secrets} secret${secrets > 1 ? "s" : ""}</span>` : ""}${other ? `<span class="tag r">${other} finding${other > 1 ? "s" : ""}</span>` : ""}</div></div>`;
    }).join("") || '<div class="msg">No files in this subsystem.</div>';
    stage.querySelectorAll(".card.file").forEach((card) => { card.onclick = () => openFile(card.dataset.file); });
  }

  // ---------------------------------------------------------------- side panel
  const hops = (d) => (d === 1 ? "direct" : d + " hops");
  const statBox = (value, label, red) => `<div class="stat"><b${red ? ' style="color:var(--red)"' : ""}>${value}</b><span>${label}</span></div>`;

  function findingRow(file, f) {
    const tag = f.kind === "secret" ? `<span class="tag r">secret</span>` : `<span class="tag ${f.severity === "critical" || f.severity === "major" ? "r" : "a"}">${esc(f.severity || "finding")}</span>`;
    const text = f.kind === "secret" ? esc(f.label) : esc(clip(f.message || f.label, 90));
    return `<div class="row find" data-file="${esc(file)}" data-line="${f.line}">${tag}<span class="n">${text}</span><span class="loc">${esc(file.split("/").pop())}:${f.line}</span></div>`;
  }

  function panelSummary() {
    const data = state.data, t = data.totals;
    return `<h2>Architecture summary</h2><div class="sub">${data.nodes.length} subsystems</div>` +
      `<div class="stats">${statBox(t.files, "files")}${statBox(data.nodes.length, "subsystems")}${statBox(t.secrets, "secrets", t.secrets)}${statBox(t.endpoints, "endpoints")}</div>` +
      (t.hidden ? `<div class="empty">${t.hidden} test and benchmark files are hidden. Tick "Show tests &amp; benchmarks" at the top to include them.</div>` : "") +
      '<div class="empty">Select a subsystem to see its evidence and neighbours. Double-click it to open its files.</div>';
  }

  function impactLists(node) {
    const imp = state.impact;
    const list = (result) => {
      if (!result) return '<div class="empty" style="padding:4px 8px">Loading…</div>';
      return result.nodes.length
        ? result.nodes.map((id) => `<div class="row" data-id="${esc(id)}"><span class="n">${esc(id)}</span><span class="tag">${hops(result.distance[id])}</span></div>`).join("")
        : '<div class="empty" style="padding:4px 8px">Nothing</div>';
    };
    return `<h4>Affected if this changes${imp ? " (" + imp.breaks.nodes.length + ")" : ""}</h4>${list(imp && imp.breaks)}` +
      `<h4>Depends on${imp ? " (" + imp.depends_on.nodes.length + ")" : ""}</h4>${list(imp && imp.depends_on)}` +
      '<div class="note">Import-based, so exact at subsystem level.</div>';
  }

  function nodeFindings() {
    const detail = state.detail;
    if (!detail) return "";
    const rows = [];
    detail.files.forEach((f) => f.findings.forEach((x) => rows.push(findingRow(f.path, x))));
    return `<h4>Findings here${rows.length ? " (" + detail.findings_total + ")" : ""}</h4>` +
      (rows.length ? rows.slice(0, 12).join("") + (rows.length > 12 ? `<div class="empty" style="padding:4px 8px">+ ${rows.length - 12} more in the files view</div>` : "")
        : '<div class="empty" style="padding:4px 8px">No findings in this subsystem.</div>');
  }

  function panelNode(node) {
    let html = `<h2>${esc(node.name)}</h2><div class="sub">${esc(node.path)}</div>` +
      `<div class="stats">${statBox(node.files, "files")}${statBox(node.funcs, "functions")}${statBox(node.secrets, "secrets", node.secrets)}${statBox(node.churn, "churn")}</div>`;
    if (state.view === "map") html += `<button class="primary" id="open-files">Open files and functions</button>`;
    if (state.detail && state.view === "map") {
      html += "<h4>Top files by churn</h4>" + state.detail.files.slice(0, 6).map((f) =>
        `<div class="row" data-file="${esc(f.path)}"><span class="n">${esc(f.name)}</span><i style="width:${Math.min(80, f.churn / 4)}px"></i></div>`).join("");
    }
    html += nodeFindings();
    if (state.view === "map") html += impactLists(node);
    return html;
  }

  function sourceHtml(file) {
    const src = state.source;
    if (!src) return '<div class="empty">Loading source…</div>';
    if (src.error) return `<div class="empty">${esc(src.error)}</div>`;
    const fn = state.fn != null ? file.funcs[state.fn] : null;
    const pins = new Set(file.findings.map((f) => f.line));
    const focus = fn ? fn.l0 : state.line;
    const rows = src.lines.map((text, i) => {
      const n = i + 1;
      const inFn = fn && n >= fn.l0 && n <= fn.l1;
      return `<div class="ln${inFn ? " in" : ""}${pins.has(n) ? " pin" : ""}"${n === focus ? ' id="anchor"' : ""}><span>${n}</span><span>${esc(text)}</span></div>`;
    }).join("");
    return `<div class="src" id="src">${rows}</div>` + (src.truncated ? '<div class="note">Showing the first part of a long file.</div>' : "");
  }

  function panelFile(node, file) {
    const funcs = file.funcs.slice(0, 40).map((s, i) =>
      `<div class="row${state.fn === i ? " on" : ""}" data-fn="${i}"><span class="n">${s.kind === "class" ? "class " : ""}${esc(s.name)}${esc(clip(s.params, 30))}</span><span class="loc">${s.l0}–${s.l1}</span></div>`).join("");
    return `<h2>${esc(file.name)}</h2><div class="sub">${esc(file.path)}</div>` +
      `<div style="margin-bottom:6px"><span class="tag a">churn ${file.churn}</span> <span class="tag">imports ${file.imports}</span> <span class="tag">imported by ${file.imported_by}</span>` +
      ` <span class="tag">${file.owner ? "owner " + esc(file.owner) : "owner unknown"}</span></div>` +
      `<h4>Functions</h4>${funcs || '<div class="empty" style="padding:4px 8px">No functions found.</div>'}` +
      (file.findings.length ? `<h4>Findings</h4>${file.findings.map((f) => findingRow(file.path, f)).join("")}` : "") +
      '<div class="note">Definitions and line ranges are exact.</div>' +
      `<h4>Source</h4>${sourceHtml(file)}`;
  }

  function renderPanel() {
    const side = $("#side");
    if (!state.data) { side.innerHTML = ""; return; }
    const node = state.selected && nodeById(state.selected);
    const file = currentFile();
    if (!node) side.innerHTML = panelSummary();
    else if (file) side.innerHTML = panelFile(node, file);
    else side.innerHTML = panelNode(node);
    side.querySelectorAll("[data-id]").forEach((r) => { r.onclick = () => select(r.dataset.id); });
    side.querySelectorAll("[data-file]").forEach((r) => { r.onclick = () => openFile(r.dataset.file, r.dataset.line ? +r.dataset.line : null); });
    side.querySelectorAll("[data-fn]").forEach((r) => { r.onclick = () => { state.fn = +r.dataset.fn; state.line = null; renderPanel(); scrollToAnchor(); }; });
    const open = $("#open-files");
    if (open) open.onclick = () => drill(state.selected);
    scrollToAnchor();
  }

  function scrollToAnchor() {
    const anchor = $("#anchor"), box = $("#src");
    if (anchor && box) box.scrollTop = Math.max(0, anchor.offsetTop - box.offsetTop - 60);
  }

  function renderCrumbs() {
    const parts = ['<a id="c-map">Map</a>'];
    const node = state.selected && nodeById(state.selected);
    if (state.view === "files" && node) {
      parts.push(state.file ? `<a id="c-files">${esc(node.name)}</a>` : `<b>${esc(node.name)}</b>`);
      if (state.file) parts.push(`<b>${esc(state.file.split("/").pop())}</b>`);
    } else {
      parts[0] = "<b>Map</b>";
    }
    $("#crumbs").innerHTML = parts.join(" › ");
    const toMap = $("#c-map"), toFiles = $("#c-files");
    if (toMap) toMap.onclick = backToMap;
    if (toFiles) toFiles.onclick = () => { state.file = null; state.fn = null; renderAll(); };
    $("#hint").textContent = state.view === "files"
      ? "Files ranked by churn. Click a file for its functions and source; findings are pinned to their lines. Esc goes back."
      : "Left to right: what depends on what. Click a subsystem for its blast radius, double-click to open its files.";
  }

  function renderBar() {
    const bar = $("#bar"), result = state.impact && state.impact[state.mode];
    if (!state.selected || !state.data || state.view !== "map") { bar.style.display = "none"; return; }
    const node = nodeById(state.selected);
    bar.style.display = "flex";
    $("#bsel").textContent = node ? node.name : "";
    bar.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.mode === state.mode));
    $("#bcnt").innerHTML = result
      ? `<span class="cnt">${result.nodes.length}</span> subsystem${result.nodes.length === 1 ? "" : "s"} ${state.mode === "breaks" ? "affected" : "depended on"}`
      : "";
  }

  function renderAll() {
    if (!state.data) return;
    if (state.view === "files") renderFiles(); else renderMap();
    renderCrumbs();
    renderPanel();
    renderBar();
  }

  // ---------------------------------------------------------------- data loading
  async function getJson(url) {
    const r = await fetch(url);
    let body = null;
    try { body = await r.json(); } catch (e) { /* no body */ }
    if (!r.ok) throw new Error((body && body.error) || "request failed");
    return body;
  }

  async function loadImpact(id) {
    const seq = ++impactSeq;
    try {
      const [breaks, depends] = await Promise.all(["breaks", "depends_on"].map((dir) =>
        getJson(`/api/impact?id=${encodeURIComponent(id)}&dir=${dir}${testsQuery(false)}`)));
      if (seq !== impactSeq) return; // a newer selection superseded this one
      state.impact = { breaks, depends_on: depends };
    } catch (e) {
      if (seq !== impactSeq) return;
      state.impact = null;
    }
    renderAll();
  }

  async function loadDetail(id) {
    const seq = ++detailSeq;
    try {
      const detail = await getJson(`/api/node?id=${encodeURIComponent(id)}${testsQuery(false)}`);
      if (seq !== detailSeq) return;
      state.detail = detail;
    } catch (e) {
      if (seq !== detailSeq) return;
      state.detail = null;
    }
    renderAll();
  }

  async function loadSource(path) {
    const seq = ++sourceSeq;
    state.source = null;
    try {
      const src = await getJson(`/api/source?path=${encodeURIComponent(path)}`);
      if (seq !== sourceSeq) return;
      state.source = src;
    } catch (e) {
      if (seq !== sourceSeq) return;
      state.source = { error: e.message };
    }
    renderPanel();
  }

  // ---------------------------------------------------------------- navigation
  function select(id) {
    state.selected = id;
    state.impact = null; state.detail = null; state.file = null; state.fn = null; state.line = null; state.source = null;
    impactSeq++; detailSeq++; sourceSeq++;
    if (state.view === "files" && !id) state.view = "map";
    renderAll();
    if (id) { loadImpact(id); loadDetail(id); }
  }

  function drill(id) {
    if (state.selected !== id) select(id);
    state.view = "files";
    renderAll();
  }

  function openFile(path, line) {
    if (state.view !== "files") state.view = "files";
    state.file = path; state.fn = null; state.line = line || null;
    renderAll();
    loadSource(path);
  }

  function backToMap() {
    state.view = "map"; state.file = null; state.fn = null; state.line = null; state.source = null;
    renderAll();
  }

  async function load() {
    const stage = $("#stage");
    let data;
    try {
      data = await getJson("/api/map" + testsQuery(true));
    } catch (e) {
      state.data = null;
      stage.style.width = stage.style.height = "auto";
      stage.innerHTML = `<div class="msg">${esc(e.message === "request failed" ? "Could not reach the dashboard server." : e.message)}</div>`;
      renderPanel();
      renderBar();
      return;
    }
    state.data = data;
    if (state.selected && !nodeById(state.selected)) {
      state.selected = null; state.view = "map"; state.file = null; state.detail = null; state.impact = null;
    }
    $("#scan").textContent = data.scanned_at ? "scanned " + String(data.scanned_at).slice(0, 16).replace("T", " ") : "";
    renderAll();
    if (state.selected) {
      loadImpact(state.selected);
      loadDetail(state.selected);
      if (state.file) loadSource(state.file);
    }
  }

  function watchForRescans() {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource("/events");
    source.addEventListener("refresh", () => { load(); });
  }

  $("#bar").querySelectorAll("button").forEach((b) => {
    b.onclick = () => { state.mode = b.dataset.mode; renderAll(); };
  });
  $("#tog").onclick = () => setPanel(!document.body.classList.contains("collapsed"));
  document.addEventListener("keydown", (e) => {
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === "]") setPanel(!document.body.classList.contains("collapsed"));
    if (e.key === "Escape") {
      if (state.file) { state.file = null; state.fn = null; state.line = null; state.source = null; renderAll(); }
      else if (state.view === "files") backToMap();
      else if (state.selected) select(null);
    }
  });
  const testsBox = $("#tests");
  testsBox.checked = state.showTests;
  testsBox.onchange = () => { state.showTests = testsBox.checked; store.set("map.tests", state.showTests ? "1" : "0"); load(); };
  setPanel(store.get("map.panel") === "collapsed");

  window.MapApp = { select, drill, openFile, reload: load, state };
  load();
  watchForRescans();
})();
