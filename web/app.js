"use strict";
const $ = (s) => document.querySelector(s);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const LABEL = 74;
const rowHeight = () => (state.rows.length <= 40 ? 14 : 6);   // taller when filtered
const state = { mode: "state", kind: "all", sort: "start", dir: 1, rows: [], focus: null };
let summary, incidents, sleeping, traffic, cells, sleepById = {}, incByCell = {};

async function get(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error(path + " returned " + res.status);
  return res.json();
}

const timeAt = (slot) =>
  new Date((summary.start_epoch + slot * 300) * 1000).toISOString().slice(5, 16).replace("T", " ");
const size = (b) => b >= 1e9 ? (b / 1e9).toFixed(2) + " GB" : (b / 1e6).toFixed(1) + " MB";
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function setupCanvas(canvas, height) {
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  canvas.style.height = height + "px";
  const g = canvas.getContext("2d");
  g.scale(ratio, ratio);
  return { g, width, height };
}

function tip(event, text) {
  const el = $("#tip");
  el.hidden = !text;
  if (!text) return;
  // a tooltip must live inside an open dialog to be drawn above it
  ($("#detail").open ? $("#detail") : document.body).appendChild(el);
  el.textContent = text;
  el.style.left = Math.min(event.clientX + 12, innerWidth - 230) + "px";
  el.style.top = event.clientY + 12 + "px";
}

function range() {
  const n = summary.slots, zoom = $("#zoom").value;
  if (zoom === "day1") return [0, Math.min(288, n)];
  if (zoom === "day2") return [Math.max(0, n - 288), n];
  return [0, n];
}

function renderTiles() {
  const q = summary.data_quality;
  const tiles = [
    [summary.total_gb.toLocaleString() + " GB", "Traffic carried", ""],
    [summary.incidents_unplanned, "Unplanned incidents", "bad"],
    [summary.incidents_planned, "Planned incidents", ""],
    [summary.sleeping_count, "Sleeping suspects", "warn"],
    [summary.cell_count, "Cells reporting", ""],
    [q.duplicates.toLocaleString(), "Duplicate rows removed", ""],
    [summary.missing_readings.toLocaleString(), "Missing readings", ""],
    [summary.rows_per_second.toLocaleString(), `Rows/s (${summary.workers} workers)`, ""],
  ];
  $("#tiles").innerHTML = tiles.map(([v, label, cls]) =>
    `<div class="tile ${cls}"><b>${v}</b><span>${label}</span></div>`).join("");
  $("#window").textContent =
    `${summary.first_interval} to ${summary.last_interval} UTC. ${q.rows.toLocaleString()} rows read.` +
    (summary.warnings.length ? " Warning: " + summary.warnings.join(" ") : "");
}

function drawTraffic() {
  const { g, width } = setupCanvas($("#traffic"), 190);
  const n = traffic.bytes.length, top = 150, x = (i) => LABEL + (i / n) * (width - LABEL);
  const max = Math.max(1, ...traffic.bytes), maxDown = Math.max(1, ...traffic.down_cells);
  g.fillStyle = css("--muted");
  g.font = "11px system-ui";
  g.fillText(size(max), 0, 12);
  g.fillText("0", 0, top);
  g.fillText("cells down", 0, 172);
  g.beginPath();
  traffic.bytes.forEach((v, i) => g.lineTo(x(i), top - (v / max) * (top - 8)));
  g.strokeStyle = css("--accent");
  g.lineWidth = 1.5;
  g.stroke();
  g.fillStyle = css("--down");
  traffic.down_cells.forEach((v, i) => {
    if (v) g.fillRect(x(i), 188 - (v / maxDown) * 30, Math.max(1, (width - LABEL) / n), (v / maxDown) * 30);
  });
}

function filterRows() {
  const vendor = $("#vendor").value, text = $("#search").value.trim().toUpperCase(), only = $("#only").value;
  state.rows = cells.filter((c) =>
    (!vendor || c.vendor === vendor) &&
    (!text || c.cell.toUpperCase().includes(text)) &&
    (only !== "incident" || incByCell[c.cell]) &&
    (only !== "sleeping" || sleepById[c.cell]));
  drawMap();
}

