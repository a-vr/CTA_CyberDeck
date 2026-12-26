"use strict";
/* Map screen: Leaflet + live vehicle markers.
 * Uses helpers from app.js (el, api, $), which are only called after both files have loaded.
 *
 * Flow: when the map screen opens, fetch vehicles for the favorites' routes (backend) and
 * your favorite stops, draw them, then repeat every 30 seconds while the screen stays open.
 */

const MAP_REFRESH_MS = 30 * 1000;
const CHICAGO_CENTER = [41.8781, -87.6298];
const HYDE_PARK = { center: [41.7943, -87.5907], zoom: 15 };
const TRAIN_COLORS = {
  Red: "#c4372d", Blue: "#2a6bb5", Brown: "#7a5230", Green: "#2f8f4e",
  Orange: "#d9732a", Purple: "#6a3f9a", Pink: "#d97ab0", Yellow: "#d9c12a",
};
const TRAIN_LABELS = { Red: "R", Blue: "B", Brown: "Br", Green: "G", Orange: "O", Purple: "P", Pink: "Pk", Yellow: "Y" };

const mapState = {
  map: null, markers: new Map(), stopLayer: null,
  filter: "both",        // "both" | "train" | "bus"
  vehicles: [], stops: [], hasFavorites: false,
  fetchedAt: null, stale: false, failed: false,
  refreshTimer: null, metaTimer: null,
};

function openMap() {
  if (!window.L) {                       // Leaflet file didn't load
    showMapMessage("The map library didn't load.");
    return;
  }
  if (!mapState.map) {
    mapState.map = L.map("map", { zoomControl: true, attributionControl: true }).setView(CHICAGO_CENTER, 11);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "© OpenStreetMap contributors",
    }).addTo(mapState.map);
    mapState.stopLayer = L.layerGroup().addTo(mapState.map);
    addHydeParkButton(mapState.map);
  }
  mapState.map.invalidateSize();         // the container was hidden until now
  loadMapData(true);
  clearInterval(mapState.refreshTimer);
  clearInterval(mapState.metaTimer);
  mapState.refreshTimer = setInterval(() => loadMapData(false), MAP_REFRESH_MS);
  mapState.metaTimer = setInterval(renderMapMeta, 1000);
}

/** A third button in the zoom control, under the + and - buttons: jump straight to Hyde Park. */
function addHydeParkButton(map) {
  const button = L.DomUtil.create("a", "leaflet-control-zoom-hp", map.zoomControl.getContainer());
  button.href = "#";
  button.textContent = "HP";
  button.title = "Zoom to Hyde Park";
  button.setAttribute("role", "button");
  button.setAttribute("aria-label", "Zoom to Hyde Park");
  L.DomEvent.on(button, "click", (event) => {
    L.DomEvent.preventDefault(event);
    map.setView(HYDE_PARK.center, HYDE_PARK.zoom);
  });
}

function closeMap() {                    // stop polling when the screen isn't visible
  clearInterval(mapState.refreshTimer);
  clearInterval(mapState.metaTimer);
  mapState.refreshTimer = mapState.metaTimer = null;
}

async function loadMapData(fit) {
  try {
    const [vehicleData, favoriteData] = await Promise.all([api("/api/vehicles"), api("/api/favorites")]);
    mapState.vehicles = vehicleData.vehicles;
    mapState.stale = Boolean(vehicleData.stale);
    mapState.stops = favoriteData.favorites.filter((f) => f.lat !== null && f.lon !== null);
    mapState.hasFavorites = favoriteData.favorites.length > 0;
    mapState.fetchedAt = Date.now();
    mapState.failed = false;
  } catch (err) {
    mapState.failed = true;              // keep showing what we had
  }
  drawMap(fit);
}

const showsType = (type) => mapState.filter === "both" || mapState.filter === type;

function vehicleLabel(v) { return v.type === "bus" ? v.route : (TRAIN_LABELS[v.route] || v.route[0]); }

function vehicleElement(v) {
  const color = v.type === "train" ? (TRAIN_COLORS[v.route] || "#888") : "#c9a227";
  const root = el("div", { class: "veh " + v.type + (v.delayed ? " late" : ""), style: `--c:${color}` },
    el("div", { class: "arrow", style: `transform:rotate(${Number(v.heading) || 0}deg)` }),
    el("div", { class: "disc" }, vehicleLabel(v)));
  return root;
}

