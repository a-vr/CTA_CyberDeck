"use strict";
/* Cyberdeck frontend. Plain JavaScript, no libraries, no build step.
 *
 * Big picture:
 *   - Ask the backend for our favorites + arrivals every 30s (never CTA directly).
 *   - Between refreshes, count the minutes down locally.
 *   - A second screen lets you search for stops and add them.
 *
 * Text from the server is always put on the page with textContent (via el()),
 * never as raw HTML, so a weird stop name can't inject markup.
 */

const REFRESH_MS = 30 * 1000;
const SEARCH_DELAY_MS = 250;
const ARRIVALS_SHOWN = 3;
const LINE_COLORS = {
  Red: "#c4372d", Blue: "#2a6bb5", Brown: "#7a5230", Green: "#2f8f4e",
  Orange: "#d9732a", Purple: "#6a3f9a", Pink: "#d97ab0", Yellow: "#d9c12a",
};

const state = {
  favorites: [],      // [{id, type, stop_id, stop_name, routes, arrivals, stale, error}]
  fetchedAt: null,    // when (ms) we last got data, used to count minutes down
  loadFailed: false,  // could not reach our own backend
  confirmingId: null, // favorite id showing the "Remove?" prompt
  dragging: false,    // a card is being dragged (see reorder.js)
  renderPending: false, // a redraw was skipped during a drag
  filterType: "",     // "", "train" or "bus" on the Add screen
  picking: null,      // a bus stop awaiting route selection: {stop, selected:Set}
  searchSeq: 0,       // ignore out-of-date search responses
};

const $ = (id) => document.getElementById(id);

/** Tiny DOM builder: el("div", {class: "x"}, "text", childElement) */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;  // attribute not wanted
    if (key === "class") node.className = value;
    else if (key === "style") node.style.cssText = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

async function api(path, options) {
  const response = await fetch(path, options);
  let body = null;
  try { body = await response.json(); } catch (_) { /* not JSON */ }
  if (!response.ok) throw new Error((body && body.error) || `HTTP ${response.status}`);
  return body;
}

/* ---------- favorites screen ------------------------------------------- */

async function loadFavorites() {
  try {
    const data = await api("/api/favorites/arrivals");
    state.favorites = data.favorites;
    state.fetchedAt = Date.now();
    state.loadFailed = false;
  } catch (err) {
    state.loadFailed = true;   // keep showing the last good data
  }
  renderFavorites();
}

/** Minutes to show now = minutes at fetch time minus whole minutes since then. */
function minutesNow(arrival) {
  if (arrival.minutes === null || arrival.minutes === undefined) return null;
  const elapsed = state.fetchedAt ? Math.floor((Date.now() - state.fetchedAt) / 60000) : 0;
  return Math.max(0, arrival.minutes - elapsed);
}

function arrivalRow(arrival) {
  const minutes = minutesNow(arrival);
  const due = minutes === 0 || (minutes !== null && arrival.due && minutes <= 1);
  let minsNode;
  if (minutes === null) minsNode = el("div", { class: "mins" }, "—");
  else if (due) minsNode = el("div", { class: "mins due" }, "DUE");
  else minsNode = el("div", { class: "mins" + (arrival.delayed ? " late" : "") }, String(minutes), el("small", {}, " min"));

  const chipStyle = arrival.type === "train" && LINE_COLORS[arrival.route]
    ? `background:${LINE_COLORS[arrival.route]};color:#fff` : "";
  return el("div", { class: "arrival" },
    el("div", { class: "route", style: chipStyle }, arrival.route || "?"),
    el("div", { class: "dest" }, arrival.destination || ""),
    arrival.delayed && el("span", { class: "tag delayed" }, "DELAYED"),
    arrival.scheduled && el("span", { class: "tag info", title: "Based on the timetable, not a live GPS fix" }, "SCHEDULED"),
    arrival.dropoff_only && el("span", { class: "tag info", title: "This bus will let people off but not pick anyone up" }, "DROP-OFF ONLY"),
    arrival.fault && el("span", { class: "tag info", title: "CTA flagged this prediction as possibly inaccurate" }, "UNSURE"),
    minsNode);
}