function drawMap() {
  const canvas = $("#map");
  const ROW = rowHeight();
  const height = Math.max(40, state.rows.length * ROW + 18);
  const { g, width } = setupCanvas(canvas, height);
  const [a, b] = range(), w = (width - LABEL) / (b - a);
  const colors = { 0: css("--gap"), 1: css("--up"), 2: css("--down"), 3: css("--off") };
  const planned = css("--planned"), sleep = css("--sleep");
  const peak = Math.max(1, ...cells.flatMap((c) => [percentile(c.volume, 0.95)]));
  g.font = "10px system-ui";

  state.rows.forEach((c, r) => {
    const y = 16 + r * ROW;
    for (let i = a; i < b; i++) {
      const st = c.state[i];
      let color = colors[st];
      if (state.mode === "volume" && st === "1") {
        const level = Math.min(1, Math.sqrt((c.volume[i] || 0) / peak));
        color = `hsl(190 70% ${8 + level * 62}%)`;
      }
      g.fillStyle = color;
      g.fillRect(LABEL + (i - a) * w, y, w + 0.6, ROW - 1);
    }
    const mark = (from, to, color) => {
      const s = Math.max(from, a), e = Math.min(to, b);
      if (e > s) { g.fillStyle = color; g.fillRect(LABEL + (s - a) * w, y, (e - s) * w, ROW - 1); }
    };
    (incByCell[c.cell] || []).filter((i) => i.planned).forEach((i) => mark(i.start_slot, i.end_slot, planned));
    const s = sleepById[c.cell];
    if (s) mark(s.start_slot, s.end_slot, sleep);
    if (r === 0 || c.site !== state.rows[r - 1].site) {
      g.fillStyle = css("--muted");
      g.fillText(c.site, 0, y + 9);
    }
  });

  g.fillStyle = css("--muted");
  const step = b - a > 300 ? 72 : 36;
  for (let i = a; i < b; i += step) g.fillText(timeAt(i), LABEL + (i - a) * w, 10);
  if (!state.rows.length) g.fillText("No cells match these filters.", LABEL, 30);
  if (state.focus) {
    g.strokeStyle = "#fff";
    g.strokeRect(LABEL + (state.focus.start_slot - a) * w - 2, 16, (state.focus.end_slot - state.focus.start_slot) * w + 4, height - 18);
  }
  $("#legend").innerHTML = (state.mode === "state"
    ? [["--up", "Up"]] : [["--accent", "Brighter = more traffic"]])
    .concat([["--down", "Down"], ["--planned", "Planned incident"], ["--sleep", "Sleeping suspect"], ["--gap", "Missing row"], ["--off", "Decommissioned"]])
    .map(([v, t]) => `<span><i style="background:var(${v})"></i>${t}</span>`).join("");
}

function percentile(values, p) {
  const sorted = values.filter((v) => v !== null).sort((x, y) => x - y);
  return sorted.length ? sorted[Math.floor(p * (sorted.length - 1))] : 0;
}

function mapHit(event) {
  const box = $("#map").getBoundingClientRect();
  const [a, b] = range();
  const x = event.clientX - box.left, y = event.clientY - box.top - 16;
  const cell = state.rows[Math.floor(y / rowHeight())];
  const slot = a + Math.floor(((x - LABEL) / (box.width - LABEL)) * (b - a));
  return { cell: y >= 0 ? cell : null, slot: x >= LABEL && slot < b ? slot : null };
}

