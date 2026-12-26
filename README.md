# Cyberdeck: Chicago transit on a Raspberry Pi

A small web app showing live CTA bus and L-train arrivals for your favorite
stops, plus a live vehicle map. It runs on your laptop now and later on a
Raspberry Pi touchscreen in Chromium kiosk mode.

**Status: Phase 4 of 6.** Everything works with fake data, and real CTA data is wired up (see "Going live"). Pi setup is Phase 5.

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
You should see `98 passed` (all tests, including the web endpoint tests).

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
  **Drag the ⠿ handle** on a card to put your stops in the order you want; the order is saved.
  (Only the handle drags, so swiping elsewhere on the list still scrolls. Hold the card near the
  top or bottom edge to auto-scroll a long list.)
- **+ Add stop:** opens with the full stop list (trains first, then buses, A to Z). Type to
  narrow it (try `harrison` or `clark`), filter by Trains/Buses, tap a result. The real CTA list has
  ~11,000 stops, so the untyped list shows the first 500 and says how many more there are. Shared bus stops ask which routes to keep.
- Try the always-empty mock stop: search `no service` to see the empty state.

## Going live (real CTA data)

You need two separate keys: a **Train Tracker** key and a **Bus Tracker** key (both free,
from the CTA developer center). Put them in `.env` (never in git):

```
MOCK_MODE=false
CTA_TRAIN_API_KEY=your-train-key
CTA_BUS_API_KEY=your-bus-key
```

**1. Check the keys work** (prints real arrivals; never prints your keys):
```bash
python3 scripts/check_live.py
```
Expect four sections (train arrivals, bus predictions, train positions, bus positions). Empty
results are normal late at night. Add `--train-stop`, `--bus-stop`, `--bus-route`, `--line` to try other stops.

**2. Build the real stop list once** (downloads CTA's public stop data, about 100 MB, and
makes about 400 small API requests to learn which routes use each stop; takes a few minutes):
```bash
python3 scripts/build_stops.py
```
It writes `data/stops_live.json` (git-ignored). Re-run it now and then. Train platforms that
had no trains running at that moment stay unlabeled; running it again during the day fills them in.
`--no-enrich` skips the API requests (search works, but without routes and directions).

**3. Run the app** (`python3 app.py`), search for a real stop (train platforms are listed
first), add it, and watch the arrivals and map.

Notes:
- Live mode keeps favorites in `favorites-live.sqlite3`, separate from the demo favorites,
  because demo stops have made-up IDs. Set `DB_PATH` to override.
- CTA allows 100,000 requests per key per day. The backend caches for 30 seconds, so a handful
  of favorites uses a few thousand.
- Canceled buses are hidden; "drop-off only" buses get a tag.
- If CTA is unreachable the screens keep showing the last good data, marked stale.

## Testing with the real stop list in mock mode

Once you've run `python3 scripts/build_stops.py`, **mock mode uses your real stop list too**
(`/api/health` shows `"stop_list": "live"`). You get ~11,000 real stop names, IDs and locations
to test search, scrolling, the route picker and the map, while the *arrivals and vehicles stay
fake* (see below). Delete `data/stops_live.json` to go back to the small sample list.

What's fake and what isn't in mock mode with the real list:
- Real: stop names, IDs, locations, which routes and directions use each stop.
- Fake: arrival times (a steady rhythm per route, default every 10 minutes) and vehicle
  positions. Only the Red, Blue, Brown, 22, 36 and 151 routes have drawn paths, so other
  routes show "No vehicles running" on the map.
- Demo favorites saved earlier use made-up sample IDs, so with the real list they will show
  "No upcoming arrivals". Remove them or re-add real stops.

To test that real CTA data itself is correct, use `scripts/check_live.py` or live mode.
The stop list is not committed to git because CTA's data license is limited; build your own copy.

## The map

Tap **Map** on the favorites screen. It shows live vehicles on the routes of your
favorites (a train line for a train stop, the chosen routes for a bus stop) and pins
for your favorite stops. Markers refresh every 30 seconds and glide to their new spot.

- **Both / Trains / Buses** toggle what is shown. ⌖ re-fits the map to everything shown. The **HP** button (bottom right, left of ⌖) jumps to Hyde Park.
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
| `PUT /api/favorites/order` | Save a new order: JSON `{"ids": [3, 1, 2]}` |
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
always has no service. Mock stop IDs are placeholders; real ones come from `scripts/build_stops.py` (see "Going live").
Mock "delayed" flags switch on and off every 10 minutes so you can see that state.

## Project layout

- `app.py`: Flask URLs (thin)
- `templates/index.html`, `static/css/theme.css`, `static/js/app.js`, `static/js/map.js`, `static/js/reorder.js`: the touchscreen UI
- `parsing.py`: raw CTA JSON to clean data (all the weird cases live here)
- `service.py`, `cache.py`: caching + stale fallback
- `providers/mock.py`: fake data. `providers/cta.py`: real CTA clients
- `catalog_build.py`, `scripts/build_stops.py`: builds the real stop list. `scripts/check_live.py`: key smoke test
- `db.py`: favorites. `stops.py` + `data/stops.json`: stop search
- `tests/`: pytest tests
