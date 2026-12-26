# Cyberdeck: Chicago transit on a Raspberry Pi

A small web app showing live CTA bus and L-train arrivals for your favorite
stops, plus a live vehicle map. It runs on your laptop now and later on a
Raspberry Pi touchscreen in Chromium kiosk mode.

**Status: Phase 3 of 6.** Backend, fake data, favorites UI and the live map work. Real CTA data is Phase 4.

## How it works (the 30-second version)

```
Browser (later)  ->  Flask backend (app.py)  ->  a "source"  ->  mock data OR real CTA
                          |  caches answers ~30s
                          +-> favorites in a local SQLite file
```

- The browser **never** talks to CTA. Only the backend does, and it caches.
- `MOCK_MODE=true` serves realistic fake data (no keys needed). Fake and real
  data go through the *same* parsing code, so tests cover both.
- Keys live in `.env`, which git ignores. Never commit it.

## Setup

```bash
python3 -m venv .venv
```
```bash
source .venv/bin/activate        # Windows: .venv\Scripts\activate
```
```bash
pip install -r requirements.txt
```
```bash
cp .env.example .env             # defaults to MOCK_MODE=true; nothing to edit yet
```

## Run the tests
```bash
pytest
```
You should see `47 passed` (all tests, including the web endpoint tests).

## Run the server
```bash
python app.py
```
You should see `Running on http://127.0.0.1:5000`. Then, in a second terminal:
```bash
curl http://127.0.0.1:5000/api/health
```
Expect `{"mock_mode":true,"ok":true}`.

Then open **http://127.0.0.1:5000/** in a browser. Tip: make the window about
800x480 (or use the browser's device toolbar) to preview the Pi touchscreen.

## Using the UI

- **Favorites screen:** one card per saved stop with the next 3 arrivals. The
  page refreshes from the backend every 30 seconds and counts minutes down in
  between. Amber `DELAYED` tags and `DUE` are shown. Tap ✕ then Remove to delete a stop.
- **+ Add stop:** type part of a name (try `harrison` or `clark`), filter by
  Trains/Buses, tap a result. Shared bus stops ask which routes to keep.
- Try the always-empty mock stop: search `no service` to see the empty state.

## The map

Tap **Map** on the favorites screen. It shows live vehicles on the routes of your
favorites (a train line for a train stop, the chosen routes for a bus stop) and pins
for your favorite stops. Markers refresh every 30 seconds and glide to their new spot.

- **Both / Trains / Buses** toggle what is shown. ⌖ re-fits the map to everything shown. The **HP** button under the zoom buttons jumps to Hyde Park.
- Tap a vehicle to see its route, destination and whether it is delayed (amber ring = delayed).
- The map fits itself when you open it or change the toggle, but not on every refresh,
  so it never jumps while you are panning.
- Map tiles come from OpenStreetMap over the internet (credit shown on the map). With no
  connection the background goes blank but vehicles and favorites still work.
- Leaflet 1.9.4 is bundled in `static/vendor/leaflet/` (BSD-2 license), so the app doesn't
  depend on a CDN.

## Endpoints

| URL | What it does |
|---|---|
| `GET /api/health` | Is the server up, and in which mode? |
| `GET /api/stops/search?q=harrison&type=train` | Find stops by name (`type` optional) |
| `GET /api/arrivals?type=train&stop=30085` | Arrivals for one stop. For buses add `&routes=22,36` to keep only those routes |
| `GET /api/favorites` | List favorites |
| `POST /api/favorites` | Add one: JSON `{"type":"bus","stop_id":"14786"}` |
| `DELETE /api/favorites/<id>` | Remove one |
| `GET /api/favorites/arrivals` | All favorites with their arrivals (the dashboard's one call) |
| `GET /api/vehicles?routes=train:Red,bus:22` | Vehicle positions; with no `routes`, uses your favorites' routes |

Each arrival looks like:
`{"route":"22","destination":"Downtown","minutes":2,"due":false,"delayed":false,...}`
`minutes` is `0` for "DUE" and `null` if unknown. Empty results are `"arrivals": []`, which is normal at night.
`"stale": true` means CTA couldn't be reached and you're seeing the last good data.

## Mock stops to try

Train `30085` (Harrison, Red), `30074` (Clark/Lake, Blue). Bus `14786`
(Clark & Division, routes 22 and 36 share it), and bus `99999`, a stop that
always has no service. Mock stop IDs are placeholders; real ones come in Phase 4.
Mock "delayed" flags switch on and off every 10 minutes so you can see that state.

## Project layout

- `app.py`: Flask URLs (thin)
- `templates/index.html`, `static/css/theme.css`, `static/js/app.js`, `static/js/map.js`: the touchscreen UI
- `parsing.py`: raw CTA JSON to clean data (all the weird cases live here)
- `service.py`, `cache.py`: caching + stale fallback
- `providers/mock.py`: fake data. `providers/cta.py`: real clients (Phase 4)
- `db.py`: favorites. `stops.py` + `data/stops.json`: stop search
- `tests/`: pytest tests