function renderIncidents() {
  const rows = incidents
    .filter((i) => state.kind === "all" || i.planned === (state.kind === "planned"))
    .map((i) => ({ ...i, ncells: i.cells.length }))
    .sort((a, b) => (a[state.sort] > b[state.sort] ? 1 : a[state.sort] < b[state.sort] ? -1 : 0) * state.dir);
  $("#incidents").innerHTML = rows.map((i) => `<tr data-id="${i.id}">
      <td>${esc(i.site)}</td><td>${i.start.slice(5, 16).replace("T", " ")}</td>
      <td>${i.end.slice(5, 16).replace("T", " ")}</td><td>${i.minutes}</td>
      <td>${esc(i.cells.join(", "))}</td>
      <td><span class="tag ${i.planned ? "planned" : ""}">${i.planned ? "Planned" : "Unplanned"}</span></td>
    </tr>`).join("") || `<tr><td colspan="6">No incidents.</td></tr>`;
}

function lines(canvas, height, list, shade) {
  const { g, width } = setupCanvas(canvas, height);
  const n = list[0].values.length, x = (i) => (i / n) * width;
  const max = Math.max(1, ...list.flatMap((l) => l.values.map((v) => v || 0)));
  (shade || []).forEach(([from, to, color]) => {
    g.fillStyle = color;
    g.globalAlpha = 0.25;
    g.fillRect(x(from), 0, x(to) - x(from), height);
    g.globalAlpha = 1;
  });
  list.forEach((l) => {
    g.beginPath();
    g.setLineDash(l.dash ? [4, 3] : []);
    g.strokeStyle = l.color;
    let pen = false;
    l.values.forEach((v, i) => {
      if (v === null) { pen = false; return; }
      g[pen ? "lineTo" : "moveTo"](x(i), height - 4 - (v / max) * (height - 18));
      pen = true;
    });
    g.stroke();
  });
  g.setLineDash([]);
  g.fillStyle = css("--muted");
  g.font = "10px system-ui";
  g.fillText(size(max), 2, 10);
}

const dayBefore = (volume) => volume.map((_, i) => (i >= 288 ? volume[i - 288] : null));
const series = (volume) => [
  { values: dayBefore(volume), color: css("--muted"), dash: true },
  { values: volume, color: css("--accent") },
];

function renderSuspects() {
  $("#suspects").innerHTML = sleeping.map((s) => `<div class="card" data-cell="${esc(s.cell)}">
      <h3>${esc(s.cell)} ${s.still_quiet ? "· still quiet" : "· recovered"}</h3>
      <p>Quiet ${s.start.slice(5, 16).replace("T", " ")} to ${s.end.slice(5, 16).replace("T", " ")} UTC
      (${s.quiet_intervals} readings). Carried ${size(s.carried_bytes)}; normally ${size(s.expected_bytes)}.
      ${s.users === null ? "" : `<br>Connected users ${s.users}; same time a day earlier ${s.users_day_before}.`}</p>
      <canvas height="80"></canvas></div>`).join("") || "<p>No suspects found.</p>";
  document.querySelectorAll(".card").forEach((card, k) => {
    const s = sleeping[k], c = cells.find((x) => x.cell === s.cell);
    lines(card.querySelector("canvas"), 80, series(c.volume), [[s.start_slot, s.end_slot, css("--sleep")]]);
  });
}

function openCell(id) {
  const c = cells.find((x) => x.cell === id), s = sleepById[id];
  $("#d-title").textContent = `Cell ${c.cell}`;
  $("#d-meta").textContent = [
    `Site ${c.site}`, c.vendor, c.status, `${size(c.bytes)} carried`,
    c.prb_avg === null ? "" : `PRB average ${c.prb_avg}%`,
    `${(incByCell[id] || []).length} incident(s)`,
  ].filter(Boolean).join(" · ");
  $("#detail").showModal();
  const shade = [...c.state].map((v, i) => (v === "2" ? [i, i + 1, css("--down")] : null)).filter(Boolean);
  if (s) shade.push([s.start_slot, s.end_slot, css("--sleep")]);
  lines($("#d-chart"), 220, series(c.volume), shade);
  $("#d-chart").onmousemove = (e) => {
    const i = Math.min(summary.slots - 1, Math.floor((e.offsetX / $("#d-chart").clientWidth) * summary.slots));
    const v = c.volume[i];
    tip(e, `${timeAt(i)} UTC\n${v === null ? "missing" : size(v)}` +
      (i >= 288 && c.volume[i - 288] !== null ? `\nday before: ${size(c.volume[i - 288])}` : ""));
  };
  $("#d-chart").onmouseleave = () => tip(null, "");
}