function favoriteCard(fav) {
  const confirming = state.confirmingId === fav.id;
  let body;
  if (fav.error) body = el("div", { class: "errtext" }, "Couldn't load arrivals for this stop.");
  else if (!fav.arrivals.length) body = el("div", { class: "empty" }, "No upcoming arrivals");
  else body = el("div", {}, ...fav.arrivals.slice(0, ARRIVALS_SHOWN).map(arrivalRow));

  return el("section", { class: "card", "data-id": String(fav.id) },
    el("div", { class: "card-head" },
      el("button", { class: "btn handle", "aria-label": "Drag to reorder " + fav.stop_name,
        title: "Drag to reorder", onpointerdown: (event) => startDrag(event, fav.id) }, "⠿"),
      el("span", { class: "kind" }, fav.type === "train" ? "TRAIN" : "BUS"),
      el("div", { class: "card-name" }, fav.stop_name),
      el("button", { class: "btn remove", "aria-label": "Remove " + fav.stop_name,
        onclick: () => { state.confirmingId = fav.id; renderFavorites(); } }, "✕")),
    confirming && el("div", { class: "confirm" },
      el("span", {}, "Remove this stop?"),
      el("button", { class: "btn danger", onclick: () => removeFavorite(fav.id) }, "Remove"),
      el("button", { class: "btn", onclick: () => { state.confirmingId = null; renderFavorites(); } }, "Keep")),
    body);
}

function renderFavorites() {
  if (state.dragging) { state.renderPending = true; return; }   // don't pull cards out from under your finger
  const list = $("fav-list");
  const scroll = list.scrollTop;               // keep our place when redrawing
  list.replaceChildren();
  if (!state.favorites.length) {
    list.append(el("div", { class: "hero" }, "No saved stops yet.", el("br"), "Tap “Add stop” to pick one."));
  } else {
    state.favorites.forEach((fav) => list.append(favoriteCard(fav)));
  }
  list.scrollTop = scroll;

  $("banner").hidden = !state.loadFailed;
  $("banner").textContent = "Can't reach the deck's backend. Showing the last data we had.";
  renderMeta();
}

function renderMeta() {
  const meta = $("fav-meta");
  if (!state.fetchedAt) { meta.textContent = "Loading…"; return; }
  const secs = Math.round((Date.now() - state.fetchedAt) / 1000);
  const stale = state.favorites.some((f) => f.stale);
  meta.className = "meta" + (stale ? " stale" : "");
  meta.textContent = `Updated ${secs}s ago` + (stale ? " · CTA unreachable, showing older data" : "");
}

/** reorder.js calls this when you drop a card in a new place. `ids` is the new order. */
async function onReordered(ids) {
  const byId = new Map(state.favorites.map((fav) => [fav.id, fav]));
  state.favorites = ids.map((id) => byId.get(id)).filter(Boolean);
  state.renderPending = false;
  renderFavorites();                                   // show the new order immediately
  try {
    await api("/api/favorites/order", {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }),
    });
  } catch (err) {
    await loadFavorites();                             // couldn't save: show what the server has
  }
}

async function removeFavorite(id) {
  state.confirmingId = null;
  try { await api(`/api/favorites/${id}`, { method: "DELETE" }); } catch (_) { /* already gone */ }
  await loadFavorites();
}

/* ---------- add-stop screen -------------------------------------------- */

function showScreen(name) {
  $("view-favs").hidden = name !== "favs";
  $("view-add").hidden = name !== "add";
  $("view-map").hidden = name !== "map";
  if (name === "map") openMap(); else closeMap();   // map.js
  if (name === "add") {
    state.picking = null;
    state.filterType = "";                        // always start from "All"
    document.querySelectorAll("#filters .chip").forEach((b) => b.classList.toggle("active", b.dataset.type === ""));
    $("q").value = "";
    runSearch();
    $("q").focus();
  } else {
    $("q").blur();
  }
}

let searchTimer = null;
function scheduleSearch() {
  state.picking = null;                           // typing means "leave the route picker"
  clearTimeout(searchTimer);
  searchTimer = setTimeout(runSearch, SEARCH_DELAY_MS);
}

function isSaved(stop) {
  return state.favorites.some((f) => f.type === stop.type && f.stop_id === stop.id);
}

