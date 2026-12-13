"use strict";
// Architecture map front end. No build step, no external requests. Everything that came from the scan (paths, names)
// goes through esc() before it is placed in markup.
(function () {
  const CARD_W = 236, CARD_H = 108, GAP_X = 110, GAP_Y = 30;
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode: state just isn't remembered */ } },
  };

  const state = { data: null, selected: null, mode: "breaks", impact: null, showTests: store.get("map.tests") === "1" };
  let impactSeq = 0;

  function setPanel(collapsed) {
    document.body.classList.toggle("collapsed", collapsed);
    const tog = $("#tog");
    tog.textContent = collapsed ? "‹" : "›";
    tog.title = collapsed ? "Show panel ( ] )" : "Collapse panel ( ] )";
    store.set("map.panel", collapsed ? "collapsed" : "open");
  }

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
    });
  }

  function renderPanel() {
    const side = $("#side"), data = state.data;
    if (!data) { side.innerHTML = ""; return; }
    const node = state.selected && data.nodes.find((n) => n.id === state.selected);
    if (!node) {
      const t = data.totals;
      side.innerHTML = `<h2>Architecture summary</h2><div class="sub">${data.nodes.length} subsystems</div>` +
        `<div class="stats"><div class="stat"><b>${t.files}</b><span>files</span></div>` +
        `<div class="stat"><b>${data.nodes.length}</b><span>subsystems</span></div>` +
        `<div class="stat"><b style="color:${t.secrets ? "var(--red)" : "inherit"}">${t.secrets}</b><span>secrets</span></div>` +
        `<div class="stat"><b>${t.endpoints}</b><span>endpoints</span></div></div>` +
        (t.hidden ? `<div class="empty">${t.hidden} test and benchmark files are hidden. Tick "Show tests &amp; benchmarks" at the top to include them.</div>` : "") +
        '<div class="empty">Select a subsystem to see its evidence and neighbours.</div>';
      return;
    }
    const hops = (d) => (d === 1 ? "direct" : d + " hops");
    const list = (result) => {
      if (!result) return '<div class="empty" style="padding:4px 8px">Loading…</div>';
      return result.nodes.length
        ? result.nodes.map((id) => `<div class="row" data-id="${esc(id)}"><span class="n">${esc(id)}</span><span class="tag">${hops(result.distance[id])}</span></div>`).join("")
        : '<div class="empty" style="padding:4px 8px">Nothing</div>';
    };
    const imp = state.impact;
    side.innerHTML = `<h2>${esc(node.name)}</h2><div class="sub">${esc(node.path)}</div>` +
      `<div class="stats"><div class="stat"><b>${node.files}</b><span>files</span></div><div class="stat"><b>${node.funcs}</b><span>functions</span></div>` +
      `<div class="stat"><b style="color:${node.secrets ? "var(--red)" : "inherit"}">${node.secrets}</b><span>secrets</span></div>` +
      `<div class="stat"><b>${node.churn}</b><span>churn</span></div></div>` +
      `<h4>Affected if this changes${imp ? " (" + imp.breaks.nodes.length + ")" : ""}</h4>${list(imp && imp.breaks)}` +
      `<h4>Depends on${imp ? " (" + imp.depends_on.nodes.length + ")" : ""}</h4>${list(imp && imp.depends_on)}` +
      '<div class="note">Import-based, so exact at subsystem level.</div>';
    side.querySelectorAll(".row").forEach((row) => { row.onclick = () => select(row.dataset.id); });
  }

  function renderBar() {
    const bar = $("#bar"), result = state.impact && state.impact[state.mode];
    if (!state.selected || !state.data) { bar.style.display = "none"; return; }
    const node = state.data.nodes.find((n) => n.id === state.selected);
    bar.style.display = "flex";
    $("#bsel").textContent = node ? node.name : "";
    bar.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.mode === state.mode));
    $("#bcnt").innerHTML = result
      ? `<span class="cnt">${result.nodes.length}</span> subsystem${result.nodes.length === 1 ? "" : "s"} ${state.mode === "breaks" ? "affected" : "depended on"}`
      : "";
  }

  async function loadImpact(id) {
    const seq = ++impactSeq;
    const suffix = state.showTests ? "&tests=1" : "";
    try {
      const [breaks, depends] = await Promise.all(["breaks", "depends_on"].map(async (dir) => {
        const r = await fetch(`/api/impact?id=${encodeURIComponent(id)}&dir=${dir}${suffix}`);
        if (!r.ok) throw new Error("impact unavailable");
        return r.json();
      }));
      if (seq !== impactSeq) return; // a newer selection superseded this one
      state.impact = { breaks, depends_on: depends };
    } catch (e) {
      if (seq !== impactSeq) return;
      state.impact = null;
    }
    renderMap();
    renderPanel();
    renderBar();
  }

  function select(id) {
    state.selected = id;
    state.impact = null;
    impactSeq++;
    renderMap();
    renderPanel();
    renderBar();
    if (id) loadImpact(id);
  }

  async function load() {
    const stage = $("#stage");
    let response;
    try {
      response = await fetch("/api/map" + (state.showTests ? "?tests=1" : ""));
    } catch (e) {
      stage.innerHTML = '<div class="msg">Could not reach the dashboard server.</div>';
      return;
    }
    if (!response.ok) {
      let message = "The scan could not be read.";
      try { message = (await response.json()).error || message; } catch (e) { /* keep the generic message */ }
      state.data = null;
      stage.style.width = stage.style.height = "auto";
      stage.innerHTML = `<div class="msg">${esc(message)}</div>`;
      renderPanel();
      return;
    }
    state.data = await response.json();
    if (state.selected && !state.data.nodes.some((n) => n.id === state.selected)) state.selected = null;
    $("#scan").textContent = state.data.scanned_at ? "scanned " + String(state.data.scanned_at).slice(0, 16).replace("T", " ") : "";
    $("#hint").textContent = "Left to right: what depends on what. Click a subsystem to see its neighbours.";
    renderMap();
    renderPanel();
    renderBar();
    if (state.selected) loadImpact(state.selected);
  }

  function watchForRescans() {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource("/events");
    source.addEventListener("refresh", () => { load(); });
  }

  $("#bar").querySelectorAll("button").forEach((b) => {
    b.onclick = () => { state.mode = b.dataset.mode; renderMap(); renderBar(); };
  });
  $("#tog").onclick = () => setPanel(!document.body.classList.contains("collapsed"));
  document.addEventListener("keydown", (e) => {
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === "]") setPanel(!document.body.classList.contains("collapsed"));
    if (e.key === "Escape" && state.selected) select(null);
  });
  const testsBox = $("#tests");
  testsBox.checked = state.showTests;
  testsBox.onchange = () => { state.showTests = testsBox.checked; store.set("map.tests", state.showTests ? "1" : "0"); load(); };
  setPanel(store.get("map.panel") === "collapsed");

  window.MapApp = { select, reload: load, state };
  load();
  watchForRescans();
})();