function bind() {
  const seg = (id, key, attr, after) => $(id).addEventListener("click", (e) => {
    if (!e.target.dataset[attr]) return;
    $(id).querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === e.target));
    state[key] = e.target.dataset[attr];
    after();
  });
  seg("#mode", "mode", "mode", drawMap);
  seg("#kind", "kind", "kind", renderIncidents);
  ["#vendor", "#only", "#search"].forEach((s) => $(s).addEventListener("input", filterRows));
  $("#zoom").addEventListener("input", drawMap);
  $("#map").addEventListener("mousemove", (e) => {
    const { cell, slot } = mapHit(e);
    if (!cell || slot === null) return tip(e, "");
    const v = cell.volume[slot];
    const what = cell.state[slot] === "3" ? "decommissioned" : cell.state[slot] === "0" ? "missing row" : cell.state[slot] === "2" ? "DOWN" : size(v);
    tip(e, `${cell.cell} ${cell.vendor}\n${timeAt(slot)} UTC\n${what}`);
  });
  $("#map").addEventListener("mouseleave", (e) => tip(e, ""));
  $("#map").addEventListener("click", (e) => { const { cell } = mapHit(e); if (cell) openCell(cell.cell); });
  $("#traffic").addEventListener("mousemove", (e) => {
    const w = $("#traffic").clientWidth - LABEL;
    const i = Math.floor(((e.offsetX - LABEL) / w) * summary.slots);
    if (i < 0 || i >= summary.slots) return tip(e, "");
    tip(e, `${timeAt(i)} UTC\n${size(traffic.bytes[i])}\n${traffic.down_cells[i]} cells down`);
  });
  $("#traffic").addEventListener("mouseleave", (e) => tip(e, ""));
  document.querySelectorAll("th").forEach((th) => th.addEventListener("click", () => {
    state.dir = state.sort === th.dataset.sort ? -state.dir : 1;
    state.sort = th.dataset.sort;
    renderIncidents();
  }));
  $("#incidents").addEventListener("click", (e) => {
    const row = e.target.closest("tr[data-id]");
    if (!row) return;
    state.focus = incidents.find((i) => i.id === Number(row.dataset.id));
    $("#search").value = state.focus.site;
    $("#vendor").value = "";
    $("#only").value = "";
    $("#zoom").value = "all";
    filterRows();
    $("#map").closest(".panel").scrollIntoView({ behavior: "smooth" });
  });
  $("#search").addEventListener("input", () => { state.focus = null; drawMap(); });
  $("#suspects").addEventListener("click", (e) => {
    const card = e.target.closest(".card");
    if (card) openCell(card.dataset.cell);
  });
  $("#d-close").addEventListener("click", () => $("#detail").close());
  $("#detail").addEventListener("close", () => tip(null, ""));
  addEventListener("resize", () => { drawTraffic(); drawMap(); renderSuspects(); });
}

async function start() {
  const [a, b, c, d, e] = await Promise.all(
    ["summary", "incidents", "sleeping", "traffic", "map"].map((p) => get("/api/" + p)));
  summary = a.summary; incidents = b.incidents; sleeping = c.sleeping; traffic = d; cells = e.cells;
  sleeping.forEach((s) => { sleepById[s.cell] = s; });
  incidents.forEach((i) => i.cells.forEach((id) => (incByCell[id] ||= []).push(i)));
  [...new Set(cells.map((x) => x.vendor).filter(Boolean))].sort()
    .forEach((v) => $("#vendor").add(new Option(v, v)));
  bind();
  renderTiles();
  drawTraffic();
  filterRows();
  renderIncidents();
  renderSuspects();
}

start().catch((err) => { $("#window").textContent = "Could not load data: " + err.message; });
