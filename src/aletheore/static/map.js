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

  const state = { data: null, selected: null, showTests: store.get("map.tests") === "1" };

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

  function drawEdge(e, byId) {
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
    const width = Math.min(1 + e.n / 18, 3);
    return `<path d="${d}" fill="none" stroke="#aeb5c2" stroke-width="${width}" opacity=".8"${dashed}/>` +
      `<text class="elab" x="${(x1 + x2) / 2}" y="${(y1 + y2) / 2 - 4}" text-anchor="middle">${e.n} imports</text>`;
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
    let html = '<svg width="100%" height="100%">' + data.edges.map((e) => drawEdge(e, byId)).join("") + "</svg>";
    data.nodes.forEach((n) => {
      const p = position(n);
      html += `<div class="card${state.selected === n.id ? " sel" : ""}" style="left:${p.x}px;top:${p.y}px" data-id="${esc(n.id)}">` +
        `<span class="bar"></span><div class="t">${esc(n.name)}<small>${n.files} files</small></div>` +
        `<div class="p">${esc(n.path)}</div><div class="b">${badges(n)}</div></div>`;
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
    const importers = data.edges.filter((e) => e.b === node.id).map((e) => ({ id: e.a, n: e.n }));
    const imports = data.edges.filter((e) => e.a === node.id).map((e) => ({ id: e.b, n: e.n }));
    const list = (items) => items.length
      ? items.map((i) => `<div class="row" data-id="${esc(i.id)}"><span class="n">${esc(i.id)}</span><span class="tag">${i.n}</span></div>`).join("")
      : '<div class="empty" style="padding:4px 8px">None</div>';
    side.innerHTML = `<h2>${esc(node.name)}</h2><div class="sub">${esc(node.path)}</div>` +
      `<div class="stats"><div class="stat"><b>${node.files}</b><span>files</span></div><div class="stat"><b>${node.funcs}</b><span>functions</span></div>` +
      `<div class="stat"><b style="color:${node.secrets ? "var(--red)" : "inherit"}">${node.secrets}</b><span>secrets</span></div>` +
      `<div class="stat"><b>${node.churn}</b><span>churn</span></div></div>` +
      `<h4>Imported by</h4>${list(importers)}<h4>Imports</h4>${list(imports)}`;
    side.querySelectorAll(".row").forEach((row) => { row.onclick = () => select(row.dataset.id); });
  }

  function select(id) {
    state.selected = id;
    renderMap();
    renderPanel();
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
  }

  function watchForRescans() {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource("/events");
    source.addEventListener("refresh", () => { load(); });
  }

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