function vehiclePopup(v) {
  const kind = v.type === "train" ? `${v.route} Line train` : `Route ${v.route} bus`;
  return el("div", {}, el("b", {}, kind), el("br"),
    v.destination ? "To " + v.destination : "", v.destination ? el("br") : null,
    v.delayed ? el("span", { style: "color:var(--warn)" }, "Delayed") : "On time",
    el("br"), el("small", { style: "color:var(--dim)" }, "#" + v.id));
}

function drawMap(fit) {
  if (!mapState.map) return;
  const visible = mapState.vehicles.filter((v) => showsType(v.type));
  const seen = new Set();

  for (const v of visible) {
    const key = `${v.type}:${v.id}`;
    seen.add(key);
    let marker = mapState.markers.get(key);
    if (!marker) {
      marker = L.marker([v.lat, v.lon], {
        icon: L.divIcon({ className: "veh-marker", html: vehicleElement(v), iconSize: [34, 34], iconAnchor: [17, 17], popupAnchor: [0, -14] }),
      }).addTo(mapState.map);
      marker.bindPopup(vehiclePopup(v), { autoPanPaddingTopLeft: [60, 20], autoPanPaddingBottomRight: [20, 20] });
      mapState.markers.set(key, marker);
    } else {
      marker.setLatLng([v.lat, v.lon]);   // CSS transition makes it glide
      const node = marker.getElement();   // update heading/delay in place so the glide isn't interrupted
      if (node) {
        node.querySelector(".arrow").style.transform = `rotate(${Number(v.heading) || 0}deg)`;
        node.querySelector(".veh").classList.toggle("late", Boolean(v.delayed));
      }
      marker.setPopupContent(vehiclePopup(v));
    }
  }
  for (const [key, marker] of mapState.markers) {      // vehicles that disappeared or got filtered out
    if (!seen.has(key)) { marker.remove(); mapState.markers.delete(key); }
  }

  mapState.stopLayer.clearLayers();
  const stops = mapState.stops.filter((s) => showsType(s.type));
  for (const s of stops) {
    L.circleMarker([s.lat, s.lon], { radius: 8, color: "#14100c", weight: 2, fillColor: "#eadfc4", fillOpacity: 1 })
      .bindTooltip(s.stop_name, { direction: "top" }).addTo(mapState.stopLayer);
  }

  if (!mapState.hasFavorites) showMapMessage("Save a favorite stop first,\nthen its vehicles show up here.");
  else if (!visible.length && !mapState.failed) showMapMessage("No vehicles running on your routes right now.");
  else showMapMessage(null);

  if (fit) fitMapToContent();
  renderMapMeta();
}

function fitMapToContent() {
  if (!mapState.map) return;
  const points = [
    ...mapState.vehicles.filter((v) => showsType(v.type)).map((v) => [v.lat, v.lon]),
    ...mapState.stops.filter((s) => showsType(s.type)).map((s) => [s.lat, s.lon]),
  ];
  if (!points.length) { mapState.map.setView(CHICAGO_CENTER, 11); return; }
  mapState.map.fitBounds(L.latLngBounds(points), { padding: [40, 40], maxZoom: 15 });
}

function showMapMessage(text) {
  const box = $("map-msg");
  box.hidden = !text;
  box.style.whiteSpace = "pre-line";
  box.textContent = text || "";
}

function renderMapMeta() {
  const meta = $("map-meta");
  if (!mapState.fetchedAt) { meta.textContent = "Loading…"; meta.className = "meta"; return; }
  const secs = Math.round((Date.now() - mapState.fetchedAt) / 1000);
  const count = mapState.vehicles.filter((v) => showsType(v.type)).length;
  const problem = mapState.failed ? " · can't reach backend, showing older positions"
    : mapState.stale ? " · CTA unreachable, showing older data" : "";
  meta.className = "meta" + (problem ? " stale" : "");
  meta.textContent = `Updated ${secs}s ago · ${count} vehicle${count === 1 ? "" : "s"}${problem}`;
}

document.addEventListener("DOMContentLoaded", () => {
  $("map-filters").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-filter]");
    if (!button) return;
    mapState.filter = button.dataset.filter;
    document.querySelectorAll("#map-filters .chip").forEach((b) => b.classList.toggle("active", b === button));
    drawMap(true);
  });
  $("btn-fit").addEventListener("click", fitMapToContent);
});
