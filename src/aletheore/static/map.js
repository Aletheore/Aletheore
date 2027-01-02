"use strict";
// Architecture map front end. No build step, no external requests. Everything that came from the scan (paths, names,
// messages, source text) goes through esc() before it is placed in markup.
(function () {
  const CARD_W = 236, CARD_H = 108, GAP_X = 110, GAP_Y = 30;
  const FN_W = 210, FN_H = 92, FN_GAP_X = 90, FN_GAP_Y = 20, HEAD_H = 58;
  const MARKERS = '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#aeb5c2"/></marker>' +
    '<marker id="arr-hot" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#d92d4b"/></marker></defs>';
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode: state just isn't remembered */ } },
  };

  const state = {
    data: null, selected: null, lens: ["risk", "hot", "dead", "endpoints", "changed"].includes(store.get("map.lens")) ? store.get("map.lens") : "risk", mode: "breaks", impact: null, showTests: store.get("map.tests") === "1",
    userZoom: null,         // null = auto-fit; a number once the person zooms by hand
    view: "map",            // "map" | "files"
    detail: null,           // /api/node for the selected subsystem
    file: null, fn: null, line: null, source: null,
    overlay: null,          // /api/overlay result while a branch is being compared
  };
  let impactSeq = 0, detailSeq = 0, sourceSeq = 0, fileImpactSeq = 0, fnImpactSeq = 0;

  function setPanel(collapsed) {
    document.body.classList.toggle("collapsed", collapsed);
    const tog = $("#tog");
    tog.textContent = collapsed ? "‹" : "›";
    tog.title = collapsed ? "Show panel ( ] )" : "Collapse panel ( ] )";
    store.set("map.panel", collapsed ? "collapsed" : "open");
    fit();
  }

  // Shrink a wide map so it fits beside the panel instead of hiding under it. Never below 75%: past that it is unreadable.
  function fit(whole) {
    const stage = $("#stage"), main = $("#main");
    if (!stage || !main) return;
    stage.style.zoom = 1;
    const need = stage.offsetWidth, have = main.clientWidth - 36;
    // Shrink to fit (never below 60%), or grow into spare room (never above 130%) so a closed panel is put to use.
    // Once the person zooms by hand their choice stands until they press Fit.
    // `whole` (the Fit button) shows the entire map even if that is small; the automatic fit keeps text legible (60%).
    const floor = whole === true || state.fitWhole ? 0.2 : 0.6;
    stage.style.zoom = state.userZoom || (need > 0 ? Math.min(1.3, Math.max(floor, have / need)) : 1);
    const label = $("#zlabel");
    if (label) label.textContent = Math.round(stage.style.zoom * 100) + "%";
  }

  function zoomBy(factor) {
    const stage = $("#stage"), now = parseFloat(stage.style.zoom) || 1;
    state.userZoom = Math.min(2.5, Math.max(0.2, now * factor));
    state.fitWhole = false;
    fit();
  }

  function setupZoomPan() {
    $("#zin").onclick = () => zoomBy(1.2);
    $("#zout").onclick = () => zoomBy(1 / 1.2);
    $("#zfit").onclick = () => { state.userZoom = null; state.fitWhole = true; fit(true); };
    const main = $("#main");
    // Ctrl/Cmd + wheel (and trackpad pinch) zooms; a plain wheel still scrolls.
    main.addEventListener("wheel", (e) => {
      if (!(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      zoomBy(e.deltaY < 0 ? 1.1 : 1 / 1.1);
    }, { passive: false });
    // Drag empty space to pan.
    let drag = null;
    main.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest(".card, .chip, .res, a, button, input")) return;
      drag = { x: e.clientX, y: e.clientY, left: main.scrollLeft, top: main.scrollTop, moved: false };
    });
    window.addEventListener("mousemove", (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < 4) return;
      drag.moved = true;
      main.classList.add("panning");
      main.scrollLeft = drag.left - dx;
      main.scrollTop = drag.top - dy;
    });
    window.addEventListener("mouseup", () => { drag = null; main.classList.remove("panning"); });
  }

  const testsQuery = (first) => (state.showTests ? (first ? "?" : "&") + "tests=1" : "");
  const nodeById = (id) => state.data && state.data.nodes.find((n) => n.id === id);
  const currentFile = () => state.detail && state.file && state.detail.files.find((f) => f.path === state.file);

  // ---------------------------------------------------------------- map view
  // A long dependency chain (Django's has 17 layers) would be thousands of pixels wide, so layers wrap into bands of
  // at most MAX_COLS columns, read left to right then top to bottom.
  const MAX_COLS = 6;
  let layout = { pos: {}, width: 0, height: 0 };

  function computeLayout(nodes) {
    const bands = Math.floor(Math.max(...nodes.map((n) => n.col)) / MAX_COLS) + 1;
    const rowsIn = Array(bands).fill(1);
    nodes.forEach((n) => { const b = Math.floor(n.col / MAX_COLS); rowsIn[b] = Math.max(rowsIn[b], n.row + 1); });
    const top = []; let y = 0;
    rowsIn.forEach((r, b) => { top[b] = y; y += r * (CARD_H + GAP_Y) + (b < bands - 1 ? 46 : 0); });
    const pos = {};
    nodes.forEach((n) => {
      const b = Math.floor(n.col / MAX_COLS);
      pos[n.id] = { x: (n.col % MAX_COLS) * (CARD_W + GAP_X), y: top[b] + n.row * (CARD_H + GAP_Y) };
    });
    layout = { pos, width: Math.min(bands > 1 ? MAX_COLS : Math.max(...nodes.map((n) => n.col)) + 1, MAX_COLS) * (CARD_W + GAP_X), height: y };
  }

  function position(node) { return layout.pos[node.id]; }

  const LENS_HELP = {
    risk: "Risk blends secrets (weighted most), churn and dead code into one score. Darker bar = riskier subsystem.",
    hot: "Hotspots = how often the files changed in git history (churn). Darker bar = changed more, so likelier to break again.",
    dead: "Dead code = functions and modules nothing else references. Darker bar = more unused code to remove.",
    endpoints: "Endpoints = HTTP routes the scan found. Darker bar = more of your public surface lives here.",
    changed: "Changed = files that differ from the previous scan (or, with no earlier scan, uncommitted git changes). Darker bar = more changed files.",
  };

  // The lens's own signal leads in its colour; everything else is quiet grey so one lens reads as one thing.
  function badges(n) {
    const own = {
      risk: [n.secrets ? `${n.secrets} secret${n.secrets > 1 ? "s" : ""}` : "", n.dead ? `${n.dead} dead` : ""],
      hot: [n.churn ? `churn ${n.churn}` : ""],
      dead: [n.dead ? `${n.dead} dead` : ""],
      endpoints: [n.endpoints ? `${n.endpoints} endpoint${n.endpoints > 1 ? "s" : ""}` : ""],
      changed: [n.changed ? `${n.changed} changed` : ""],
    }[state.lens].filter(Boolean);
    const out = own.map((t) => `<span class="tag lens">${t}</span>`);
    if (!own.length) out.push(`<span class="tag">none</span>`);
    out.push(`<span class="tag">${n.funcs} fns</span>`);
    return out.join("");
  }

  function drawEdge(e, byId, hotKeys) {
    const a = byId[e.a], b = byId[e.b];
    if (!a || !b) return "";
    const pa = position(a), pb = position(b);
    let x1, y1, x2, y2, d, dashed = "";
    if (pb.y >= pa.y + CARD_H + 20) {
      // Different band (the chain wrapped): leave from the bottom, enter from the top.
      x1 = pa.x + CARD_W / 2; y1 = pa.y + CARD_H; x2 = pb.x + CARD_W / 2; y2 = pb.y;
      const mid = (y1 + y2) / 2;
      d = `M${x1},${y1} C${x1},${mid} ${x2},${mid} ${x2},${y2}`;
    } else if (pb.x > pa.x) {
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
    const sc = state.scancmp, key = e.a + "\u0000" + e.b;
    if (e.ghost) {
      return `<path d="${d}" fill="none" stroke="#d92d4b" stroke-width="2" opacity="0.7" stroke-dasharray="2 5" marker-end="url(#arr-hot)"><title>${esc(a.name)} no longer imports from ${esc(b.name)} (was ${e.n} import${e.n > 1 ? "s" : ""})</title></path>`;
    }
    const isNew = sc && sc.addedKeys.has(key), moved = sc && sc.changedKeys.get(key);
    if (isNew || moved) {
      const note = isNew ? `new since the earlier scan: ${e.n} import${e.n > 1 ? "s" : ""}` : `${moved.old} imports before, ${moved.new} now`;
      return `<path d="${d}" fill="none" stroke="${isNew ? "#16a34a" : "#d97706"}" stroke-width="2.6" opacity="0.95" marker-end="url(#arr)"${dashed}><title>${esc(a.name)} → ${esc(b.name)}: ${note}</title></path>`;
    }
    const hot = hotKeys && hotKeys.has(key);
    const dim = hotKeys && !hot;
    const width = hot ? 2.6 : Math.min(1 + e.n / 18, 3);
    return `<path d="${d}" fill="none" stroke="${hot ? "#d92d4b" : "#aeb5c2"}" stroke-width="${width}" opacity="${dim ? 0.18 : 0.85}" marker-end="url(#${hot ? "arr-hot" : "arr"})"${dashed}><title>${esc(a.name)} imports from ${esc(b.name)}: ${e.n} import${e.n > 1 ? "s" : ""}</title></path>` +
      (!hot ? "" : `<text class="elab" x="${(x1 + x2) / 2}" y="${(y1 + y2) / 2 - 4}" text-anchor="middle">${e.n} imports</text>`);
  }

  const LENS_LABEL = { risk: "Risk", hot: "Hotspots", dead: "Dead code", endpoints: "Endpoints", changed: "Changed" };
  const LENS_HUE = { risk: "217,45,75", hot: "217,119,6", dead: "100,116,139", endpoints: "37,99,235", changed: "22,163,74" };

  function lensScore(id) {
    const lens = state.data && state.data.lens;
    return lens && lens.available ? lens.scores[id] || 0 : 0;
  }

  function lensColor(id) {
    const t = lensScore(id);
    return t <= 0 ? "#c9ced8" : `rgba(${LENS_HUE[state.lens]},${(0.3 + 0.7 * t).toFixed(2)})`;
  }

  function renderLens() {
    document.querySelectorAll("#lens button").forEach((b) => b.classList.toggle("on", b.dataset.lens === state.lens));
    const lens = state.data && state.data.lens;
    const ch = state.data && state.data.changes;
    $("#lensnote").textContent = lens && !lens.available ? lens.reason
      : state.lens === "changed" && ch && ch.source
        ? `${ch.files_changed} file${ch.files_changed === 1 ? "" : "s"}${ch.functions_changed ? ` and ${ch.functions_changed} function${ch.functions_changed === 1 ? "" : "s"}` : ""} ${ch.source === "snapshot" ? "changed since the scan of " + String(ch.since).slice(0, 10) : "have uncommitted changes"}`
        : "";
    const box = $("#lensdesc");
    box.style.display = state.view === "map" ? "" : "none";
    box.querySelector("span").textContent = LENS_HELP[state.lens];
    box.querySelector("i").style.background = `linear-gradient(90deg,#c9ced8,rgba(${LENS_HUE[state.lens]},1))`;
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
    computeLayout(data.nodes);
    stage.style.width = layout.width + "px";
    stage.style.height = layout.height + 30 + "px";
    const result = state.impact && state.impact[state.mode];
    const hotKeys = result ? new Set(result.edges.map((e) => e.a + "\u0000" + e.b)) : null;
    // A big repo's map is a hairball of links; draw the strongest ones plus every link of the selected subsystem.
    const shown = data.edges.filter((e) => !data.pruned || e.top || e.a === state.selected || e.b === state.selected ||
      (hotKeys && hotKeys.has(e.a + "\u0000" + e.b)));
    const ghosts = state.scancmp ? state.scancmp.removed_edges.filter((e) => byId[e.a] && byId[e.b]).map((e) => ({ ...e, ghost: true })) : [];
    let html = '<svg width="100%" height="100%">' + MARKERS + shown.concat(ghosts).map((e) => drawEdge(e, byId, hotKeys)).join("") + "</svg>";
    if (data.pruned) html += `<div class="prunenote">Showing the ${shown.length} strongest of ${data.edges.length} links. Select a subsystem to see all of its own.</div>`;
    data.nodes.forEach((n) => {
      const p = position(n);
      const hit = result && result.distance[n.id] !== undefined;
      const fade = result && !hit && n.id !== state.selected;
      html += `<div class="card${state.selected === n.id ? " sel" : ""}${hit ? " hit" : ""}${fade ? " fade" : ""}${ovClass(n.id)}" style="left:${p.x}px;top:${p.y}px" data-id="${esc(n.id)}">` +
        `<span class="bar" style="background:${lensColor(n.id)}"></span><div class="t">${esc(n.name)}<small>${n.files} files</small></div>` +
        `<div class="p">${esc(n.path)}</div><div class="b">${hit ? `<span class="tag r">${result.distance[n.id] === 1 ? "direct" : result.distance[n.id] + " hops"}</span>` : ""}${badges(n)}</div></div>`;
    });
    stage.innerHTML = html;
    stage.querySelectorAll(".card").forEach((card) => {
      card.onclick = () => select(state.selected === card.dataset.id ? null : card.dataset.id);
      card.ondblclick = () => drill(card.dataset.id);
    });
  }

  // ---------------------------------------------------------------- files view
  function heat(churn, max) {
    const t = churn / max;
    return t < 0.02 ? "#c9ced8" : `rgba(217,45,75,${(0.25 + 0.75 * t).toFixed(2)})`;
  }

  function fileCard(f, x, y, maxChurn, extra) {
    const fns = f.funcs.filter((s) => s.kind === "function").length;
    const secrets = f.findings.filter((q) => q.kind === "secret").length;
    const other = f.findings.length - secrets;
    return `<div class="card file${state.file === f.path ? " sel" : ""}${extra || ""}" style="left:${x}px;top:${y}px;width:${FN_W}px;height:${FN_H}px" data-file="${esc(f.path)}" title="${esc(f.path)}">` +
      `<span class="bar" style="background:${heat(f.churn, maxChurn)}"></span><div class="t">${esc(clip(f.name, 26))}</div>` +
      `<div class="p" style="padding-top:0">${esc(clip(f.path.split("/").slice(0, -1).slice(-2).join("/"), 30))}</div>` +
      `<div class="b" style="padding-top:2px"><span class="tag">${fns} fns</span>${f.churn ? `<span class="tag a">churn ${f.churn}</span>` : ""}` +
      `${f.change ? `<span class="tag lens">${f.change}</span>` : ""}${secrets ? `<span class="tag r">${secrets} secret${secrets > 1 ? "s" : ""}</span>` : ""}${other ? `<span class="tag r">${other} finding${other > 1 ? "s" : ""}</span>` : ""}</div></div>`;
  }

  function fileEdge(a, b, hot) {
    const stroke = hot ? "#d92d4b" : "#aeb5c2", marker = hot ? "arr-hot" : "arr";
    let d;
    if (b.y >= a.y + FN_H + 10) {
      const x1 = a.x + FN_W / 2, y1 = a.y + FN_H, x2 = b.x + FN_W / 2, y2 = b.y, mid = (y1 + y2) / 2;
      d = `M${x1},${y1} C${x1},${mid} ${x2},${mid} ${x2},${y2}`;
    } else if (b.x > a.x) {
      const x1 = a.x + FN_W, y1 = a.y + FN_H / 2, x2 = b.x, y2 = b.y + FN_H / 2, mid = (x1 + x2) / 2;
      d = `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`;
    } else {
      const x1 = a.x + FN_W / 2, y1 = a.y, x2 = b.x + FN_W / 2, y2 = b.y, top = Math.min(y1, y2) - 30;
      d = `M${x1},${y1} C${x1},${top} ${x2},${top} ${x2},${y2}`;
    }
    return `<path d="${d}" fill="none" stroke="${stroke}" stroke-width="${hot ? 2.2 : 1.3}" opacity="${hot ? 0.95 : 0.7}" marker-end="url(#${marker})"/>`;
  }

  function renderFiles() {
    const stage = $("#stage"), detail = state.detail;
    if (!detail) {
      stage.style.width = stage.style.height = "auto";
      stage.innerHTML = '<div class="msg">Loading files…</div>';
      return;
    }
    const g = detail.graph, byPath = {};
    detail.files.forEach((f) => { byPath[f.path] = f; });
    const maxChurn = Math.max(1, ...detail.files.map((f) => f.churn));
    const linked = g.nodes.filter((n) => !n.standalone), alone = g.nodes.filter((n) => n.standalone);
    // Wrap long import chains into bands of at most FILE_COLS columns, like the subsystem map.
    const FILE_COLS = 5, graphTop = HEAD_H, pos = {};
    const bands = linked.length ? Math.floor(Math.max(...linked.map((n) => n.col)) / FILE_COLS) + 1 : 0;
    const rowsIn = Array(bands).fill(1);
    linked.forEach((n) => { const b = Math.floor(n.col / FILE_COLS); rowsIn[b] = Math.max(rowsIn[b], n.row + 1); });
    const bandTop = []; let graphH = 0;
    rowsIn.forEach((r, b) => { bandTop[b] = graphTop + graphH; graphH += r * (FN_H + FN_GAP_Y) + (b < bands - 1 ? 30 : 0); });
    linked.forEach((n) => {
      pos[n.path] = { x: (n.col % FILE_COLS) * (FN_W + FN_GAP_X), y: bandTop[Math.floor(n.col / FILE_COLS)] + n.row * (FN_H + FN_GAP_Y) };
    });
    const cols = linked.length ? Math.min(FILE_COLS, Math.max(...linked.map((n) => n.col)) + 1) : 0;
    const aloneTop = graphTop + graphH + (linked.length ? 44 : 0) + (alone.length ? 26 : 0);
    const aloneCols = 4;
    alone.forEach((n, i) => { pos[n.path] = { x: (i % aloneCols) * (FN_W + 16), y: aloneTop + Math.floor(i / aloneCols) * (FN_H + 16) }; });
    const width = Math.max(cols * (FN_W + FN_GAP_X) - FN_GAP_X, aloneCols * (FN_W + 16), 520);
    const height = aloneTop + Math.ceil(alone.length / aloneCols) * (FN_H + 16) + (g.hidden ? 40 : 0);
    stage.style.width = width + "px";
    stage.style.height = height + "px";

    const chips = (items, word) => items.length
      ? `<span class="lbl">${word}</span>` + items.slice(0, 6).map((i) => `<a class="chip" data-sub="${esc(i.id)}">${esc(i.id)} <b>${i.n}</b></a>`).join("") + (items.length > 6 ? `<span class="lbl">+${items.length - 6} more</span>` : "")
      : `<span class="lbl">${word}: none</span>`;
    let html = `<div class="strip">${chips(g.used_by, "Used by")}<span class="sep">·</span>${chips(g.uses, "Uses")}</div>`;
    html += '<svg width="100%" height="100%">' + MARKERS + g.edges.map((e) => {
      const hot = state.file && (e.a === state.file || e.b === state.file);
      return pos[e.a] && pos[e.b] ? fileEdge(pos[e.a], pos[e.b], hot) : "";
    }).join("") + "</svg>";
    linked.forEach((n) => { html += fileCard(byPath[n.path], pos[n.path].x, pos[n.path].y, maxChurn); });
    if (alone.length) html += `<div class="lane-label" style="top:${aloneTop - 24}px">Standalone: no imports among the files shown</div>`;
    alone.forEach((n) => { html += fileCard(byPath[n.path], pos[n.path].x, pos[n.path].y, maxChurn); });
    if (g.hidden) html += `<div class="lane-label" style="top:${height - 26}px">+ ${g.hidden} lower-priority files: see "All files" in the panel</div>`;
    stage.innerHTML = html || '<div class="msg">No files in this subsystem.</div>';
    stage.querySelectorAll(".card.file").forEach((card) => { card.onclick = () => openFile(card.dataset.file); });
    stage.querySelectorAll(".chip").forEach((chip) => { chip.onclick = () => { backToMap(); select(chip.dataset.sub); }; });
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
      `<div class="stats">${statBox(t.files, "files")}${statBox(data.nodes.length, "subsystems")}${statBox(t.secrets, "secrets", t.secrets)}${t.endpoints_checked === false ? `<div class="stat" title="Endpoint mapping was skipped in this scan, so the count is unknown, not zero."><b>—</b><span>endpoints (not scanned)</span></div>` : statBox(t.endpoints, "endpoints")}</div>` +
      (t.hidden ? `<div class="empty">${t.hidden} test and benchmark files are hidden.${window.__SNAPSHOT__ ? " They are not part of this exported copy." : ' Tick "Show tests &amp; benchmarks" at the top to include them.'}</div>` : "") +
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
    if (state.view === "files" && state.detail) {
      html += `<h4>All files (${state.detail.file_count})</h4>` + state.detail.files.map((f) =>
        `<div class="row" data-file="${esc(f.path)}"><span class="n">${esc(f.name)}</span>${f.findings.length ? `<span class="tag r">${f.findings.length}</span>` : ""}<i style="width:${Math.min(60, f.churn / 4)}px"></i></div>`).join("");
    }
    if (state.view === "map") html += impactLists(node);
    return html;
  }

  // The function in focus: picked in the panel, or the one a search result pointed at by its first line.
  function activeFn(file) {
    if (state.fn != null) return state.fn;
    const at = state.line != null ? file.funcs.findIndex((f) => f.l0 === state.line) : -1;
    return at >= 0 ? at : null;
  }

  function sourceHtml(file) {
    const src = state.source;
    if (!src) return '<div class="empty">Loading source…</div>';
    if (src.error) return `<div class="empty">${esc(src.error)}</div>`;
    const active = activeFn(file), fn = active != null ? file.funcs[active] : null;
    const pins = new Set(file.findings.map((f) => f.line));
    const focus = fn ? fn.l0 : state.line;
    const rows = src.lines.map((text, i) => {
      const n = i + 1;
      const inFn = fn && n >= fn.l0 && n <= fn.l1;
      return `<div class="ln${inFn ? " in" : ""}${pins.has(n) ? " pin" : ""}"${n === focus ? ' id="anchor"' : ""}><span>${n}</span><span>${esc(text)}</span></div>`;
    }).join("");
    return `<div class="src" id="src">${rows}</div>` + (src.truncated ? '<div class="note">Showing the first part of a long file.</div>' : "");
  }

  const jumpRow = (path, sub, line, right) => sub
    ? `<div class="row" data-jump="${esc(path)}" data-sub="${esc(sub)}"${line ? ` data-line="${line}"` : ""}><span class="n">${esc(path)}${line ? ":" + line : ""}</span><span class="loc">${right}</span></div>`
    : `<div class="row"><span class="n">${esc(path)}${line ? ":" + line : ""}</span><span class="loc">${right}</span></div>`;

  function fileImpactHtml(file) {
    const imp = state.fileImpact;
    if (!imp || imp.path !== file.path) return '<h4>Blast radius</h4><div class="empty" style="padding:4px 8px">Tracing imports…</div>';
    if (imp.error) return `<h4>Blast radius</h4><div class="empty" style="padding:4px 8px">${esc(imp.error)}</div>`;
    const list = (result, label) => {
      const rows = result.nodes.slice(0, 6).map((n) => jumpRow(n.path, n.subsystem, null, n.distance === 1 ? "direct" : n.distance + " hops")).join("");
      const more = result.nodes.length > 6 ? `<div class="empty" style="padding:2px 8px">+${result.nodes.length - 6} more</div>` : "";
      return `<div class="lbl2">${label} (${result.nodes.length})</div>${rows || '<div class="empty" style="padding:2px 8px">None.</div>'}${more}`;
    };
    return `<h4>Blast radius ${confTag("exact")}</h4>` +
      list(imp.breaks, "Affected if this file changes") + list(imp.depends_on, "This file depends on");
  }

  function fnImpactHtml(file) {
    const fi = state.fnImpact, i = activeFn(file);
    if (i == null) return "";
    const fn = file.funcs[i];
    if (!fi || fi.name !== fn.name) return `<h4>Callers of ${esc(fn.name)}</h4><div class="empty" style="padding:4px 8px">Searching…</div>`;
    if (fi.error) return `<h4>Callers of ${esc(fn.name)}</h4><div class="empty" style="padding:4px 8px">${esc(fi.error)}</div>`;
    const r = fi.result;
    const defs = r.ambiguous ? `<div class="note">“${esc(fn.name)}” is defined in ${r.definitions.length} files, so callers below may belong to any of them: ${r.definitions.map((d) => esc(d.path)).join(", ")}.</div>` : "";
    const ordered = [...r.callers].sort((a, b) => (a.confidence === "exact" ? 0 : 1) - (b.confidence === "exact" ? 0 : 1));
    const rows = ordered.slice(0, 15).map((c) => jumpRow(c.path, c.subsystem, c.line, c.confidence === "exact" ? confTag("exact") : "")).join("");
    const proven = r.exact_callers ? `<div class="note">${r.exact_callers} of ${r.callers_total || r.callers.length} call${(r.callers_total || r.callers.length) > 1 ? "s were" : " was"} resolved to this exact definition by the scan; the rest are matched by name.</div>` : "";
    const total = r.callers_total || r.callers.length;
    const more = total > 15 ? `<div class="empty" style="padding:2px 8px">+${total - 15} more</div>` : "";
    return `<h4>Callers of ${esc(fn.name)} ${confTag(r.confidence || "approximate")}</h4>` +
      defs + proven + (rows || '<div class="empty" style="padding:4px 8px">No references found in scanned code outside its own definition.</div>') + more +
      (r.other_mentions ? `<div class="empty" style="padding:2px 8px">+${r.other_mentions} mention${r.other_mentions > 1 ? "s" : ""} in docs or other unscanned files</div>` : "");
  }

  const CONF = {
    exact: ["exact", "g", "Read directly from the scan: imports, definitions and line ranges, or a call the scan resolved to one definition."],
    approximate: ["approximate", "a", "Found by matching names, not by resolving types, so it can include same-named code elsewhere. Check each one."],
    unresolved: ["unresolved", "a", "The route exists but the scan could not tell which function handles it."],
    unknown: ["unknown", "", "Not enough history in the scan to say."],
  };
  const confTag = (kind) => `<span class="tag ${CONF[kind][1]}" title="${esc(CONF[kind][2])}">${CONF[kind][0]}</span>`;

  function endpointsHtml(file) {
    if (!file.endpoints || !file.endpoints.length) return "";
    return `<h4>Endpoints</h4>` + file.endpoints.map((e) =>
      `<div class="row"><span class="n">${esc(e.method)} ${esc(e.path)}</span><span class="loc">${e.handler ? esc(e.handler) : ""} ${e.confidence !== "exact" ? confTag(e.confidence || "unresolved") : ""}</span></div>`).join("");
  }

  function httpCandidatesHtml(file) {
    const rows = file.http_candidates || [];
    if (!rows.length) return "";
    const more = Math.max(0, (file.http_candidate_count || 0) - rows.length);
    return `<h4>HTTP dependency candidates</h4><div class="note">Matching method and path; runtime destination is not verified.</div>` + rows.map((e) =>
      `<div class="row"><span class="n">${esc(e.direction)}: ${esc(e.method)} ${esc(e.path)} <span class="loc">${e.contract ? "contract" : "candidate"}${e.ambiguous ? ", ambiguous" : ""}</span></span><span class="loc">${esc(e.other_file)}:${esc(e.other_line)}</span></div>`).join("") +
      (more ? `<div class="note">${more} more candidates; use the HTTP client query to inspect all.</div>` : "");
  }

  function panelFile(node, file) {
    const funcs = file.funcs.slice(0, 40).map((s, i) =>
      `<div class="row${activeFn(file) === i ? " on" : ""}" data-fn="${i}"><span class="n">${s.kind === "class" ? "class " : ""}${esc(s.name)}${esc(clip(s.params, 30))}</span><span class="loc">${s.changed ? '<span class="tag lens">changed</span> ' : ""}${s.l0}–${s.l1}</span></div>`).join("");
    return `<h2>${esc(file.name)}</h2><div class="sub">${esc(file.path)}</div>` +
      `<div style="margin-bottom:6px">${file.change ? `<span class="tag lens">${file.change}</span> ` : ""}<span class="tag a">churn ${file.churn}</span> <span class="tag">imports ${file.imports}</span> <span class="tag">imported by ${file.imported_by}</span>` +
      ` ${file.owner ? `<span class="tag">owner ${esc(file.owner)}</span>` : `<span class="tag" title="${esc(CONF.unknown[2])}">owner unknown</span>`}</div>` +
      endpointsHtml(file) +
      httpCandidatesHtml(file) +
      fileImpactHtml(file) +
      `<h4>Functions</h4>${funcs || '<div class="empty" style="padding:4px 8px">No functions found.</div>'}` +
      (file.findings.length ? `<h4>Findings</h4>${file.findings.map((f) => findingRow(file.path, f)).join("")}` : "") +
      fnImpactHtml(file) +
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
    if (state.overlay) side.insertAdjacentHTML("afterbegin", overlayBox());
    side.querySelectorAll("[data-id]").forEach((r) => { r.onclick = () => select(r.dataset.id); });
    side.querySelectorAll("[data-file]").forEach((r) => { r.onclick = () => openFile(r.dataset.file, r.dataset.line ? +r.dataset.line : null); });
    side.querySelectorAll("[data-fn]").forEach((r) => { r.onclick = () => {
      state.fn = +r.dataset.fn; state.line = null; renderPanel(); scrollToAnchor();
      const f = currentFile(); if (f) loadFnImpact(f.funcs[state.fn].name, f.path);
    }; });
    side.querySelectorAll("[data-jump]").forEach((r) => {
      r.onclick = () => jumpTo({ kind: "file", subsystem: r.dataset.sub, path: r.dataset.jump, line: r.dataset.line ? +r.dataset.line : null });
    });
    const open = $("#open-files");
    if (open) open.onclick = () => drill(state.selected);
    scrollToAnchor();
  }

  function scrollToAnchor() {
    const anchor = $("#anchor"), box = $("#src");
    if (anchor && box) box.scrollTop = Math.max(0, anchor.offsetTop - 60);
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
      ? "Arrows point from a file to what it imports. Redder bars mean more churn. Click a file for its functions and source. Esc goes back."
      : "Left to right: what depends on what. Click a subsystem for its blast radius, double-click to open its files.";
  }

  function liftZoom() { // keep the zoom control just above the selection bar, whatever height it wraps to
    const bar = $("#bar"), z = $("#zoombar");
    z.style.bottom = bar.style.display === "none" ? "" : (bar.offsetHeight + 30) + "px";
  }
  function renderBar() {
    const bar = $("#bar"), result = state.impact && state.impact[state.mode];
    if (!state.selected || !state.data || state.view !== "map") { bar.style.display = "none"; document.body.classList.remove("hasbar"); liftZoom(); return; }
    const node = nodeById(state.selected);
    bar.style.display = "flex";
    document.body.classList.add("hasbar");
    $("#bsel").textContent = node ? node.name : "";
    bar.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.mode === state.mode));
    requestAnimationFrame(liftZoom);
    $("#bcnt").innerHTML = result
      ? `<span class="cnt">${result.nodes.length}</span> subsystem${result.nodes.length === 1 ? "" : "s"} ${state.mode === "breaks" ? "affected" : "depended on"}`
      : "";
  }

  function renderAll() {
    if (!state.data) return;
    if (state.view === "files") renderFiles(); else renderMap();
    fit();
    renderCrumbs();
    renderLens();
    renderPanel();
    renderBar();
    writeHash();
  }

  // ---------------------------------------------------------------- branch / PR overlay
  const ovClass = (id) => state.scancmp && state.scancmp.added_nodes.includes(id) ? " ov-changed" : !state.overlay ? "" : state.overlay.nodes.includes(id) ? " ov-changed" : state.overlay.blast.includes(id) ? " ov-blast" : "";
  function applyOverlayToDetail() {
    const ov = state.overlay;
    if (!ov || !state.detail) return;
    for (const f of state.detail.files || []) {
      f.change = ov.files[f.path] || f.change || null;
      const names = new Set(ov.functions[f.path] || []);
      for (const fn of f.funcs || []) if (names.has(fn.name)) fn.changed = true;
    }
  }
  function overlayBox() {
    const ov = state.overlay, files = Object.keys(ov.files), fns = Object.entries(ov.functions);
    return `<div class="ovbox"><b>${esc(ov.head)} vs ${esc(ov.base)}</b>${files.length} file${files.length === 1 ? "" : "s"} changed in ${ov.nodes.length} subsystem${ov.nodes.length === 1 ? "" : "s"}; ` +
      `${ov.blast.length} more depend on them (shaded).` +
      (fns.length ? `<div style="margin-top:6px">Changed functions ${confTag("approximate")}</div>` + fns.slice(0, 12).map(([p, n]) => `<div class="fn" title="${esc(p)}">${esc(p.split("/").pop())}: ${esc(n.join(", "))}</div>`).join("") + (fns.length > 12 ? `<div>+${fns.length - 12} more files</div>` : "") : "") + "</div>";
  }
  async function compareBranches(base, head) {
    const msg = $("#cmpmsg");
    msg.className = "cmpmsg"; msg.textContent = "Comparing…";
    try {
      state.overlay = await getJson(`/api/overlay?base=${encodeURIComponent(base)}&head=${encodeURIComponent(head)}`);
      msg.textContent = "";
      $("#cmpbtn").classList.add("on");
    } catch (e) {
      state.overlay = null; $("#cmpbtn").classList.remove("on");
      msg.className = "cmpmsg err"; msg.textContent = e.message;
    }
    applyOverlayToDetail();
    renderAll();
  }
  async function compareScan(name) {
    const msg = $("#cmpmsg");
    if (!name) { state.scancmp = null; msg.textContent = ""; renderAll(); return; }
    msg.className = "cmpmsg"; msg.textContent = "Comparing…";
    try {
      const r = await getJson(`/api/compare?snapshot=${encodeURIComponent(name)}${testsQuery(false)}`);
      r.addedKeys = new Set(r.added_edges.map((e) => e.a + "\u0000" + e.b));
      r.changedKeys = new Map(r.changed_edges.map((e) => [e.a + "\u0000" + e.b, e]));
      state.scancmp = r;
      const n = (k, w) => k.length ? `${k.length} ${w}${k.length > 1 ? "s" : ""}` : "";
      const grown = Object.entries(r.grown).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 3).map(([id, d]) => `${id} ${d > 0 ? "+" : ""}${d}`);
      const parts = [n(r.added_nodes, "new subsystem"), n(r.removed_nodes, "subsystem gone"), n(r.added_edges, "new link"), n(r.removed_edges, "link removed"),
        n(r.changed_edges, "link changed")].filter(Boolean);
      msg.textContent = `Since ${(r.since || "").slice(0, 16).replace("T", " ")}: ` + (parts.length || grown.length ? parts.join(", ") + (grown.length ? `${parts.length ? "; " : ""}files: ${grown.join(", ")}` : "") : "no structural change") + ".";
      if (r.removed_nodes.length) msg.title = "Gone: " + r.removed_nodes.join(", ");
    } catch (e) { state.scancmp = null; msg.className = "cmpmsg err"; msg.textContent = e.message; }
    renderAll();
  }
  async function setupScanCompare() {
    const sel = $("#snapsel");
    try {
      const { snapshots } = await getJson("/api/snapshots");
      const older = snapshots.filter((s) => s.older);
      if (!older.length) return;
      sel.innerHTML = '<option value="">Compare with an earlier scan…</option>' + older.map((s) => `<option value="${esc(s.name)}">${esc((s.scanned_at || s.name).slice(0, 16).replace("T", " "))}</option>`).join("");
      sel.hidden = false;
      sel.onchange = () => compareScan(sel.value);
    } catch (e) { /* export or old server: the picker simply stays hidden */ }
  }
  function setupCompare() {
    setupScanCompare();
    const form = $("#cmpform");
    $("#cmpbtn").onclick = async () => {
      form.hidden = !form.hidden;
      if (!form.hidden && !$("#branchlist").children.length) {
        try {
          const { branches } = await getJson("/api/branches");
          $("#branchlist").innerHTML = branches.map((b) => `<option value="${esc(b)}">`).join("");
          if (!$("#cmpbase").value) $("#cmpbase").value = branches.includes("main") ? "main" : branches.includes("master") ? "master" : "";
        } catch (e) { /* the free-text boxes still work */ }
      }
      if (!form.hidden) $("#cmphead").focus();
    };
    form.onsubmit = (ev) => { ev.preventDefault(); const b = $("#cmpbase").value.trim(), h = $("#cmphead").value.trim(); if (b && h) compareBranches(b, h); };
    $("#cmpclear").onclick = () => { state.overlay = null; $("#cmpbtn").classList.remove("on"); $("#cmpmsg").textContent = ""; renderAll(); if (state.selected) loadDetail(state.selected); };
  }

  // ---------------------------------------------------------------- list pages (Findings, Endpoints)
  const lp = { page: "map", filter: "all" };
  let pageRequest = 0;
  async function showPage(name) {
    const pages = ["map", "findings", "endpoints", "history", "security", "licenses", "git"];
    if (!pages.includes(name)) return;
    lp.page = name;
    // A slow response for a page the user has already left must not overwrite the page they are on.
    const request = ++pageRequest;
    const current = () => request === pageRequest && lp.page === name;
    const label = { map: "Map", findings: "Findings", endpoints: "Endpoints", history: "History", security: "Security", licenses: "Licenses", git: "Git activity" }[name];
    $("#crumbs").innerHTML = `<b>${esc(label)}</b>`;
    document.body.classList.toggle("listing", name !== "map");
    document.querySelectorAll("nav [data-page]").forEach((a) => a.classList.toggle("on", a.dataset.page === name));
    if (name === "map") { renderAll(); return; }
    const box = $("#listpage");
    box.innerHTML = '<div class="empty">Loading…</div>';
    try {
      if (name === "findings" || name === "endpoints") {
        const body = await getJson(name === "findings" ? "/api/findings" : "/api/endpoints");
        if (!current()) return;
        box.innerHTML = name === "findings" ? findingsPage(body.findings, body.total) : endpointsPage(body);
        wireList(box);
        return;
      }
      // History needs only its own feed; the other pages read the evidence summary.
      if (name === "history") { const history = await getJson("/api/history"); if (current()) box.innerHTML = historyPage(history); return; }
      const evidence = await getJson("/api/evidence");
      const findings = name === "security" ? await getJson("/api/findings") : null;
      if (!current()) return;
      if (name === "security") box.innerHTML = securityPage(evidence, findings);
      else if (name === "licenses") box.innerHTML = licensesPage(evidence);
      else if (name === "git") box.innerHTML = gitPage(evidence);
    } catch (e) { if (current()) box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  }
  const panelCard = (title, body) => `<section class="page-card"><h3>${esc(title)}</h3>${body}</section>`;
  const pageRows = (rows, empty) => rows.length ? `<div class="page-rows">${rows.join("")}</div>` : `<div class="empty">${esc(empty)}</div>`;
  const pageRow = (label, value) => `<div class="page-row"><span>${esc(label)}</span><b>${esc(value == null || value === "" ? "—" : value)}</b></div>`;
  const pageFindingRow = (f) => `<div class="page-row finding-row"><span class="tag ${f.severity === "critical" ? "r" : f.severity === "major" ? "a" : ""}">${esc(f.severity || f.kind || "finding")}</span><span class="finding-title">${esc(f.title || f.message || "Finding")}</span><span class="page-mono">${esc(f.path || f.reference || "")}${f.line ? ":" + esc(f.line) : ""}</span></div>`;
  function historyPage(history) {
    const chart = (id, title, key) => panelCard(title, `<svg id="${id}" class="history-chart" viewBox="0 0 720 360" role="img" aria-label="${esc(title)}"></svg><div class="page-row"><span>${history.length} retained scans</span><b>${esc(history.length ? String(history[history.length - 1][key] ?? "Not checked") : "No history")}</b></div>`);
    const rows = history.slice().reverse().map((h) => `<div class="page-row"><span>${esc((h.scanned_at || "").replace("T", " ").slice(0, 19))}</span><span>${esc(h.module_count)} modules · ${esc(h.secrets_findings)} secret findings · ${esc(h.vulnerability_findings == null ? "vulnerability check skipped" : h.vulnerability_findings + " vulnerabilities")}</span></div>`);
    const page = `<div class="lp"><h2>History</h2><div class="sub">Trends across retained scans. Skipped vulnerability checks remain distinct from zero findings.</div><div class="page-grid">${chart("history-modules", "Modules", "module_count")}${chart("history-secrets", "Secret findings", "secrets_findings")}${chart("history-vulns", "Vulnerabilities", "vulnerability_findings")}</div>${panelCard("Scans", pageRows(rows, "No previous scans are available."))}</div>`;
    requestAnimationFrame(() => { drawHistoryChart("history-modules", history, "module_count"); drawHistoryChart("history-secrets", history, "secrets_findings"); drawHistoryChart("history-vulns", history, "vulnerability_findings"); });
    return page;
  }
  function drawHistoryChart(id, history, key) {
    const svg = document.getElementById(id); if (!svg) return;
    // Positions come from the whole history, so a skipped check leaves a gap instead of moving later scans left.
    const values = history.map((h) => h[key]);
    const known = values.filter((v) => Number.isFinite(v));
    if (!known.length) { svg.innerHTML = '<text x="20" y="190" font-size="36" fill="#6b7280">No data available</text>'; return; }
    const max = Math.max(1, ...known), step = values.length > 1 ? 680 / (values.length - 1) : 0;
    const x = (i) => 20 + i * step, y = (v) => 320 - (v / max) * 260;
    const runs = [[]];
    values.forEach((v, i) => { if (Number.isFinite(v)) runs[runs.length - 1].push(`${x(i)},${y(v)}`); else runs.push([]); });
    svg.innerHTML = runs.filter((r) => r.length > 1).map((r) => `<polyline points="${r.join(" ")}" fill="none" stroke="#2f5cff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`).join("") + values.map((v, i) => Number.isFinite(v) ? `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="#2f5cff"><title>${esc(v)}</title></circle>` : "").join("");
  }
  // Checks are counted, never named: `tools_skipped` and `reason` in the evidence name the tools behind them.
  function securityPage(evidence, result) {
    const s = evidence.security || {}, vuln = s.vulnerabilities || {}, sa = s.static_analysis || {}, findings = result.findings || [], secret = s.secrets || {};
    const cards = [panelCard("Secrets", [pageRow("Current findings", `${secret.total_findings} total · ${secret.real_findings} actionable`), pageRow("History scan", `${secret.history_findings} findings${secret.history_scan_timed_out ? " · timed out" : ""}`), pageRow("Commits scanned", secret.history_scanned_commits ?? "Not reported")].join("")),
      panelCard("Dependency vulnerabilities", [pageRow("Status", !vuln.checked ? "Not checked" : vuln.note || (vuln.unreadable_manifest_dirs || []).length ? "Limited coverage" : "Checked"), pageRow("Findings", vuln.checked ? vuln.finding_count : vuln.reason || "Skipped"), vuln.note ? pageRow("Coverage note", vuln.note) : "", (vuln.unreadable_manifest_dirs || []).length ? pageRow("Unreadable manifest directories", vuln.unreadable_manifest_dirs.join(", ")) : ""].join("")),
      panelCard("Static analysis", [pageRow("Status", sa.checked ? "Checked" : "Not checked"), pageRow("Findings", sa.checked ? sa.finding_count : "Skipped"), pageRow("Checks run", String(sa.tools_run_count ?? (sa.tools_run || []).length)), pageRow("Checks skipped", String((sa.tools_skipped || []).length || "None"))].join(""))];
    return `<div class="lp"><h2>Security</h2><div class="sub">Security evidence and findings from the latest scan.</div><div class="page-grid">${cards.join("")}</div>${panelCard(`Findings (${result.total || findings.length})`, pageRows(findings.map(pageFindingRow), "No security findings."))}</div>`;
  }
  function licensesPage(evidence) {
    const licenses = (evidence.security || {}).licenses || {}, repo = licenses.repo_license || {};
    const rows = (licenses.findings || []).map((f) => `<div class="page-row finding-row"><span class="tag">${esc(f.category || f.status || "review")}</span><span class="finding-title">${esc(f.package || f.name || "Dependency")}${f.installed_version ? "@" + esc(f.installed_version) : ""}</span><span class="page-mono">${esc(f.license || f.declared_license || f.reason || "Unknown license")}</span></div>`);
    return `<div class="lp"><h2>Licenses</h2><div class="sub">Repository license and dependency license review from the latest scan.</div><div class="page-grid">${panelCard("Repository license", [pageRow("Status", repo.category || repo.status || "Unknown"), pageRow("Detected from", repo.detected_from || "Not detected")].join(""))}${panelCard("Dependency check", [pageRow("Status", licenses.checked ? "Checked" : "Not checked"), pageRow("Packages to review", licenses.checked ? licenses.finding_count : licenses.reason || "Skipped"), pageRow("Scan note", licenses.note || "—"), pageRow("Unreadable manifest directories", (licenses.unreadable_manifest_dirs || []).join(", ") || "None")].join(""))}</div>${panelCard(`Dependencies to review (${licenses.finding_count || 0})`, pageRows(rows, licenses.checked ? "No license concerns were reported." : "License check was skipped."))}</div>`;
  }
  function gitPage(evidence) {
    const git = evidence.git_activity || {}, cadence = git.commit_cadence || {}, branches = git.branches || [], owners = git.ownership || [];
    const branchRows = branches.map((b) => `<div class="page-row"><span class="finding-title">${esc(b.name)}</span><span>${esc(b.ahead_of_main ?? "—")} ahead of main</span><span>${esc(b.last_commit || b.last_commit_at || "")}</span></div>`);
    // Repository-level ownership: one row per contributor ({names, commit_count, percent}; the email is not shown).
    const ownerRows = owners.map((o) => `<div class="page-row"><span>${esc((o.names || []).join(", ") || "Unknown")}</span><span>${esc(o.commit_count ?? "")} commits</span><span>${o.percent == null ? "" : esc(Math.round(o.percent * 100)) + "%"}</span></div>`);
    const trend = (cadence.weekly_counts || []).map((n) => Number(n) || 0);
    const chartRows = trend.length ? trend.map((n) => `<span class="bar-item" title="${esc(n)} commits"><i style="height:${Math.max(4, Math.round(72 * n / Math.max(1, ...trend)))}px"></i></span>`).join("") : '<span class="empty">No cadence history.</span>';
    return `<div class="lp"><h2>Git activity</h2><div class="sub">Repository history, branch position, and file ownership.</div><div class="page-grid">${panelCard("Activity", [pageRow("Status", git.available ? "Available" : "No Git history"), pageRow("Commits", git.total_commits), pageRow("Cadence", cadence.trend || "Not available")].join(""))}${panelCard("Commits per week", `<div class="bar-chart">${chartRows}</div>`)}</div>${panelCard(`Branches (${branches.length})`, pageRows(branchRows, git.available ? "No branch details were recorded." : "Git history is unavailable."))}${panelCard(`Top contributors (${owners.length})`, pageRows(ownerRows, "No ownership data was recorded."))}</div>`;
  }
  const sevTag = (s) => `<span class="tag ${s === "critical" ? "r" : s === "major" ? "a" : ""}">${esc(s || "—")}</span>`;
  function findingsPage(items, total) {
    const kinds = ["all", "secret", "code", "dependency"].filter((k) => k === "all" || items.some((i) => i.kind === k));
    const rows = items.filter((i) => lp.filter === "all" || i.kind === lp.filter);
    return `<div class="lp"><h2>Findings</h2><div class="sub">${total || items.length} from the scan${total > items.length ? `, the first ${items.length} shown` : ""}. Click one to open it in the map.</div>` +
      `<div class="filters">${kinds.map((k) => `<button data-filter="${k}" class="${lp.filter === k ? "on" : ""}">${k === "all" ? "All" : k === "code" ? "Code" : k === "secret" ? "Secrets" : "Dependencies"}</button>`).join("")}</div>` +
      (rows.length ? rows.map((i) => `<div class="row" data-node="${esc(i.node || "")}" data-path="${esc(i.path || "")}" data-line="${i.line || ""}">${sevTag(i.severity)}<span class="t" title="${esc(i.title)}">${esc(i.title)}</span><span class="loc">${i.path ? esc(clip(i.path, 44)) + (i.line ? ":" + i.line : "") : esc(i.reference || "")}</span></div>`).join("")
        : '<div class="empty">Nothing found.</div>') + "</div>";
  }
  function endpointsPage(body) {
    if (!body.checked) return '<div class="lp"><h2>Endpoints</h2><div class="empty">Endpoint mapping was skipped in this scan, so none are known. Scan again without skipping it.</div></div>';
    return `<div class="lp"><h2>Endpoints</h2><div class="sub">${body.endpoints.length} routes found. Click one to open its file.</div>` +
      (body.endpoints.length ? body.endpoints.map((e) => `<div class="row" data-node="${esc(e.node || "")}" data-path="${esc(e.file)}" data-line="${e.line || ""}"><span class="tag">${esc(e.method)}</span><span class="t">${esc(e.path)} <span class="loc">${e.handler ? esc(e.handler) : confTag("unresolved")}</span></span><span class="loc">${esc(clip(e.file, 44))}${e.line ? ":" + e.line : ""}</span></div>`).join("")
        : '<div class="empty">No routes found.</div>') + "</div>";
  }
  function wireList(box) {
    box.querySelectorAll("[data-filter]").forEach((b) => { b.onclick = () => { lp.filter = b.dataset.filter; showPage(lp.page); }; });
    box.querySelectorAll(".row").forEach((r) => {
      r.onclick = async () => {
        if (!r.dataset.node) return;
        await showPage("map");
        restoreFromHash({ n: r.dataset.node, f: r.dataset.path || null, line: r.dataset.line ? Number(r.dataset.line) : null });
      };
    });
  }
  document.querySelectorAll("nav [data-page]").forEach((a) => { a.onclick = (ev) => { ev.preventDefault(); showPage(a.dataset.page); }; });

  // ---------------------------------------------------------------- shareable view (#n=&f=&fn=&lens=&dir=)
  const HASH_LENSES = ["risk", "hot", "dead", "endpoints", "changed"];
  function writeHash() {
    const f = currentFile();
    const fn = f && state.line != null ? (f.funcs.find((x) => x.l0 === state.line) || {}).name : null;
    const parts = [["n", state.selected], ["f", state.file], ["fn", fn], ["lens", state.lens],
      ["dir", state.mode === "breaks" ? "" : state.mode]]
      .filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`);
    const next = parts.length ? "#" + parts.join("&") : "";
    if (next !== location.hash) history.replaceState(null, "", location.pathname + location.search + next);
  }
  function readHash() {
    const out = {};
    new URLSearchParams(location.hash.replace(/^#/, "")).forEach((v, k) => { if (v && ["n", "f", "fn", "lens", "dir"].includes(k)) out[k] = v; });
    if (!HASH_LENSES.includes(out.lens)) delete out.lens;
    if (!["breaks", "depends_on"].includes(out.dir)) delete out.dir;
    return out;
  }
  async function restoreFromHash(h) {
    if (!h.n || !nodeById(h.n)) return;
    if (h.f) drill(h.n); else select(h.n);
    if (!h.f) return;
    for (let i = 0; i < 60 && !(state.detail && state.detail.files); i++) {
      await new Promise((r) => setTimeout(r, 50));
    }
    const f = state.detail && state.detail.files.find((x) => x.path === h.f);
    if (!f) return;
    const fn = h.fn && f.funcs.find((x) => x.name === h.fn);
    openFile(f.path, fn ? fn.l0 : (h.line || null));
  }

  // ---------------------------------------------------------------- data loading
  async function getJson(url) {
    if (window.__SNAPSHOT__) { // an exported copy: answers are embedded, there is no server
      const hit = window.__SNAPSHOT__[url];
      if (hit === undefined && url.startsWith("/api/source") && window.__SNAPSHOT__.__meta__ && window.__SNAPSHOT__.__meta__.source === false)
        throw new Error("This copy was exported without code so it is safe to share. Run the live dashboard to read source.");
      if (hit === undefined) throw new Error("Not included in this exported copy. Run the live dashboard for the full view.");
      return hit;
    }
    let r;
    try { r = await fetch(url); } catch (e) { throw new Error("request failed"); } // Safari says "Load failed", Chrome "Failed to fetch"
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
      const detail = await getJson(`/api/node?id=${encodeURIComponent(id)}${testsQuery(false)}${state.lens === "changed" ? "&changes=1" : ""}`);
      if (seq !== detailSeq) return;
      state.detail = detail;
      applyOverlayToDetail();
    } catch (e) {
      if (seq !== detailSeq) return;
      state.detail = null;
    }
    renderAll();
  }

  async function loadFileImpact(path) {
    const seq = ++fileImpactSeq;
    state.fileImpact = null;
    try {
      const [breaks, depends] = await Promise.all(["breaks", "depends_on"].map((dir) =>
        getJson(`/api/impact?kind=file&id=${encodeURIComponent(path)}&dir=${dir}`)));
      if (seq !== fileImpactSeq) return;
      state.fileImpact = { path, breaks, depends_on: depends };
    } catch (e) {
      if (seq !== fileImpactSeq) return;
      state.fileImpact = { path, error: e.message };
    }
    renderPanel();
  }

  async function loadFnImpact(name, file) {
    const seq = ++fnImpactSeq;
    state.fnImpact = null;
    try {
      const result = await getJson(`/api/impact?kind=function&id=${encodeURIComponent(name)}&dir=breaks${file ? "&file=" + encodeURIComponent(file) : ""}`);
      if (seq !== fnImpactSeq) return;
      state.fnImpact = { name, result };
    } catch (e) {
      if (seq !== fnImpactSeq) return;
      state.fnImpact = { name, error: e.message };
    }
    renderPanel();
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
    if (document.body.classList.contains("collapsed")) setPanel(false); // the file's details live in the panel
    state.file = path; state.fn = null; state.line = line || null;
    state.fnImpact = null;
    renderAll();
    loadSource(path);
    loadFileImpact(path);
    const f = currentFile(), at = f && line != null ? f.funcs.findIndex((x) => x.l0 === line) : -1;
    if (at >= 0) loadFnImpact(f.funcs[at].name, f.path);
  }

  function backToMap() {
    state.view = "map"; state.file = null; state.fn = null; state.line = null; state.source = null;
    renderAll();
  }

  // ---------------------------------------------------------------- search
  const KIND_LABEL = { subsystem: "Subsystem", file: "File", function: "Function", endpoint: "Endpoint", http_client: "HTTP client" };
  let searchSeq = 0, searchTimer = null, hits = [], active = 0;

  function jumpTo(hit) {
    closeResults();
    $("#q").blur();
    if (state.view === "files") backToMap();
    if (hit.kind === "subsystem") { select(hit.subsystem); return; }
    select(hit.subsystem);
    state.view = "files";
    openFile(hit.path, hit.line || null);
  }

  function closeResults() { $("#results").hidden = true; }

  function renderResults(query) {
    const box = $("#results");
    box.hidden = false;
    if (!hits.length) { box.innerHTML = `<div class="empty">No match for “${esc(query)}”.</div>`; return; }
    box.innerHTML = hits.map((h, i) =>
      `<div class="res${i === active ? " on" : ""}" data-i="${i}"><span class="k">${KIND_LABEL[h.kind]}</span><span class="l">${esc(h.label)}</span><span class="d" title="${esc(h.detail)}">${esc(h.detail)}</span></div>`).join("");
    box.querySelectorAll(".res").forEach((row) => {
      row.onmousedown = (e) => { e.preventDefault(); jumpTo(hits[+row.dataset.i]); };
    });
  }

  async function runSearch() {
    const input = $("#q"), query = input.value.trim(), seq = ++searchSeq;
    if (!query) { hits = []; closeResults(); return; }
    try {
      const body = await getJson(`/api/search?q=${encodeURIComponent(query)}${testsQuery(false)}`);
      if (seq !== searchSeq) return; // a newer keystroke superseded this one
      hits = body.results; active = 0;
      renderResults(query);
    } catch (e) {
      if (seq === searchSeq) { hits = []; $("#results").hidden = false; $("#results").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
    }
  }

  function setupSearch() {
    const input = $("#q");
    input.oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 120); };
    input.onfocus = () => { if (input.value.trim()) runSearch(); };
    input.onblur = () => setTimeout(closeResults, 100);
    input.onkeydown = (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        if (!hits.length) return;
        e.preventDefault();
        active = (active + (e.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length;
        renderResults(input.value.trim());
        const row = $("#results").querySelector(".res.on");
        if (row) row.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter" && hits[active]) {
        e.preventDefault();
        jumpTo(hits[active]);
      } else if (e.key === "Escape") {
        e.stopPropagation();
        input.value = ""; hits = []; closeResults(); input.blur();
      }
    };
  }

  async function load() {
    const stage = $("#stage");
    let data;
    try {
      data = await getJson("/api/map?lens=" + encodeURIComponent(state.lens) + testsQuery(false));
    } catch (e) {
      state.data = null;
      stage.style.width = stage.style.height = "auto";
      stage.innerHTML = `<div class="msg">${esc(e.message === "request failed" ? "Could not reach the dashboard server. It may have stopped: start `aletheore dashboard` again, then reload this page." : e.message)}</div>`;
      renderPanel();
      renderBar();
      return;
    }
    state.data = data;
    if (state.selected && !nodeById(state.selected)) {
      state.selected = null; state.view = "map"; state.file = null; state.detail = null; state.impact = null;
    }
    $("#scan").textContent = data.scanned_at ? (window.__SNAPSHOT__ ? "exported copy of the scan of " : "scanned ") + String(data.scanned_at).slice(0, 16).replace("T", " ") : "";
    renderAll();
    if (state.selected) {
      loadImpact(state.selected);
      loadDetail(state.selected);
      if (state.file) loadSource(state.file);
    }
  }

  function watchForRescans() {
    if (typeof EventSource === "undefined" || window.__SNAPSHOT__) return;
    const source = new EventSource("/events");
    source.addEventListener("refresh", () => { load(); if (lp.page !== "map") showPage(lp.page); });
  }

  $("#bar").querySelectorAll("button").forEach((b) => {
    b.onclick = () => { state.mode = b.dataset.mode; renderAll(); };
  });
  $("#tog").onclick = () => setPanel(!document.body.classList.contains("collapsed"));
  document.addEventListener("keydown", (e) => {
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === "/") { e.preventDefault(); $("#q").focus(); return; }
    if (e.key === "]") setPanel(!document.body.classList.contains("collapsed"));
    if (e.key === "Escape") {
      if (state.file) { state.file = null; state.fn = null; state.line = null; state.source = null; renderAll(); }
      else if (state.view === "files") backToMap();
      else if (state.selected) select(null);
    }
  });
  const testsBox = $("#tests");
  window.addEventListener("resize", fit);
  setupZoomPan();
  // The panel animates its width, so measure when the map area actually changes size, not when the toggle is clicked.
  if (window.ResizeObserver) new ResizeObserver(fit).observe($("#main"));
  setupSearch();
  document.querySelectorAll("#lens button").forEach((b) => {
    b.onclick = async () => {
      state.lens = b.dataset.lens; store.set("map.lens", state.lens);
      await load();
      if (state.selected) loadDetail(state.selected); // file cards carry the change marks only for this lens
    };
  });
  testsBox.checked = state.showTests;
  testsBox.onchange = () => { state.showTests = testsBox.checked; store.set("map.tests", state.showTests ? "1" : "0"); load(); };
  setPanel(store.get("map.panel") === "collapsed");

  window.MapApp = { select, drill, openFile, reload: load, state };
  setupCompare();
  if (window.__SNAPSHOT__) {
    // An exported copy is a fixed set of answers: no git to compare, nothing to rescan, and the views that need live
    // answers (changes since the last scan, tests and benchmarks) are not in it, so they are not offered.
    $("#cmpbtn").hidden = true;
    const changedLens = document.querySelector('#lens button[data-lens="changed"]');
    if (changedLens) changedLens.hidden = true;
    testsBox.parentElement.hidden = true;
  }
  const startHash = readHash();
  if (startHash.lens) { state.lens = startHash.lens; store.set("map.lens", state.lens); }
  if (startHash.dir) state.mode = startHash.dir;
  load().then(() => restoreFromHash(startHash));
  watchForRescans();
})();