async function runSearch() {
  const query = $("q").value.trim();
  const results = $("results");
  const seq = ++state.searchSeq;
  try {
    // With nothing typed, the backend returns the full (capped) stop list to browse.
    const params = new URLSearchParams({ q: query });
    if (state.filterType) params.set("type", state.filterType);
    const data = await api("/api/stops/search?" + params);
    if (seq !== state.searchSeq) return;        // a newer search is already running
    if (state.picking) return;                  // you tapped a stop meanwhile; don't wipe the route picker
    renderResults(data.stops, query ? null : data.total);
  } catch (err) {
    if (seq !== state.searchSeq || state.picking) return;
    results.replaceChildren(el("div", { class: "errtext" }, "Search failed: " + err.message));
  }
}

/** `browseTotal` is set only when showing the unfiltered list, to explain a capped list. */
function renderResults(stops, browseTotal) {
  const results = $("results");
  results.replaceChildren();
  if (!stops.length) {
    results.append(el("div", { class: "hero" }, "No stops match that."));
    return;
  }
  for (const stop of stops) {
    const saved = isSaved(stop);
    results.append(el("button", { class: "btn result", disabled: saved ? "" : null,
      onclick: () => chooseStop(stop) },
      el("span", { class: "kind" }, stop.type === "train" ? "TRAIN" : "BUS"),
      el("span", { class: "rname" }, stop.name),
      saved && el("span", { class: "saved" }, "✓ Saved")));
  }
  if (browseTotal && browseTotal > stops.length) {
    results.append(el("div", { class: "meta" },
      `Showing ${stops.length} of ${browseTotal} stops. Type to find the rest.`));
  }
}

function chooseStop(stop) {
  const routes = stop.routes || [];
  if (stop.type === "bus" && routes.length > 1) {
    // Bus stops are shared between routes. Ask which ones this favorite should show.
    state.picking = { stop, selected: new Set(routes) };
    renderPicker();
  } else {
    saveFavorite(stop, undefined);
  }
}

function renderPicker() {
  const { stop, selected } = state.picking;
  const chips = stop.routes.map((route) => el("button", {
    class: "btn chip" + (selected.has(route) ? " active" : " off"),
    onclick: () => { selected.has(route) ? selected.delete(route) : selected.add(route); renderPicker(); },
  }, "Route " + route));
  $("results").replaceChildren(el("div", { class: "picker" },
    el("h2", {}, stop.name),
    el("p", {}, "Several routes use this stop. Which ones do you care about?"),
    el("div", { class: "chips" }, ...chips),
    el("div", { class: "actions" },
      el("button", { class: "btn primary big", disabled: selected.size ? null : "",
        onclick: () => saveFavorite(stop, stop.routes.filter((r) => selected.has(r))) }, "Save"),
      el("button", { class: "btn big", onclick: () => { state.picking = null; runSearch(); } }, "Cancel"))));
}

async function saveFavorite(stop, routes) {
  try {
    await api("/api/favorites", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type: stop.type, stop_id: stop.id, stop_name: stop.name, routes,
                             lat: stop.lat, lon: stop.lon }),
    });
  } catch (err) {
    $("results").replaceChildren(el("div", { class: "errtext" }, "Couldn't save: " + err.message));
    return;
  }
  await loadFavorites();
  showScreen("favs");
}

/* ---------- startup ----------------------------------------------------- */

function tick() {                               // runs every second
  $("clock").textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  renderMeta();
  // The minute counts only change once a minute, so only redraw cards when one has.
  const bucket = state.fetchedAt ? Math.floor((Date.now() - state.fetchedAt) / 60000) : 0;
  if (bucket !== tick.lastBucket) { tick.lastBucket = bucket; if (state.fetchedAt) renderFavorites(); }
}

function start() {
  $("btn-add").addEventListener("click", () => showScreen("add"));
  $("btn-back").addEventListener("click", () => showScreen("favs"));
  $("btn-map").addEventListener("click", () => showScreen("map"));
  $("btn-map-back").addEventListener("click", () => showScreen("favs"));
  $("q").addEventListener("input", scheduleSearch);
  $("filters").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-type]");
    if (!button) return;
    state.picking = null;
    state.filterType = button.dataset.type;
    document.querySelectorAll("#filters .chip").forEach((b) => b.classList.toggle("active", b === button));
    runSearch();
  });

  api("/api/health").then((h) => { $("mode").textContent = h.mock_mode ? "MOCK DATA" : ""; }).catch(() => {});
  loadFavorites();
  setInterval(loadFavorites, REFRESH_MS);
  setInterval(tick, 1000);
  tick();
}

start();
