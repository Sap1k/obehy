# Oběhy progress

Short status and the working backlog. Log entries before 2026-10-01 are in git history;
`BASE_PLAN.md` holds the long-term architecture.

## Current state

### `obehy build`

One command (`src/obehy/cli.py`) resolves the GVD year, validates or refreshes the shared OSM
snapshot and its extracts, and runs these stages. Production runs daily on GitHub Actions
(`.github/workflows/build.yml`, `BASE_PLAN.md` section 15) and publishes each run as a
`build-<run-id>` GitHub release; green since 2026-10-08 (with F# JrUtil; the jrutil-rs build is
not yet run in production).

0. **fetch-sources** — VLD and dráhy CIS JŘ archives, CZPTT (inventory, KADR, SR70), PID and IDS
   JMK GTFS, all before the compiler is built; three attempts per source, `sources/fetch-log.json`.
1. **build-jrutil** — `cargo build --release --locked -p jrutil` in the jrutil-rs checkout.
2. **route-shapes-graph** — the companion's osr graph (or skipped).
3. **compile** — one `jrutil build --spec <run>/build.toml`: national JDF from the two exports
   with estimated posts, the PID + IDS JMK overlay, the filtered JDF feed and national CZPTT;
   the compiler validates every package it writes.
4. **validation** — Oběhy's GTFS stop checks and the publication-eligibility check; then both
   packages are published atomically with `release.json` and an `artifact_root/current.json`
   pointer.

`--jobs N` becomes the compiler's `RAYON_NUM_THREADS`.

### Pipelines

- **JDF:** coordinates come from the `jrunify-ext-geodata/other` CSVs (checked `gapfill.csv`,
  regional catalogues) and an OSM stop extract. Unmatched stops are route-estimated
  (`estimated:route-time`, or `estimated:route-end-north` past the last anchor) and shown with
  ` [?]`. Bundles carry `coordinate_precision`, `coordinate_source` and `coordinates_missing`.
- **CZPTT:** SR70 coordinates are authoritative; OSM fills gaps. The build handles NAD (rail
  replacement), notes, accessibility, bicycles, request stops, same-month cancellation ordering,
  inventory convergence during live acquisition, and inconsistent-time correction (R10).
- **Post estimator:** opt-in (`--estimated-posts`). Oběhy passes the learned scorer (policy v3,
  `src/obehy/data/post-inference/learned-v1.json`) unless `--post-inference-policy` names
  another; capture-only runs take no policy. JrUtil's own default is still the heuristic
  `conservative-routed-v4|tuned-safe-v3|kostany-diagnostic-best-safe`, which feature export uses
  as the training baseline. Evidence-v2 packs are captured only for retraining
  (`--capture-post-inference-evidence`); bundles always route live.
- **Serving:** JrUtil production packages (`jrutil-production` bundle v3, serving schema 5.0):
  GTFS projected from the relations, bounded diagnostics and 19 typed Parquet relations (§6).
- **Mirror:** `obehy db migrate`, `obehy release load <release-dir>`, `obehy release activate
  <run-id>|--rollback`, `obehy release status` (`src/obehy/release/`). One LIST partition per
  package load, built and checked standalone and attached in one transaction; readers use the
  `active.*` views. Derived: `service_date`, location `geom`, `shape_line`. `obehy release
  fetch` downloads the newest GitHub build release into `data/releases/<run-id>`, verified.

### Last validation evidence

- Live `obehy build` (estimated posts, learned-v1, routing cache), both published:
  - `20261002T184241Z`: 45.3 min (JDF 19.4, overlay 4.7, CZPTT 20.1 min).
  - `20261003T144231Z` (serving schema 4, seeded stop registry): 39.2 min (JDF 16.8,
    filtered JDF 0.5, overlay 5.0, CZPTT 16.0, validation 0.8 min). Zero stop, post or
    overlay-place registry candidates.
  - `20261006T194555Z` (local, serving schema 5.0): all three packages valid; the dev
    database and the pinned corpus use it.
  - GitHub Actions builds daily since 2026-10-08; the server runs `20261009T030215Z-8cf199243726`.
  - Not run on either: MobilityData GTFS validator, MOTIS import check.
- JrUtil Release suite: 309 tests (2026-10-06).
- Oběhy: 232 unit + 36 PostgreSQL tests, ruff, pyright and import contracts clean; the pinned
  DÚK corpus replays to its golden digests (2026-10-10).
- Mirror load of `20261006T194555Z` into PostGIS 17 over a ~10 MB/s LAN link: JDF 466 s
  (COPY 352 s, network-bound; trip_call 7.38M rows 270 s), CZPTT 81 s; activation instant.
  Departure boards at Česká Lípa, Duchcov and Nymburk hl.n. mix both feeds with platforms/posts.
- Default JDF conversion: 179.4 s, 2.88 GB peak private memory, package valid (2026-09-15).
- National finalizer replay with overlays: 4.07 GiB peak, package valid (2026-09-19).
- Post-estimator frozen replay: bundle 13m04s vs ~43m33s live baseline, byte-identical payloads
  (2026-08-15).

## Known limitations

- The live releases have not been through the GTFS validator or a MOTIS import check, so none
  is formally accepted yet.
- The stop-ID registry is seeded (37,598 stops, 57,237 posts, 119 overlay places), but ID
  stability across consecutive builds has not been compared yet. Authored `:post:id:<n>` posts
  keep the carrier's Označníky number; only inferred `:est:<k>` posts are pinned.
- CZPTT `location` rows carry no municipality, district or country metadata (the CZPTT
  package has no stop metadata).
- Serving validation checks keys, hashes and foreign keys; cross-representation content
  validation (GTFS vs serving relations) is incomplete.
- No route shapes are generated yet (MOTIS shape generation is future work).
- DPmÚL realtime coverage is poor: weekend trip numbers on weekdays and Friday nights (DUK-Q3,
  DUK-Q16) stay unmatched by the literal-key rule, and some trip numbers are missing from the
  release (DUK-Q17). Parked deliberately on 2026-10-10; `docs/sources/duk.md` has the details.

## Next steps

Work order: §5 (core runtime) in `BASE_PLAN.md` section 34 order. R2 (DÚK trains + SŽ, rail
fusion, platforms, `docs/R2_SLICE.md`) is implemented; its acceptance waits for a CI release
with serving 5.1 and a 25 h corpus recorded against it. Platforms are off in GTFS-RT
(2026-10-10): boards number tracks for passengers, CZPTT by internal track numbers, so equal
designations were often different tracks. Board values are still recorded in
`history.platform_evidence`. After a few weeks: publish the board-numbered platforms as static
child stops unused by `stop_times` (as PID does), keyed by station and shown value, and match
board values to them in RT; never to CZPTT tracks. Then R3 (PID). §1, §4 and §6 are done; §2 and §3 wait on comparing consecutive Actions builds,
and static acceptance (MobilityData GTFS validator, MOTIS import) is still open.

### 1. Stop coordinates and easy `[?]` clusters

- **Goal:** fewer route-estimated JDF stops, starting with runs of consecutive `[?]` stops and
  invented `route-end-north` positions.
- **Actions:**
  - refresh the geodata catalogues (`download.py` into staging, diff, replace);
  - run `gapfill.py audit --coordinate-status estimated --minimum-run-length 3
    --include-unresolved-termini` on the latest bundle;
  - resolve unique OSM/Mapy/Nominatim identities into `other/gapfill.csv`;
  - have the build write a `stop-coordinate-report.json`.
- **Accept:** estimated and route-end-north counts drop against a recorded baseline; geodata tests
  pass.
- **Status:** done (catalogues refreshed and gapfill residuals resolved on 2026-10-02).

### 2. Fixed JDF stop-ID registry

- **Goal:** stop IDs stay the same between exports.
- **Design:** the reviewed, append-only registry lives in `jrunify-ext-geodata/registry/`
  (`stops.csv`, `posts.csv`, `overlay_places.csv`; see its README). JrUtil `--stop-registry`:
  - `merge-jdf` preloads registered identities, so `jdf:stop:N` does not depend on batch order;
    same-named stops are split by reference coordinates and ambiguity is quarantined.
    Unregistered stops get a provisional number ≥ 1e9 hashed from name, okres and country.
  - `jdf-to-bundle` keeps inferred `est:<k>` ordinals within 25 m of a registered post.
  - `regional-gtfs-overlay` uses pinned IDs for source-native stop places.
  - `--stop-registry-candidates` lists what is missing; `registry.py promote` adds reviewed rows.
- **Oběhy:** passes the registry when `registry/stops.csv` exists, records its hashes in the
  national-JDF run manifest, and keeps the candidate CSVs in `releases/<run>/stop-registry/`.
- **Accept:** identical IDs across batch orders and consecutive builds; ambiguous stops are
  quarantined, not merged.
- **Status:** implemented, and seeded on 2026-10-03 (`jrunify-ext-geodata` `410457b`): the
  planned stop-ID break is done. The 2026-10-03 release was built with it and produced zero
  candidates. Next: compare stop/post IDs of the next build against that release to confirm
  stability.

### 3. Faster post estimator

- **Goal:** a repeat build's post phase takes ≤15 min.
- **Actions:**
  1. profile one live run;
  2. add a persistent routing-graph cache keyed by PBF hash and format version;
  3. add a per-context evidence cache so a live build routes only new contexts;
  4. only if still dominant, deduplicate/one-to-many A*.
- **Accept:** payload hashes equal a cold live run on the same inputs.
- **Status:** 3 done (JrUtil `--routing-cache`, on by default in Oběhy; entries revalidated against
  per-tile graph fingerprints). Routing also runs on up to 8 workers. 2 and 4 not started.

### 4. Build outputs: filtered JDF + CZPTT sidecar mode

- **Goal:** `obehy build` publishes JDF, CZPTT and a filtered JDF GTFS.
- **Filtered feed:** drop lines of FlixBus CZ/DACH/Polska, PMDP and DPMO (operator or `Altdop`)
  and of IDS PID/IDS JMK/IDZK (preferred `LinExt` row) in the merged national JDF, every version
  valid on or after the build date. Also drop the checked-in line-number prefixes. Remove
  calls at stops without coordinates and keep `[?]` stops. Customs stops are handled in JrUtil, not
  in the filter.
- **CZPTT:** operational points go to the sidecars only by default (`--czptt-operational-points
  gtfs` restores the old behavior).
- **Status:** done. Implemented (`src/obehy/filtered_jdf.py`, rules in
  `jrunify-ext-geodata/filtered-jdf/rules-v1.json`) and published by both live builds
  (`jdf-filtered/`, about 30 s). MobilityData validation of the filtered feed is not run.

### 5. Core runtime

- **Design:** `BASE_PLAN.md` sections 1, 16 and 18–23 (release mirror, fact-based trip
  inference, interval timeline engine with progress integrity, own GPS delay, circulations).
  Feeds are built on GitHub Actions; the server only fetches, loads and serves. Realtime order:
  DÚK + SŽ, then PID (Golemio APIs + GTFS-RT alerts), then Arriva Express.
- **Steps:**
  1. `obehy rt record` and dossiers for DÚK, SŽ and Arriva Express (`docs/sources/`), checked
     by replaying a 25-hour capture against the v5 release: DÚK buses 99.1% of running trips to
     exactly one trip (DPmÚL pending the JrUtil merge fix), DÚK trains 95.3%, SŽ 99.7% of
     train-days to one run, Arriva Express 61/61 scoreable trips by line, destination and
     next-stop times.
  2. Serving schema 5 (§6; replaces the planned CZPTT contract check).
  3. Database foundation and `obehy release fetch|load|activate --rollback`.
  4. Realtime skeleton: model, clock, archive, core loop, `rt` migrations, replay.
  5. Inference engine (facts, scorers, decision rule, date inference, vehicle binding, rail
     runs).
  6. Timeline engine (intervals, delay semantics, progress integrity, arbitration).
  7. DÚK connector and per-feed GTFS-RT; 8. SŽ and rail fusion; 9. project API; 10. PID;
     11. Arriva Express with own GPS delay; 12. circulation learning.
- **Accept:** per step as listed in `BASE_PLAN.md` sections 33–34; scenario tables for inference
  and the timeline engine; deterministic replay; GTFS-RT validator on replayed days.
- **Status:** step 1 done (2026-10-06; recording continues). Step 2 done (§6). Step 3 done
  (`release fetch` 2026-10-09). The server runs `deploy/compose.yaml` from the CI-built image
  since 2026-10-09: hourly fetch → load → `activate --if-newer`, the realtime worker, nightly
  jobs at 03:30, and nginx serving `/get-feeds/` (static feeds, GTFS-RT, feed list) behind the
  host's reverse proxy. The MOTIS node takes its feeds from there.
  Step 4: `obehy rt replay` (archive → episodes → trips of a Parquet release, deterministic
  report) done 2026-10-08. The core architecture is decided (2026-10-08, `BASE_PLAN.md`
  sections 5, 18–22, 29–30). The first slice (DÚK buses with history, warm-replay restart,
  `docs/R1_SLICE.md`) is implemented (2026-10-09): times, model, lazy index, keyed binding,
  progress as map matching, history, DÚK connector, worker, warm replay and replay on the core.
  On the pinned 25 h corpus the match rate is DÚK 99.4%, Teplice 99.1%, DPmÚL 54.7% and the
  GTFS-RT consistency check is clean. Replay is deterministic (byte-identical snapshots across
  runs; golden digests in `tests/golden`, `tests/db/test_corpus.py` with `OBEHY_PINNED_ROOT`).
  Open for R1 acceptance (§6 there): history rebuilt twice and the warm-restart comparison on
  the real corpus (both pass as DB tests on fixtures; the corpus run was stopped, slow over the
  LAN), and the MobilityData GTFS-RT validator (needs a `read:packages` token).
  R2 (DÚK trains + SŽ, `docs/R2_SLICE.md`) is implemented (2026-10-10): proxied anonymous SŽ
  egress, serving 5.1 `sr70`/`sr70:track` keys (JrUtil), rail runs with train-number journeys
  and `journey_link`, the SŽ map connector, DÚK + SŽ fusion, station boards with platforms. A
  2 h replay (2026-10-06 07-09, keys derived for the measurement) binds 1,653/1,660 SŽ and
  142/150 DÚK train key groups, places 99.5% of SŽ point events, and its rail GTFS-RT passes the
  consistency check. Open for R2 acceptance: a CI release with serving 5.1, then a 25 h
  DÚK + SŽ + boards corpus pinned against it (golden digests, validator, live hour).
  Predictions follow `BASE_PLAN.md` 20.5 (dwell recovery, early running carried over, hop
  running times learned live for road vehicles, no uncertainty); hop ratios by time of day,
  per-stop holding and knock-on to the next trip of a tour wait for history learning and
  circulations (section 22). Dwell at stops without a timetabled one is the typical
  `dwell_credit_s` everywhere; a per-stop remaining dwell learned from history (SQL) replaces
  it later. A standing vehicle's reading creeps forward on GPS jitter (`_extend` keeps
  `max(candidate, along)`) toward the departure trigger 40 m on: hold it while consecutive
  fixes barely move, measured by replay before it lands. JrUtil's
  `serving-v5.json` time description still says noon − 12 h and needs correcting.
  Step 11 (Arriva Express): connector and keyless inference implemented (2026-10-12), replay
  replayed clean on the server capture of 2026-10-09 to 10-12, live on jdf. Open: `rt evaluate`
  of own GPS delay against the source's, the travel-time provider interface.
  Step 9 (project API, 2026-10-20): `obehy api serve` (FastAPI, `src/obehy/api/`) with status,
  stop search and viewport, stop places, departures, trips by feed trip ID + service date
  (source keys redirect, older trip IDs answer 410 with their key) and vehicles; the `api`
  service and nginx `/api/` in `deploy/`. The worker also writes `rt.trip_part_current` (each
  feed trip's slice of its journey's calls) and a vehicle's current part. Expanded
  2026-10-20 (phase A): readable static codes, arrivals, nearby stops, multi-stop boards with
  a cursor, the vehicle on boards and trips, lines, connections and journey links, journey
  history and line punctuality (2026-10-30: per journey, under the trip; with the printed
  timetable and observed oběhy), debug endpoints. Phase B (2026-10-21): the vehicle registry
  (`obehy ref import`: our own list over the DÚK register and PID model seeds; keys by source ID,
  plate, EVN or series number), live attributes from PID, DÚK, DPMD, MPVnet and Arriva,
  co-located reports of two sources paired into one vehicle, precedence curated > live >
  model with conflicts flagged, all resolved in the worker (`rt.vehicle_profile`); vehicle
  details and traits on boards and trips; the sources behind each trip's and vehicle's
  realtime; features as one per source code with official JDF 1.11 / KJŘ texts; line
  overview (validity, notes, day summary) and timetable; debug for vehicle identity,
  pairings, registry and release. Phase C (2026-10-21): cancelled trips. PID's cancelled
  entries (PID-Q4, 10 on 2026-10-15) become `TripCancelled` without a vehicle; the core
  cancels a journey not yet running (every call `cancelled`), a vehicle seen starting it
  restores it; GTFS-RT `CANCELED`; `history.journey_cancellation`; boards, trips and history
  days show it. Replayed on dev: line 394 trip 1028 cancelled at 07:24. DÚK and the SŽ map have
  no cancellation signal; SŽ boards not checked (no local capture). Phase D (2026-10-21):
  alerts from any source in one shape (`rt.alert`), resolved per feed in SQL against the
  active release, republished in each feed's GTFS-RT and served at `/alerts`, on boards and on
  trips. PID: VYMI events (GTFS-RT, routes) and infotexts (stops), polled every 60 s; on dev
  47/56 routes and 36/36 stops resolve (the rest PID rail lines, PID-Q9). The full VYMI export
  is internal to Golemio (403). Phase E (2026-10-21): lookups and compositions. The API
  records what it is asked (`rt.lookup_request`, 202 `pending`, `stale` while asked again);
  the worker's lookup broker plans through the connector from a SQL view of the trip, reuses
  answers by cache key, keeps a token bucket and a daily budget, archives and logs each answer
  (`rt.lookup_fetch`). ČD connector (`docs/sources/cd.md`): ČD's trains by train number and
  the next passenger call's SR70 (CD-Q1 `54` + SR70), coaches as units with types, numbers,
  classes and services on the vehicle vocabulary. Compositions per journey key with per-unit
  spans; a later answer closes an earlier one, identical ones merge; segments in SQL
  (`rt.composition_spans`). On dev: 607 from Cheb plans `5475035` (the captured answer's
  station); today's 607 (Chomutov město – Praha) ran the whole flow with the captured answer
  (broker 137 ms, API 108 ms), rows deleted after. ČD itself not asked yet. Next: SŽ alerts for trains; 55p.cz only with permission. Open
  beyond: PMTiles, `no_realtime`, merged station boards.
  Step 10 (PID, R3): Golemio vehicle positions connector (2026-10-15), live on jdf and
  czptt after the server capture replayed at 97–100 % per mode (`docs/sources/pid.md`).
  GTFS-RT alerts and departures later.
  The worker is Rust since 2026-11-21 (`obehy-rt`, `rust/`, `docs/RUST_PORT.md`; its own
  image, `ghcr.io/sap1k/obehy-worker`); the Python worker is deleted. Open: the server on the
  new image, its live CPU and memory, the memory soak in the Linux image.
- **Pin 2026-10-25** (DST fall-back) from the running recorder as the first permanent replay
  corpus.

### 6. Serving schema 5

- **Goal:** a minimal, easy-to-query serving contract before the loader is written. v4 has 30
  relations, keeps rail operational points apart from trips, and spreads realtime keys over seven
  binding relations (JDF `source_call_map`: 16.57M rows, all but 10,209 identity).
- **Design:** JrUtil `contracts/serving-v5.json` (5.0 draft) and `docs/PRODUCTION_CONTRACT.md`:
  19 relations; one `trip_call` sequence including CZPTT railway points (NAD bus parts carry
  none); `source_key`/`call_key` lookups with per-namespace identifier encodings; closed
  enumerations, including the typed JDF feature kinds; feed-prefixed IDs; GTFS-style times; zones
  on route stops with call exceptions; calendars as in v4; lossless typed semantics in
  `service_note`, `assignment` (with CZPTT call ranges), `connection_claim`,
  `travel_restriction`; boarding-point platform/post codes; GTFS projected from the relations.
  Versions are `major.minor`; minors only add.
- **Validation:** a v5 prototype (DuckDB views over the 2026-10-03 v4 packages) ran the
  consumer scenarios. DÚK (CIS line + trip), SŽ (TR id, train number, run timeline at Nový Bor),
  Arriva Express (line + destination + time) each resolve to exactly the trip their dossier
  names. A mixed rail/bus departure board at Česká Lípa hl.n. and a vehicle-detail query
  (schedule, zones, notes, features, restrictions, claims) run as plain joins. The NeTEx mapping
  in `JDF_SEMANTICS.md` finds a home for every fact. Contract fixes found on the way: typed
  kinds, platform codes, CZPTT note ranges, source-qualified namespaces, feed-prefixed IDs, and
  no reserved words (`key`, `method`).
- **Status:** done (2026-10-06). JrUtil writes and validates 5.0 natively (bundle 3): typed JDF
  kinds, CZPTT trip parts with railway points and `call_range` notes, `source_key`/`call_key`,
  GTFS projected from the relations, CZPTT input digest in the manifest. Oběhy accepts serving
  major 5. A full local build produced three valid packages and the realtime replay (§5.1)
  resolves against them; the v4-vs-v5 comparison was dropped (different source data). Supersedes
  §5.2: the CZPTT trip ↔ operational-call link is `trip_call` itself.

### 7. Web frontend

- **Built:** `web/` (Vite, React, Mantine, TanStack Router and Query; types from the API's
  OpenAPI document). The app shell has four tabs: Mapa (home), Odjezdy, Linky, Mimořádnosti.
  Departure and arrival boards come with a time select, stop alerts, day dividers, paging, and
  live, delayed and offline states. A trip opened from a board shows a collapsible timetable
  over the whole run ("Dále jako" where the line changes), then notes, connections and the
  vehicle. Served by the web image (nginx + the app); in development the app proxies to
  obehy.cz. Mapa (home): every vehicle in Czechia on an OpenFreeMap base map in our style,
  drawn by deck.gl into MapLibre's canvas (dots, then line pucks with bearing from z11), gliding
  between answers; fetched by fixed 1° grid cells (a cell at the API's 3000 is split into
  quarters) behind a 5 s nginx micro-cache. On the desktop the map is the base under every
  tab, with the tab's panels over it (board, trip beside it, vehicle), a board's stop and a
  trip's path drawn; the navbar collapses. On the phone a vehicle opens in a bottom sheet
  (peek, 45 %, 70 %). One marker per journey; a vehicle can be followed.
- **Next:**
  - stops and per-release route PMTiles on the map;
  - Linky and Mimořádnosti;
  - the composition strip's check on prod once the proxy list is renamed (below).

## Recent log

- **2026-12-22** — Old versions of the app. `GET /api/v1/app/notice` tells a build what no longer
  works in it (`app-notices-v1.toml`), and the tests hold the API against what every released build asks
  and reads (`data/api/app-releases/`, empty until the first release). README, "Old versions of the app".
- **2026-12-22** — `/api/v1` made lean before the app's release. `POST /trips/match` replaces
  `/journeys/enrich`: the app opens one MOTIS trip at a time and gets the whole Oběhy trip and its
  stops' calls in one answer. `/trips/{trip_id}/{service_date}/live` is what changes on a trip
  already shown. A viewport's vehicles carry what a map draws (no traits, no long line name beside
  a short one); positions are to about a metre, bearings to a degree. Gone, read by no client:
  `live_platform_text`, a vehicle's `sources`, a stop's `domain`, `district` and
  `coordinate_precision`.
- **2026-12-22** — Dependencies brought up to date, and a green push to main now goes live by
  itself (README, "Updates" and "Dependencies"). Python 3.14, Node 26, TypeScript 6, MapLibre
  GL 6; orval generates the web app's API client. CI builds, tries and scans the three images,
  pushes them, and `scripts/promote-images.sh` moves `latest`, which Watchtower follows;
  migrations wait for approval and run when the Python services start. Trivy fails CI on a known
  vulnerability with a fix; no version younger than 7 days goes in, security fixes aside.
  The server runs PostgreSQL 18 with PostGIS 3.7, upgraded in place with `pg_upgrade --link`
  (the script is in git history, `deploy/upgrade-postgres-18.sh`); the development database is
  recreated empty.
- **2026-12-20** — The worker follows in-seat runs on every mode (`docs/TRIP_LINKS.md`). Runs
  are now built from trip links: `static.trip_link`, which is derived on load and in migration
  0034. A link is an in-seat transfer or a later part of a train path. The API's chain and the
  worker's index walk the links by one rule: per trip, the linked trip of the lowest rank that
  runs that day; a tie anywhere makes the run unknown. A bus that goes on as another line
  (001398 → 360) is now one journey whichever part a source names. Each part keeps its own key
  in history (a part without one is the run's) and its own stop sequence in GTFS-RT. A train going on in seat as another path
  (S31 → S2 at Nymburk) is one run too, still keyed by its first path and known as the train.
  Train paths are unchanged: the 107 pinned corpus journeys give the same stream. One rule now picks which vehicles stand for a journey; only a
  train stands as its lead under the train's own ID. Learned links can come later through the
  same table (`source = learned`, kind `vehicle` for circulations).

- **2026-12-17** — Boards and About. A departure's vias are named as a printed board names them
  (`board_ways.sql`): another town by its name alone, a stop in the board's or the trip end's
  town without the town, so they fit one line ("přes Drhovle – Čížová – Budějovická"). The web
  board puts its rows on one grid, each column as wide as its widest row, the vias on a line of
  their own and the bus's internal number gone (a train's stays); the app's board gives vias
  their own line too. About's "Postaveno na" became "Statická data": the ministry and Správa
  železnic for the national timetables, PID, IDS JMK and DELFI for the rest, as one-colour
  logos. The navbar's collapse button no longer vanishes in the light scheme.

- **2026-12-17** — In-seat runs both ways and on every mode. A trip's run (`include=run`) was
  only the parts after it and only a train path's: opened on a later part, the web and the app
  never showed the part before, and a bus running on as another line (001398 → 360) showed
  nothing. The API now follows in-seat transfers (type 4) both ways, falling back to a train
  path's next part (replacement buses are no in-seat transfer), each part only if it runs on
  the date (`api/sql/trip_chain.sql`, indexes in migration 0033). `run.start` says where the
  trip itself starts, which the web and the app anchor on; the parts before it show above
  (web: behind "Předchozí zastávky"; app: quiet, outside the ridden stretch), and the app now
  shows where the run goes on as another line, as the web does. The web breaks long stop
  names and headsigns after a comma (a zero-width space added at display, never in the data).

- **2026-12-17** — DELFI buses into Czechia, Phase 1 (static). German and Polish bus lines that
  call in Czechia and are not in the CIS export now enter the Oběhy package from DELFI's own GTFS
  (Mobility Database mdb-3215, which the 001398 through run now uses too). Against the
  16.12 export, DELFI's cross-border buses turned out to be almost all national data: the Czech
  licences (Karlovy Vary 5124xx, ČSAD Liberec, RVD 398), FlixBus and rail replacement. So the
  lines are a reviewed list (`jrunify-ext-geodata/delfi/cross-border-v1.toml`), five of them
  for now: Bus 599 Furth – Domažlice / Lohberg, OVPS 217 Rosenthal – Petrovice – Bahratal,
  Karpacz 74003 – Pec pod Sněžkou and the Sebnitz town buses 155 and T. jrutil-rs adds their
  trips as the source's own (OVL-R137: DELFI owns no national line), puts their Czech stops on
  the national places (OVL-R139 folds DELFI's ASCII names; three reviewed overrides) and keys
  every DELFI trip by its trip ID only (OVL-R138, THRU-R008; contract 5.5
  `delfi:gtfs_trip_id`), ready for DELFI's TripUpdates. A bounded build (617 JDF batches near
  the border): 27 trips added, 45 of 45 Czech stops on national places, through runs unchanged
  (76 paired), package valid. Next: Phase 2, DELFI TripUpdates in the worker, on go.
  The six PID stop overrides, dated to GVD 2026, had lapsed unseen at the 13.12 change; they
  are open-ended now (station identities), and jrutil-rs warns of any override row outside a
  build's dates (`stop_override_out_of_horizon`).

- **2026-12-17** — Through runs. Line 001398 (Teplice – Altenberg – Dresden, new for GVD 2027) is
  missing from the CIS export, so its batch is written by hand from the timetable PDF
  (`jrunify-ext-geodata/jdf-curated/001398`). The bus runs as DÚK 398 to Altenberg and as VVO 360
  on to Dresden. jrutil-rs THRU-R001–R007 cut it at Altenberg Bahnhof, take the 360 part from
  DELFI and link the two in seat. Where RVSOE splits a run at Dippoldiswalde (an articulated bus
  to Dresden), the 360 part is DELFI's two buses with a timed change. `obehy build` packs the
  curated batches and fetches DELFI cut to the runs file's lines. A scan of DELFI found more
  German lines into CZ that change number at a German terminus (VGV 24 → 90, VVO 155/156 → 237,
  …). None is a JDF line, so they need nothing here.

- **2026-12-16** — DÚK cancellations and alerts stay recorded only. A capture of 12-15/16 shows
  the cancellations are entered at or after the trip's scheduled end and withdrawn when a late bus
  turns up (DUK-Q25), and no incident alert yet. A channel can now keep its raw archive longer than
  its source (`raw_days` in the manifest, read by `obehy jobs nightly`); `duk` keeps both two
  weeks. fmt, clippy, Rust and Python unit tests, the jobs DB tests pass. Next: re-decide on a
  two-week capture.
- **2026-12-16** — MPV net: IDOL, JIKORD and Zlín buses were missing (0 of 436 on prod, ODIS
  whole): those portals append a 23rd field to bus records and the decoder took exactly 22
  (MPVNET-Q12). Every layout takes `min_fields` (22, trains 12); decode v5. The worker
  writes `rt.source_health` again (never written since the Rust port), now with each channel's
  entities and drops by the missing required value (migration 0032), shown in
  `/debug/realtime/sources`. Today's four live payloads: 436 buses dropped before, 0 after. fmt,
  clippy, Rust and Python unit tests, the debug DB tests pass. Next: watch `dropped` after deploy.
- **2026-12-09** — DÚK from TMD (SOAP, the new `xml` reader; `docs/sources/duk.md`): buses and
  trains as before, plus cancelled trips and alerts, both recorded only until a few weekdays have
  shown what they mean (DUK-Q23, Q25). The city buses stay on DCÚK's list as the source `dcuk`,
  vehicles named `UL813`/`TP315`; policy v21. TMD's stops matched to ours (3,290 of 3,504,
  `duk-stops.csv`) for the alerts; migration 0031 lets an alert name our own stop. Pinned corpus
  streams rewritten (the policy version, the `dcuk` `physical_vehicles` row). fmt, clippy, Rust
  and Python unit tests pass, a 70 s live recording without errors; database tests skipped. The
  warm replay of the first start cannot decode the polls archived as `duk` before the switch.
  Next: the recorded cancellations and alerts.
- **2026-12-09** — API: boards say where an arrival comes from and the main stops a trip goes by
  (`origin`, `via`); `/stops?q=` ranks by how busy a stop is (`location_mode.calls`, migration
  0030, a few minutes on prod) and takes `near`; trip history counts on time by shown minutes
  like a board, names only real vehicles and leaves the calls out (`include=calls`). Unit, DB
  and vitest pass; speed and ranking on the national release not yet seen. Deploy before the
  app that sends `q` with `near`.
- **2026-11-27** — IDS JMK vehicles are no longer followed as oběhy (`[vehicles] physical`
  false): the GTFS-RT names trips too unreliably (IDSJMK-Q9). Positions, binding and alerts are
  unchanged. The map's API would bind literally (`docs/sources/ids-jmk.md`); KORDIS JMK is to be
  asked for access. Checked: worker and unit tests; the corpus streams rewritten (ids-jmk's
  `physical_vehicles` row, and the header's policy version, left at 19 since f5d89fa).
  Remains: delete ids-jmk's rows from `history.vehicle_assignment` on the server.
- **2026-11-25** — The 2026-11-24 manual build (f5f2a3c) compiled but could not publish: GitHub
  answered 403 to the release tag because main's workflow files had changed during the build.
  CI now reserves the tag `build-<run id>` at job start (`obehy build --run-id`), publishes
  onto it and drops it if the run fails. Checked: unit tests, lint; no build run.
- **2026-11-24** — Nothing comes from the F# JrUtil any more. The gazetteers moved to
  `jrunify-ext-geodata/gazetteer` (byte-identical to JrUtil's `jrutil/data`) and are read there;
  `[paths] gazetteer_dir` is gone and unknown `[paths]` keys are an error. The route-shapes
  companion moved to jrutil-rs (`route-shapes/`, same source hash); CI downloads its release
  from jrutil-rs and no longer checks out JrUtil. Checked: unit tests; no build run.
- **2026-11-24** — IDS JMK trains bind (IDSJMK-Q1). jrutil-rs OVL-R132 keys each IDS JMK rail
  trip ID (`ids-jmk:gtfs_trip_line_course`) on czptt to the train numbered by its `api.txt`
  course, on the dates its line/course runs; `obehy build` names the IDS JMK feed in
  `[[czptt.train_keys]]`. A channel's new `trip_key_feed` sends an observation to the feed whose
  static data holds its trip key (`Runner::route`; a trip-less one follows its vehicle), so
  `ids-jmk` feeds and is live on jdf and czptt. On a slice of the CZPTT trains of IDS JMK's
  numbers, 3,523 of 3,526 rail trip IDs keyed; a 10-minute recording replayed on it:
  103 of 116 rail key groups bound on czptt (none before), 2 `ambiguous` (R 1132 has two
  CZPTT trips on that Tuesday), 11 `not_in_service` (units naming a morning trip); every road
  group stayed on jdf. fmt, clippy, Rust and Python unit tests pass in both repositories; database
  tests skipped; needs a release built with OVL-R132 (jrutil-rs cbbfd65).
- **2026-11-24** — New source IDS JMK (`ids-jmk`, KORDIS JMK GTFS-RT; `docs/sources/ids-jmk.md`)
  on jdf: positions keyed by the IDS JMK GTFS trip ID, no delays (none in the feed), and its
  alerts. GTFS-RT is decoded by two generic code decoders over typed protobuf:
  `gtfs-rt-vehicles` and `gtfs-rt-alerts`, which replaces `pid-alerts` (PID output unchanged;
  the manifest names the key namespaces). A 10-minute recording replayed against release
  `20261124T070233Z`: 380 of 547 non-rail key groups bound; 131 more name a sibling calendar
  variant of today's trip (IDSJMK-Q9), and 167 rail groups have no key (IDSJMK-Q1). Q9 is
  keyed by `ids-jmk:gtfs_trip_line_course` (serving 5.3, jrutil-rs OVL-R131: a trip ID names
  every trip of its line/course): on the golden slice 378 groups bind instead of 279, the same
  trips plus 99, none ambiguous. Needs a release built with OVL-R131; rail still waits.
  Pinned corpus streams rewritten (the `ids-jmk` `physical_vehicles` row). fmt, clippy, Rust
  and Python unit tests pass; not run on the server.
- **2026-11-22** — `obehy build` switched to jrutil-rs: one `jrutil build` over a written
  specification (`src/obehy/static_build.py`) replaces the F# stages, the Python filtered feed
  and the osmium demand clip; `[paths] gazetteer_dir` is new, `--memory-budget` and
  `--czptt-operational-points` are gone, `release.json` records `compiler` instead of `policy`.
  Unit tests, ruff, pyright and import contracts pass; no real build run yet.
- **2026-11-21** — Oběhy pegged PostgreSQL and never loaded. Since Phase 3, `vehicle_chains.sql`
  joined `history.journey_latest` as a plain view, and the planner hash-joined every journey and
  schedule revision; on prod, polls stacked minutes-long queries. It is now a `LATERAL … LIMIT 1`
  primary-key lookup per journey. API queries are cancelled after `[queries] statement_timeout_s`
  (20 s) and answer 503. DB oběhy tests pass; prod plan not re-checked before the deploy.
- **2026-11-21** — Two new sources, IREDO and IDSOK (one vendor's map payload; CIS line + trip on
  jdf, train number on czptt; no vehicle identity, so not physical; `hhmmss` times; dossiers
  `docs/sources/{iredo,idsok}.md`). They went live without a record-first phase: decode fixtures
  and a 3-minute recording replayed at facts level. MPV net trains are live, and policy v19
  ranks MPV net, IREDO and IDSOK positions before SŽ. MPV net city buses (DPO, DSZO; MPVNET-Q3)
  are bound keylessly by line and next stop's scheduled minute, which names the trip whatever
  the destination says (MPVNET-Q10 town-less names, Q11 terminal destinations). Replay
  2026-10-12 07:00–07:30: 605/629 city vehicle groups bound (median 0 min), trains 383/383
  running key groups, regional buses unchanged (2,792/2,837). Pinned corpus and compare streams
  rewritten (header, the new sources' `physical_vehicles` rows, MPV net's new facts). Not
  checked: IREDO/IDSOK against a release, the server.
- **2026-11-21** — Rust worker simplified: the Python parity emulation went (`obehy_core::py`,
  `timedelta` half-even rounding, CPython `hypot`, the UCRT `pow` workaround, GEOS/PROJ quirks,
  the vendored tzdata, the hand-written `json.loads` and `html.parser`, insertion-ordered core
  state, the parity fixtures and examples, `obehy rt compare-diff`); facts JSON is serde. Pinned
  streams rewritten from Rust (same records; differences are rounding, last digits and SŽ
  positions outside Czechia's Křovák area, ≤1 m). CI: one Linux Rust job. fmt, clippy, all
  Rust tests (database tests included) and the Python unit checks pass; not run live.
- **2026-11-21** — The realtime worker in Rust, and the switch (docs/RUST_PORT.md). R0–R8:
  `obehy-core`, `obehy-sources`, `obehy-rt` (worker, record, replay, warm, bench, compare),
  byte-identical to the Python worker on the facts and output harness (four windows, 106
  corpus streams), the store, warm start and a worker-vs-replay database check; core 15–18×,
  warm start 42–62× faster. Switch: the Python worker, connectors, harness and their tests
  deleted; manifests and SQL moved to `src/obehy/data/realtime/{sources,sql}/`; `obehy rt`
  keeps `report --from-stream`, `compare-diff`, `check-gtfs-rt`, `corpus pin`, and `obehy jobs`
  stays; compose's `realtime` runs the worker image, CI publishes it. API and jobs DB tests
  write the worker's rows with SQL; diagnostics tests use hand-written streams; Rust fixtures
  frozen. Validated: Python unit and DB tests, ruff, pyright, lint-imports; cargo fmt, clippy,
  test (DB tests included). Not checked: `docker build` (no Docker locally), the server on the
  new image.

- **2026-11-21** — R0 items 5 and 3 (docs/RUST_PORT.md). The replay diagnostics (`report.json`:
  counts, key groups, predictors, keyless, `--quality`) read the output stream, not the core:
  `replay_report.py` consumes canonical records, `obehy rt report --from-stream` makes the same
  report from a file (Rust's later). New records, only when asked (`compare --diagnostics`,
  `--quality`): `poll`, `predictor_sample`, `journey_sample` (exact floats), emitted by
  `emit/samples.py`; an import-linter contract keeps the diagnostics off the core. `obehy rt
  bench --from-files` times the worker path without a database (rows made and dropped).
  Validated: report.json byte-identical before/after, in process and from a stream file, on
  DÚK+SŽ+Arriva 2026-10-06 07:00-07:20 and PID 2026-10-15 07:00-07:10, with and without
  `--quality`; compare references and corpus streams unchanged; unit and DB tests pass.
  Baseline in RUST_PORT "Speed" (PID core about 1 ms per observation, estimates the largest
  phase). Bench and warm start ran from files: the test database's disk is full (a release load
  failed), so database reads are not measured.

- **2026-11-21** — R0 item 1 (docs/RUST_PORT.md): `obehy rt compare --level facts|output` writes a
  window's decoded facts or everything the worker would write (effects, the writer's rows,
  state tables, decoded GTFS-RT) as canonical JSON lines (`realtime/canonical.py`), with
  `--check` / `obehy rt compare-diff`. `Writer` now builds rows and a `Store` writes them
  (`emit/sql_store.py`, or `emit/recording.py` for the harness). References: short windows in
  `tests/realtime/compare/`, the 106 corpus journeys in `tests/golden/corpus-stream/` (unit
  test), full hours in `data/compare/` (`tests/realtime/compare_windows.py`). Validated: SQL call
  log of a DÚK and an SŽ window identical before and after; `rt replay` report and GTFS-RT
  identical; output independent of the hash seed; DB tests pass on the test database.

- **2026-11-21** — The realtime index loads only trips that run on its loaded dates. A key names
  every variant in the timetable year, and the worker used to load them all: on SŽ at noon
  23,260 trips for 1,220 live journeys, about 3x a fresh process's index, which is how the
  worker's memory grew to about twice a restarted one's. Now each named trip's service is
  recorded and the variant loads when a date it runs on is (`Index.trip_services`,
  `running_trip`); 5,353 trips, Python heap 466 -> 212 MB. Validated: replays of SŽ
  2026-10-10 18:00 to 10-11 08:00 and PID 2026-10-15 06:00-08:00 give identical reports and
  byte-identical GTFS-RT; unit, golden, index parity and replay DB tests pass. Not yet seen on
  the production worker. `gc.freeze()` was ruled out (no cycles in a dropped runtime).

- **2026-11-20** — Client logic moved into the API (cleanup phase 5). Calls say whether they are
  passed and trips their next call; `include=run` merges a rail run's later parts and lists the
  alerts it shows (the web no longer fetches each part). Compositions come with stretches, cab
  ends, partial vehicles and where the rider is (`api/formations.py`; the web's and the app's
  copies gone). Notes come grouped in print order (`codes-v1.toml` `[signs]`, from the web's
  pictogram table), boards with `step_free` and their banner alerts, and fill their page from
  90 up to 360 minutes; history defaults to every kept day. Oběhy come as rows per vehicle,
  companies grouped, the top source picked (the web lays the bars out from the service date's
  noon less 12 h, so a clock-change day lines up). Colours `#RRGGBB`, plates as written,
  vehicle display names (`api/labels.py`); map labels and timeline bars stay the web's. Enrich
  says which MOTIS stop is which call by stop key (the app's matching by name gone). Each moved
  rule's web tests were ported to Python. Validated: Python unit and DB (910), web
  typecheck/lint/tests/build, app tests/lint/debug build. Not checked in a browser or on a
  phone. Stays client-side on purpose: wording, tones, layout, the "position N min old" label
  and the app's MOTIS-driven progress.
- **2026-11-20** — The API decides once what clients worked out each on their own. One resolver
  (`api/resolve.py`) maps trip + date to its feed and journey keys, source keys to a trip and
  gone trip IDs to their journey (seven queries and three ambiguity checks before). One delay
  rule (`api/punctuality.py`, bands in `api-v1.toml` `[punctuality]`): `delay_min` (shown
  minutes) and `punctuality` on boards, trip calls, a trip's realtime, vehicles, line trips and
  history (replacing `delay_s`; a source's own is `reported_delay_s`); history's on-time shares
  use the same band. One trip assembly for a trip page and an enriched leg; boards take their
  vehicle from `trip_vehicles.sql` like every other answer (so `physical`/`followed_as` are set
  there too); `rt.trip_current` (migration 0028) is the one "trip's current realtime" for
  boards, trips and line trips. `HistoryDay.vehicles` (a copy of `worked_by`) is gone. Web: tone
  and wording only, its own bands and `minutesBetween` gone; app: reads `delay_min`, judges
  MOTIS times by the API's bands (late from +3, was +1) in shown minutes. Validated: unit, DB
  (108), web typecheck/lint/tests/build, app tests/lint/debug build. Not checked: the web in a
  browser and the app on a phone (no dev data).
- **2026-11-20** — One vehicle identity in history (migration 0027). The worker writes each
  assignment's `vehicle_id` as the live map names the report (registry key, stated plate,
  co-located partner; a rail run's unit, not its train), so a plate-bound bus's history and
  oběhy are under its registry ID; `history.vehicle_of` is gone (past rows backfilled by its
  rule). Vehicle days group by vehicle (two sources' sightings of one journey count once).
  Physical-vehicle policy is one table (`rt.physical_vehicles`, written by the writer from the
  manifests) read through `rt.is_physical` by every query; `api/physical.py` and its four SQL
  copies are gone. `history.journey_latest` replaces the latest-schedule joins. `vehicle_day`
  (never read) and `obehy jobs vehicle-day` are gone. A composition answered from a trip's last
  call no longer shows on that trip (a run's next part shares its train number). Validated:
  unit and DB tests (test database); 0027 took 75 s on 1 M synthetic assignments (21 days at
  PID volume) with tests running alongside; no dev data to time it on. Not yet: shared current-trip/vehicle views and the API
  resolver (Phase 4).
- **2026-11-20** — Realtime core cleaned for the Rust port: one rule per concept (policy v18).
  The published journey delay is the lateness the predictions start from (was the source's
  reported delay: an Arriva bus 44 min late by GPS showed +5); "passed" is one rule
  (`Instance.left_index`), stored per call and read by the lookup view; one journey-key rule
  (`[journey]`, compositions now keyed by train number like history); GTFS-RT names vehicles as
  the API; assignments record keyed/inferred; connectors share their decoding (one CIS key
  form) and declare floored minutes in the manifest (SŽ, Arriva); replay processes only live
  feeds unless `--all-feeds`, with the manifests' semantics; one simulated clock. Validated: unit
  tests; 106-journey corpus goldens (new, `tests/golden/corpus`): no history event, lifecycle or
  binding changed, published delay moved in 103 (median 20 s); file replays 2026-10-15 PID and
  2026-10-06 DÚK/SŽ/Arriva 07-08 against the old core: GTFS-RT identical but one Arriva trip
  (+30 s). Compositions now leave with their history day (nightly and the disk guard), which
  also clears the rows of the old `czptt:tr` key. DB tests: 107 of 108 passed after the push;
  the composition broker test caught a run's next part lending its formation to the part
  before, fixed in 0027 (below).
- **2026-11-20** — Delay history over a segment is the API's (`api/segments.py`):
  `/trips/{id}/history?from=&to=` gives each day's run (start, end, worst and every call's delay
  as the rider meets it, a run lost near either end counted by the nearest measured delay,
  flagged estimated) and the summary (runs, on-time share by the API's band, median, p90); an
  unknown `from`/`to` falls back to the journey's first/last stop. The web only words and
  colours it (its on-time share used the boards' minute bands, now the API's −60…+179 s). The
  native app can read the same. Unit and web tests pass; the DB API test was updated but not run.
- **2026-11-20** — First and last stops at terminals (policy v17). Stands lie up to a few hundred
  m from a first or last stop's coordinates, often off the path: a vehicle standing within
  `terminal_radius_m` (400) is at the stop, before any reading too (start rule, origin
  departure from the stand, terminus arrival at the final standstill when the journey ends); a
  vehicle lost short of its terminus is inferred from the final leg's lateness only. Arriva
  Express 2026-10-11/12: first stops without a time 27 → 3 of 99, last stops with one 56 → 68 of
  101, lost near the end 14 → 10. PID 07:00-08:00: buses ended with a last-stop time 2738/2835 →
  2817/2893, lost near the end 14 → 10. DÚK 2026-10-06 05:30-08:30: 906 → 929, 24 → 19.
  Accuracy unchanged. The web delay summary counts a run without a time at the segment's end by
  its last measured delay, flagged estimated (the native app needs the same). Unit and web tests
  pass; no database checks.
- **2026-11-20** — One estimate for every mode (policy v16). Rail runs lose their own branch in
  `estimate_all` and the timeline's `run` forks: lateness, source anchors, running times, the
  chain, stop presence (fixes as precise as GPS) and ordering repair apply to all; the floor at
  now is per mode (`floor_fresh_s`, rail 0). Rail replay 2026-10-06 05:30-08:30 (DÚK + SŽ map):
  trains next stop 95.7/−13.8 → 95.4/−12.6 s, third 135.5/−66.4 → 134.6/−60.3 s, flicker 1.21 →
  1.15; DÚK buses unchanged; rail-replacement buses now follow bus rules. Bus arrivals: median
  next-stop error −2 s (p10/p90 −87/+48 s); the −21 s mean is a tail of buses losing minutes
  after the prediction. Charging unseen time on a leg moved every prediction ~4 s and added 7 %
  flicker, rejected; the tail needs running times by time of day (history). `--quality` now
  splits the next call by position and fix age and gives error quantiles.
- **2026-11-20** — Road predictions as one feasible chain (BASE_PLAN 20.5). A predicted
  departure from a stop without a timetabled dwell is `dwell_credit_s` after its arrival; an
  arrival is never sooner than the previous departure plus the hop's least drive (running time
  now less that dwell, at least the hop at top speed; `runtimes.minimum_drives`); the chain runs
  on fix-anchored times, never the floor at now (carrying that doubled flicker on the corpus).
  PID peak: stops in a row shown leaving together 23,497 → 11; bus departure MAE/bias next stop
  61/−55 → 51/−31 s, third 79/−62 → 67/−32 s; tram 35/−34 → 25/−12 s; arrivals and flicker
  about unchanged. Rail unchanged. Next: journeys lost near their terminus (315 buses on the peak
  end without a last-stop time), bus arrivals still ~20 s early.
- **2026-11-20** — Stop presence (`timeline/stops.py`, BASE_PLAN 20.4). A road vehicle's fixes
  within the departure margin of a stop bound its events whatever the reading makes of them:
  arrival no later than the first fix there, no departure while the newest fix is still there,
  departure between the last fix there and the first away (shown as soon as it is seen away);
  a departure crossed on the first fix back from off the path waits a fix (a stop reached from
  its far side). PID peak 06:45-09:00: bus shown departures moving after the fact 8,573 →
  1,740, departures while still at the stop 1,678 → 678 (tram 71 → 13); accuracy and flicker
  unchanged. Corpus and unit tests pass; departures still predicted ~55 s early (step 2).
- **2026-11-20** — Replay and fixtures without a database. `obehy rt replay --from-files` reads a
  fetched release's serving parquet (`realtime/index_files.py`, the same `IndexLoader` behind a
  row source; recorded queries identical before and after, trips and calls equal to the SQL-built
  trace fixtures). `--quality` adds checks against raw fixes (`realtime/quality_checks.py`:
  departures while still at the stop, stood without dwell, shown departures moving, stops in a
  row leaving together, lost near the end) and departure accuracy. `tests/realtime/corpus.py`
  builds 106 real journeys (PID, DÚK, DPMD, MPVnet, SŽ map, Arriva; city, regional and
  long-distance buses, trams, trolleybuses, metro, ferry, trains) in about 2 min and benches the
  core over them in about 5 s; each runs as a unit test. PID peak baseline (06:45-09:00): bus
  departures predicted −55…−62 s early, 1,678 of 86,420 timed while still at the stop. Known: one
  SŽ train's minute point time lands 5 s before the previous crossing (xfail).
- **2026-11-07** — Buses at stops without a timetabled dwell. With one fix at the stop, the
  departure was placed on that fix (the time not seen went all to the leg), early by the whole
  dwell, and the predicted departure was the fix too. Now a fix inside a stop's zone stands
  for a typical dwell (`dwell_credit_s`, shared with the bracket's other end when that is at
  such a stop, at most what the timetable leaves unexplained): the departure goes that long
  after it, the arrival that long before the first fix there. A predicted departure is never
  before the last fix there, nor a typical dwell after the arrival; the lateness carried on is
  unchanged (the timetable's minute already holds that dwell). Rail runs unchanged. History
  intervals are the fixes as before. Unit tests pass; no replay (no dev database), so the bus
  bias effect is unmeasured and the pinned-corpus golden digests need regenerating.
- **2026-11-02** — `POST /api/v1/journeys/enrich` for the native app: MOTIS leg trip IDs
  (`{service date}_{GTFS time}_{tag}_{trip_id}`) resolve to Oběhy trips with realtime, vehicles,
  alerts and the leg's calls. Tags are configured per instance (`data/api/motis-datasets-v1.toml`:
  Transitous `cz-CZPTT`, `cz-JDF-merged`, `cz-PID`, `cz-IDS-JMK`; motis.obehy.cz `czptt`, `jdf`);
  our own IDs resolve directly, PID/IDS JMK by source key, older timetable versions through
  history. Checked live: Transitous CZPTT, filtered-JDF, PID and IDS JMK IDs all resolve on
  obehy.cz. Unit and DB tests pass; pinned corpus not run.
- **2026-11-02** — Repeated stops and gaps in history. The core places each call at its post
  when that is known exactly (every one of the 64 790 back-to-back visits of one stop place in
  the release has one): a bus serving three distant posts in a row no longer waits at the
  first with its delay climbing, then jumps; calls in a row at one point are one dwell. The web
  opens a board's trip at the row's own call (`poradi`). History records `inferred` events
  (policy v15): a stop passed out of sight when the lateness either side agrees within 2 min,
  the origin's departure just before the first fix and the terminus arrival just after the
  last (within 3 min of timetable), and a keyless journey's events from before continuity
  confirmed it (they were dropped). The API marks them (`arrival_estimated`,
  `departure_estimated`) and the history dialog shows them with "~". Not done: the map's
  stop markers still key by stop place.
- **2026-11-02** — Raw archive kept per source (policy v14): yesterday and today, SŽ station
  boards 14 days. The server ran out of room again: raw was about 1.1 GB a day (PID half of
  it), not 0.6, so the guard held 6 GB free while a release's CZPTT load needed 8 GB and the
  release stayed half-loaded. Nothing live reads the archive; replay windows and corpora
  must be pinned within two days now. Unit tests pass; sizes on the server after deploy.
- **2026-10-31** — Compositions in the web, ČD asked live. One proxy pool for every proxied
  channel (`proxied = true` in the manifest; `OBEHY_EGRESS_PROXY_LIST_FILE` or
  `[realtime.egress] proxy_list_file` replaces the per-source `OBEHY_EGRESS_SZ_…`); ČD's lookup
  goes through it. A lookup declares the trips and days it answers for (`applies`: ČD's own
  trains, a day around today); the broker refuses others before `plan`, and a trip carries
  `composition: bool` so the web asks only there. ČD asked for nine trains on dev through the
  real flow (60–400 ms each): front-first order, an InterPanter as one entry per car, through
  coaches as objects (CD-Q5), empty answers (CD-Q6), ten more service codes on the vocabulary.
  Web: *Řazení vlaku* above the timetable (coaches front first, classes, feature icons, through
  coaches; a coach's detail on a tap; segments where coaches join or leave; hidden while ČD has
  nothing). SŽ map polled through the renamed pool. Not checked: segment buttons on a real
  train (no live answer split one); prod needs the proxy list setting renamed.
- **2026-10-31** — Oběhy rework. History keeps a journey's line as it ran (migration 0026:
  `route_id`, mode, agency on each schedule snapshot, backfilled by key with a fingerprint
  check; 100 % on dev's two days), and circulation scopes read it instead of the active
  release, so past days keep their lines. Per-source, per-mode `[vehicles] physical` in the
  manifests (PID metro and rail, MPVnet/DÚK/SŽ rail off) hides generated vehicle IDs from
  oběhy and their links. `circulations?source_vehicle_id=` scopes one vehicle; trip vehicles
  carry `followed_as`, history days `worked_by`. Web: one row per vehicle (chains joined, the
  break dashed), zoom (buttons, ctrl+wheel, pinch; kept per viewer), a progress bar and dimmed
  old answer while loading, *Historie zpoždění* replaces *Jak jezdí* (days over an Odkud–Kam
  segment, 21 days), Oběhy left the nav (links under the trip's vehicle and the vehicle panel).
  DPP's day on dev 1.1–1.9 s. Not checked: the backfill on prod's 21 days; the Linky page is a
  placeholder, so it has no *Oběhy linky* link yet.
- **2026-10-30** — Web: a trip's *Jak jezdí* dialog (per-stop range bars: median, 9 in 10,
  worst, over the on-time band) and an *Oběhy* page (`/obehy`): a source's vehicles on a date
  as a day timeline, a row per chain (each journey its line and its ends, shortened as a
  headsign; rows by fleet number and model where the registry profile knows the vehicle, else
  its source ID; a journey's details in a popover), scoped by companies (grouped
  by name) and modes or by a
  line, with a vehicle filter; linked from the trip (*Oběhy linky*) and vehicle (*Oběhy dne*)
  panels. API: `circulations` and `circulations/scopes` (sources, companies, modes, the day's
  lines; the line picker offers only those). Dev DB:
  DPP's whole PID day (1566 vehicles) 1.7 s, 1.7 MB raw; DÚK's largest company 0.5 s. Checked
  in the browser at desktop and 375 px, dark and light; the dialog's bars with stubbed data
  (dev has no recorded stop times).
- **2026-10-30** — API made coherent before the GUI grows. History moved under the trip
  (`trips/<id>/history`, the journey key history recorded it under, every trip ID it had),
  with per-stop on-time share, median, p90 and worst delay in place of the line's mean
  (`lines/…/punctuality` and `journeys/…` removed). `lines/<id>/timetable[?date=]` is the
  printed JŘ: per direction one merged stop order (no trip dropped), each trip a column with its
  codes, notes, calendar text and `service_id` (dates in `calendars`), arrival/departure,
  boarding, flags and passes. Oběhy served as observed: `vehicles/<id>/days` and
  `trips/…/circulation` (plus the feed's block, PID's only), cut live by the nightly job's own
  rule, now `history.vehicle_chains` (migration 0025; job output identical on both dev dates).
  Dev DB: S9 timetable 1.0 s, 795 KiB raw (nginx gzips); circulation 1 s. Not yet: learned
  tours (history under plate-bound registry IDs since 2026-11-20).
- **2026-10-30** — Station pairing is decided once per release at activation
  (`release/pairing.py`, policy `data/stops/station-pairing-v1.toml`, migration 0024) into
  `control.station_pairing`, read through `active.stop_group`; search groups in SQL with exact
  pages. Ties (two candidates within 40 m) stay ungrouped and are listed at
  `/debug/station-pairing`; curated overrides (`ref import station-pairs`) force or split pairs,
  and importing them re-pairs the active release whenever its pairing is not current (after
  deploying 0024 or a policy change, import again). Dev DB: pairing 7.5 s, 906 named + 950 nearest pairs, 60
  ambiguous (e.g. Kroměříž: "Nádraží" 135 m vs "aut.nádr." 143 m), 829 with nothing within
  400 m. Search shows the stop found with its group's other stop under it; the board is named
  after the stop opened and lists the stops it shows; search's `modes` are the stop's own. Unit,
  API and stop-group DB tests pass. Next: settle the ambiguous ones in
  `jrunify-ext-geodata/stops/station-pairs.csv`.
- **2026-10-27** — Stop search shows each stop's modes (`static.location_mode`, derived at
  load; migration 0023 backfills loaded releases, 80 s on the dev DB; a station's NAD buses
  left out). A railway station and the stop in front of it are one search result and one board
  (`stop_groups.sql`: of the served stops within 400 m, the nearest of the 3 nearest whose name
  says station, else the nearest; the same group from either side; `?group=true` on the stop
  boards, `jen=` on the web filters to one stop). Unit, DB (`test_stop_groups.py`) and vitest
  pass; real pairs checked on the dev DB (Kolín, Brno hl.n., Smíchov, Olomouc, Ústí) and the
  board in the browser against the local API. The map does not group.
- **2026-10-25** — Trip notes read from `features` and show the spec signs (JDF 1.11 Tabulka
  pevných kódů, KADR číselníky 2.16) with their texts in print order (KADR Priorita; days X,
  1–7, +), JDF fixed codes included; no KADR názvy ("dvojka"). Central notes 10, 12 and 44 read
  without the train-category prefix (`reads` in `codes-v1.toml`; `source_code.text` stays
  official). Signs come in tiers: plain ones (wifi, power, bikes, classes, step-free, …) as
  the sign alone, ones that change the ride with their text, the rest and all texts on
  request. Board rows carry the timetable's `wheelchair` (board.sql), shown until a known
  vehicle says otherwise; in a trip it is a notes badge (detail in the legend). Unit, vitest and the board DB tests pass;
  checked in the browser against prod (board marks need the API deploy: the dev DB lacks
  migrations 0021/0022, so no local run).
- **2026-10-25** — Vehicle identity and source fusion (migrations 0021, 0022). The map drew a
  vehicle back on a refresh: positions carry their own fix time (`position_at`; the SŽ map's
  document clock moved on unchanged entries, older fixes replaced newer ones), the map keeps a
  newer fix over an older answer and browsers no longer cache realtime answers (nginx 5 s via
  X-Accel-Expires). A train is one vehicle, `train:<number>` (API and GTFS-RT), changing where
  the run's number does; co-located pairs join transitively and keep their ID. Every source's
  newer fix feeds the tracker (a lagging one is dropped while a better source is fresh), the
  map draws one source kept while fresh, never back. A 2 h DÚK + SŽ probe (2026-10-06 06-08,
  1,733 trains, worker path without DB writes): trains under several IDs 149 → 0, shown
  identity flips 313 → 4, backward moves over 100 m 665 → 1. Unit, DB and web tests pass. Not
  measured: prediction accuracy (`--quality`; the delay rule now prefers SŽ `de` only while
  newer than the last GPS fix) and buses with several sources; CZPTT runs have no shape, so
  trains are drawn at the shown source's fix, not snapped.

- **2026-10-24** — Disk bounds for the 64 GB server, which filled every few days (measured:
  `rt.observation` about 10 GB a day held up to 2.5 days, two timetable copies of 7.5 GB plus a
  third while loading, history about 1.15 GB a day never deleted). Policy v13: observations in
  hourly partitions dropped after 8 h by the new `obehy jobs hourly`; history slimmed (migration
  0020: `journey_id`, `history.term`, enum event types; on a synthetic PID day 43% of the
  bytes, migrated in 46 s, so October takes some minutes) and partitioned per service date, kept
  21 days (API `history.max_days` 21); releases keep no predecessor and load only with room
  (`--check-room`); a disk guard deletes the oldest raw then history days below 6 GB free. Unit
  and DB tests (migration of old-shape rows, writer, API, retention, guard) pass; sizes on the
  server are to be read after deploy.
- **2026-10-23** — Map: vehicle pucks drawn as black squares on dots → pucks (Exynos 2400e,
  Xclipse). Cause: the puck atlas only grew (every puck seen, at every zoom) past the GPU's
  texture limit (8192 px there), so no texture was made and every icon sampled black. The atlas
  now holds the pucks shown (street zoom or the selection) and starts over within 4096 px.
  Reproduced in headless Chromium (limit 8192) and fixed there; new `badges.test.ts`;
  confirmation on the device is pending.
- **2026-10-23** — Registry seed `pid-vehicles`: PID's vehicle models and equipment from
  Golemio's per-vehicle descriptors (`/v2/public/vehiclepositions/{id}?scopes=vehicle_descriptor`;
  the position feed has no model), fetched slowly into a CSV (`obehy ref fetch`) and imported
  only for vehicles with a model; the server's jobs service fetches it at start and hourly
  05:00–23:00 (Golemio describes only the vehicles running then), importing every 200 vehicles. The DÚK register is no longer private: normalised into our vehicle list's format as
  `jrunify-ext-geodata/vehicles/duk.csv` (522 vehicles, makers split where the name starts with
  one), imported by hand until vehicle datasets ship with releases. The API's vehicle traits
  carry the manufacturer. Web: a plate links to seznam-autobusu.cz; a vehicle is named by its
  model or plate. Validated: unit and API DB tests, a live 5-vehicle fetch, the DÚK file read
  and checked; not yet imported on the server.
- **2026-10-23** — The map's open trip is drawn by MapLibre (smooth, wider, with a halo and
  direction arrows; deck.gl's lines were aliased in MapLibre's context), its stops with names
  placed by MapLibre's collision (the board's and next stop first, then the ends; a town with
  most of the trip's stops left out of their names). `/trips` places a call at its post when
  the post's position is exact, else at the stop place. Validated: DB test, Vitest, style validation,
  browser (metro B from Národní třída); posts show on the dev map once the API is deployed.
- **2026-10-23** — Web state rework: what is open comes from the URL only, server data from one
  query per resource (a trip's path is its own query, asked once), and the map's own UI state
  (followed vehicle, panel insets, sheet snap) from one selector store. One `MapController`
  owns MapLibre, deck.gl and the glide; every camera move is decided by `planCamera`
  (`web/src/features/map/camera.ts`). Fixed: far shows jumped (MapLibre's `maxDuration` skips
  the animation), a resize counted as a gesture and dropped a pending show, the stop marker
  was built from `window.stop`, the selected puck's rim was unclickable. No view transitions;
  closing panels animate as copies. Validated: Vitest (camera rules, selection, store, sheet),
  lint, build, and the scenarios in the browser with the camera log; animation smoothness not
  observed (the pane ran at 1 fps).
- **2026-10-22** — Vehicle search: `/vehicles?q=` finds vehicles by line, train number,
  headsign, fleet number or plate (folded, every word somewhere), exact line or train number
  first, the nearest first with `near`. The search box lists vehicles beside stops; it uses a
  position only when the site already has it (Moje poloha or a granted permission) and sends it
  rounded to about a kilometre. Validated: DB test, Vitest (component with a mocked API).

- **2026-10-22** — Data status. It read "delayed" whenever one board row was stale and judged
  the map by the answer's own time; `/status` listed no sources (`rt.source_health` is never
  written). `/status` now gives each source's newest vehicle report and `realtime_at`; the
  shell polls it (delayed after 2 min without a report, offline when requests fail).
  Validated: unit + DB status test, Vitest, build.

- **2026-10-22** — Map polish (migration 0019). `/vehicles` showed 75 of 1,646 trips twice (the
  SŽ map's train and the unit's GPS) and flipped a vehicle two sources bind differently to the
  other's trip every few pings; it now lists one vehicle per journey (the GTFS-RT rule, written
  by the worker as `represents`) and takes a vehicle's trip from its best-ranked report.
  `/vehicles/{id}` answers IDs with slashes (every SŽ train was a 404). Web: the map is the
  desktop base with fixed-width panels; timetable ranges open on their own without moving the
  anchor; notes grouped (chips for train notes, long texts behind a toggle); a crisp selection
  ring; sheet snaps 45/70 %. Validated: unit + DB tests, ruff, pyright, lint-imports, Vitest,
  build, live against obehy.cz (desktop and 375 px). Needs deploying to check the duplicate
  and flip counts on production.

- **2026-10-22** — Vehicle map. MapLibre 5.24 (deck.gl 9.4 does not support MapLibre 6 yet) with
  deck.gl drawing every vehicle on the canvas, a style of our own over OpenFreeMap's tiles,
  grid-cell fetching, a vehicle sidebar or bottom sheet, and following. The board's trip panel
  now shares `TripDetail` with it. Validated: Vitest (grid, glide, style), typecheck, lint,
  build (main chunk 165 KB gzip, map chunk 465 KB), live against obehy.cz. The nginx cache
  config is untested locally (no Docker here).

- **2026-10-22** — A trip's alerts are its own, its line's, and the severe ones of its stops.
  The trip panel shows a stop's severe alert only while that stop is still ahead of where one
  boarded. A stop's other alerts (most PID infotexts) show only on that stop's board.
  Validated: unit + DB tests, Vitest.

- **2026-10-22** — API performance (migrations 0017, 0018). Before this, obehy.cz answered
  boards in 5–7 s at any window, a trip in 5.5 s, and `/alerts` alone in 5–6 s (32 alerts).
  `rt.alert_target` hashed every `source_key` partition of every retained load: it joined
  `control.publication`, so nothing pruned. It now looks each entity up by PK, per active
  load (0018). With 3M keys locally that's 2.7 s → 2 ms, and it also speeds up the worker's
  alert feed. Boards and trips resolve current alerts only. Boards range-scan a stop's calls by
  scheduled time (new `trip_call` indexes, also built per load) and check "not the last call"
  only for trips running on the date. `vehicle_state_trip` index. The `rt.*_current` tables
  get fillfactor 50 and eager autovacuum. The web board asks for 90 min and widens to 360 only
  when the page isn't full. A stop place lists its lines only with `include=lines`: Praha
  hl.n.'s 408 were 66 of its 67 kB. API connections run with `jit = off`.
  `obehy api serve --workers` (compose: `OBEHY_API_WORKERS`, 4). Postgres gets
  pg_stat_statements, a 250 ms slow-statement log, and WAL, checkpoint and autovacuum tuning
  (needs a DB restart).
  - **Validated:** unit + DB tests on PostgreSQL 16 + PostGIS. EXPLAIN on a fixture inflated
    to 80k calls and 3M source keys: the range indexes and the `source_key` PK are used, with
    run-time partition pruning. 33 Vitest tests, ESLint, tsc. Two-worker serve smoke test.
  - **Still slow, not used by the web app yet:** `/lines/{id}` 1.4 s; `/vehicles` in a Prague
    bbox is 887 kB.
  - **Not run:** prod timings. Once deployed, read `pg_stat_statements`. Run
    `VACUUM (FULL, ANALYZE)` once on the `rt.*_current` tables to shed existing bloat.

- **2026-10-22** — Server disk at 96 %: with PID, `rt.observation` is about 7 GB per UTC day,
  and the two kept days plus today's partition made 21 GB. Policy v12 keeps one day
  (yesterday's partition and today's), enough for the 6-hour warm replay across midnight. Unit
  tests pass. Dropping the two oldest partitions by hand frees 14 GB now. Next to watch:
  `history.*` at 9 GB with no retention yet.

- **2026-10-21** — Web frontend (`web/`, section 7 above): shell, boards and trip panel after
  the redesigned Figma file; `obehy api openapi` writes `web/openapi.json`, and CI fails when
  it or the generated types drift. The `obehy-web` image (nginx with the app) replaces plain
  nginx in `deploy/compose.yaml`.
  - **Validated:** 31 Vitest tests, ESLint, Prettier, tsc, a production build; checked in a
    browser against obehy.cz (Děčín hl.n. boards; U1 6556 going on as U1 (NAD) to Kadaň;
    phone and dark mode).
  - **Not run:** the Docker image build (no Docker locally; CI builds it).

- **2026-10-20** — API phase A (migration 0012): fixed codes readable through
  `codes-v1.toml` (39 kinds, calendar designations, boarding codes, 34 integrated transport
  systems from the CIS JŘ MHD and IDS lists), arrivals, `near`, multi-stop boards with a
  cursor, vehicles on boards and trips, `/lines` (search, patterns, trips, punctuality),
  connections and journey links, `/journeys/…/history`, `/debug`. Validated: 23 API DB tests,
  unit tests, ruff, pyright, contracts; on the dev DB (static only): boards 40–340 ms (Florenc),
  multi-stop 60–125 ms, a PID tram line's patterns 1.1 s and its 486 trips 0.8 s. Starlette's
  test client decodes `%25` twice (uvicorn once), so encoded CZPTT trip IDs are checked against
  a live server only.
- **2026-10-20** — Project API v1 (`BASE_PLAN.md` section 30, migration 0011). Trips are
  addressed by feed `trip_id` + service date; realtime joins by trip ID through the new
  `rt.trip_part_current`, so rail parts get their slice of the run. Validated: 14 API DB tests,
  unit tests, ruff, pyright, import contracts; on the dev DB (release 20261015, static only)
  boards answer in 15–60 ms, Praha Florenc (15 k calls) in ~200 ms, stop search in 25–50 ms;
  stop-place detail takes ~0.8–1.6 s (its lines; cached by release ETag).
- **2026-10-20** — Warm restart: since the publishing deadband (2026-10-19) estimates carry
  state from tick to tick, but warm replay ticked without estimating, so a restarted worker
  published differently from an uninterrupted one (`test_warm_restart_continues_like_an_
  uninterrupted_run` failed). Every tick now estimates; `emit` only gates files and tables.
  Replay snapshots every 60 s now see 10 s estimates, so the pinned-corpus golden digests
  (not regenerated since 2026-10-10) need regenerating with `OBEHY_PINNED_ROOT`.
- **2026-10-19** — Flicker and misread early buses. A published prediction moves only by
  `publish_deadband_s` = 20 s or more (rail 0): most moves of the measured lateness are
  stop-and-go traffic, and smoothing the lateness itself (EMA, trend, the last departure) cost
  2+ s MAE wherever tried. PID-Q8: Golemio starts a vehicle on its next trip at the scheduled
  time wherever it is and projects it onto the path (line 388 deadheading out of Prague, put
  12 km along, 23 min early; Golemio's own delay −1421 s): DUK-Q19's start rule now holds after
  the scheduled start too, and a trip not yet departed is never shown early. Off the path a
  held reading never gains time. The floor at now applies only while the last fix is at most
  `floor_fresh_s` = 90 s old (a reception gap may pass calls unseen). PID peak with deadband and
  no-gain: bus flicker 1.19 → 0.97 for +0.3 s MAE; with the start fix bus bias two to five
  stops on −9…−19 → −2…−12 s and predictions over a minute early 14.4k → 10.9k samples (MAE
  271 → 175 s). Carrying a floored call's time to the calls after it doubled tram flicker and
  was dropped; the final combination's replay was not finished at commit. Unit tests pass.
- **2026-10-19** — Road predictions from hop running times learned live (policy v11). A
  constant lateness carried forward predicted Prague buses early, more so further ahead (PID
  2026-10-15 06:45-09:00: bias −31 s at the next stop, −55 s five stops on), and 12.5 % of
  next-stop predictions were already in the past when published (fixes ~31 s old; the floor
  was the fix time). Now each call ahead adds the time its hop takes now beyond the timetable:
  the recency-weighted ratio (`runtime_decay_s` 30 min, `runtime_prior_weight` 0.5) of every
  journey's arrival-to-arrival time over the same two stops (`timeline/runtimes.py`,
  `FeedState.hops`); a road call not yet reached is never predicted before now. Rail runs are
  unchanged (floored at now, trains two and three stations ahead got 7-11 s worse). PID bus
  MAE/bias next stop 64.6/−31 → 56.7/−15 s, third 77.4/−34 → 66.9/−10 s, fifth 98.7/−55 →
  85.1/−19 s; tram 38.5 → 31.6 s next stop (fifth 56.2 → 57.7 s, bias +14…+29 s); metro
  24 → 17 s; none in the past. 2026-10-12 peak (DPMD, MPV net, SŽ map): bus 51.7/−6.7 →
  48.9/−0.1 s next stop, 71.1 → 68.2 s third; trolleybus 36.9 → 32.8 s, third 62.9 → 52.0 s;
  rail identical. Flicker (reversals per call) up: PID bus 1.00 → 1.19, tram 0.82 → 1.10, DPMD
  + MPV net bus 0.81 → 0.90. Dropping the dwell credit, the waiting rule and the early fade
  was measured and rejected (PID: 4× as many buses predicted over a minute early, flicker
  nearly doubled). Unit tests pass; DB tests and corpus goldens not run (no test database).
- **2026-10-19** — Delays at stops, on roads the shape misses, and SŽ minutes (policy v10).
  A stop without a timetabled dwell credits the dwell a vehicle is seen to make, up to
  `dwell_credit_s` = 30 s, fading out over the next leg (a train at a call not on request even
  when its arrival went unseen; `on_request` from pickup/drop-off 3). Off a real shape a held
  reading advances by the distance its fixes moved, and a reading may not fall far behind the
  fixes, so a bus on a parallel road no longer stalls where the roads split (synthetic block:
  worst made-up lateness 210 s → 15 s); chords keep the leg estimate; a trigger passed off the
  path waits for a fix past it. SZ-Q12: `de` and `nsp` are truncated minutes, taken at their
  middle (decoder 2). `obehy rt replay --quality` (and `--since`/`--until`) reports accuracy by
  horizon and predicted delay, flicker, dwell and off-shape bumps. 2026-10-12 morning peak
  (DPMD 05-10, MPV net 07:00-07:30, SŽ map 07-08), next-stop MAE/bias before → after: DPMD bus
  33.4/+14.5 → 31.1/+5.9 s, MPV net bus 47.7/+7.0 → 46.1/+0.2 s, trolleybus 34.8 → 33.1 s,
  MPV net rail 55.5 → 54.2 s, SŽ rail 93.0/−44.3 → 92.3/−16.0 s; flicker reversals per call
  1.42 → 1.03 (DPMD), 1.26 → 0.97 (MPV net bus). Two and three stops ahead unchanged or better.
  Early running holds to the next call and fades beyond it (`early_keep` = 0.5): buses
  predicted over a minute early were real early running mid-trip (all GPS, 452 trips), right at
  the next call (−94 s predicted, −86 s actual) but mostly gone two calls on (−91 / −32 s); their
  bias −74 → −38 s; MPV net bus flicker 0.97 → 0.84, DPMD 1.03 → 0.61, MAE two and three calls
  ahead within a second of before. Unit and DB tests pass; not run on PID.
- **2026-10-18** — TripUpdates no longer leave the feed when realtime ends (MOTIS reverted the
  whole trip, the calls made included, to the timetable): policy v10 `publish_finished_s` keeps
  a finished trip's calls made (no vehicle) 30 min, rail 60 min; a lost trip keeps its calls
  made with `NO_DATA` ahead until forgotten. Unit tests pass.
- **2026-10-15** — PID and DÚK published two TripUpdates and two vehicles for one regional bus:
  a non-rail journey was named by the key that bound it (PID's GTFS trip ID, DÚK's CIS line and
  trip), so one trip was two journeys. A journey whose trip and day the observation's
  `cis:line_trip` key also finds is now named by it (PID-Q7); 99 % of PID's regional entries
  carry the CIS key. Unit and DB tests pass.
- **2026-10-15** — Warm replay `read` at 90 % of wall time with PID live: the by-vehicle query's
  `OR EXISTS` tests ran per window row against every live vehicle (window rows × live vehicles;
  synthetic 6 h of 1,500 vehicles: 102 s before the first row). Rewritten as left joins: same
  rows in 11.7 s. DB tests pass.
- **2026-10-15** — PID live on jdf and czptt. Raw archive retention: policy v9 `[retention]
  raw_days = 14`, and `obehy jobs nightly` deletes older archive day directories (all sources
  with PID are about 1 GB a day; zstd level 10 is within 12 % of level 19, so the window is the
  lever). BASE_PLAN's 3 months does not fit the 60 GB server; pinned corpora are copies and stay.
- **2026-10-15** — PID server capture (12.75 h overnight to late morning) replayed with SŽ map
  against release 20261015T014009Z: running key groups bound bus 99.9 %, tram 99.2 % (67 %
  before the JrUtil night-trip fix), metro, trolleybus and ferry 100 %, train 97.0 %. The capture
  showed Golemio lists every trip of a vehicle's block at its one position (PID-Q6): about 45 %
  of vehicles in a poll had 2+ entries, and each upcoming trip was claimed as pre-trip. Decoder
  2 keeps one entry per vehicle and payload (the running one, else the next trip, else the
  vehicle alone; two running at once bind neither) and binds no trip in the `canceled` state.
- **2026-10-15** — Server disk (60 GB, 94 % full): PostgreSQL held 38 GB, `rt.observation`
  ~3.7 GB a day kept 30 days and three releases at ~7 GB. Policy v8 keeps two days of
  observations (only warm replay reads them; delay history and tours are in `history.*`),
  activation keeps one predecessor release, `obehy release prune` frees it on demand and also
  drops what killed loads left, and two fetched release directories are kept. Unit and DB tests
  pass. Next to watch: `history.*` at ~300 MB a day before PID goes live.
- **2026-10-15** — PID connector (`sources/pid.py`, `docs/sources/pid.md`), recorded only:
  Golemio `/v2/vehiclepositions` polled every 10 s as deltas (`updatedSince` from the last
  `x-last-modified`, a new generic manifest `cursor`), with the API key as a runtime secret (new
  generic `auth`, `OBEHY_SECRET_<NAME>` or `[realtime.secrets]`; a source without it is not
  polled). City vehicles bind by `pid:gtfs_trip_id`, regional buses also by CIS line + trip,
  trains by train number on czptt (PID-Q1–Q4). Policy v7 puts PID between DÚK and SŽ in the
  position order. Unit and DB tests pass. A short local recording at midnight polled deltas as
  intended and replayed against the 10-12 release (bus 49 %, tram 61 %, metro 6/6, trains
  16/17 of running key groups); night lines lack `pid:gtfs_trip_id` keys in that release
  (overlay gap to check in the day capture).
- **2026-10-14** — First prod warm start: index loads were ~70 % of wall time at ~8 % CPU (waits
  on PostgreSQL). Migration 0010 indexes the loader's scanning lookups (`static.trip` by
  `run_key`, `source_key` by public ID and by identifier prefix; loads build them per
  partition); the compose database is sized from `SYSTEM_RAM_GB` (an eighth as shared buffers,
  half as cache) with JIT off. Unit and DB tests pass; the speed-up is not measured yet.
- **2026-10-14** — Faster warm start (prod: about 8 min after peak hours, 4 h window). (1) The
  worker polls and archives during warm replay (was a gap on every restart); observations
  received meanwhile run from a backlog once it is done; the replay runs on a thread with a
  read-ahead reader, ticks on the replay clock (was one tick at the end) and logs progress
  every 30 s. (2) Core step 70 → 43 µs per observation on the real traces, bit-identical
  (every `core.step` of the unit suite and the traces fingerprinted against the old code):
  integer-microsecond tracker arithmetic, one instance rebuild per fix instead of four or
  five `dataclasses.replace`, facts indexed by type, cached spans and local dates; static data
  loads run off the event loop; the summary reports core µs per observation. (3) Policy v6
  `warm_replay.mode = "vehicles"` with migration 0009 (`rt.observation.vehicle_id`,
  `state_since`): a restart replays only the live vehicles from where their state begins and
  the journeys they are on (journeys already finished are not restored); a property test over
  the traces and a two-journey bus checks live state equals an uninterrupted run. Unit tests
  pass; DB tests (incl. the new SQL selection test), `obehy rt bench` and a real warm start
  not run (no database reachable then; DB tests passed later).
- **2026-10-13** — The feed list's realtime sources come from the connector manifests: each
  manifest has a `title` and `covers`, and the GTFS-RT files a source feeds follow its
  channels' `live_feeds`, so the list no longer goes stale (it named only DÚK and SŽ). Unit
  tests, ruff, pyright and import-linter pass; the page was not regenerated on the server.
- **2026-10-12** — Stops on a *závlek* were placed on the wrong leg of the path: each stop took
  its nearest projection after the previous one, so a stop pin a metre nearer the return lane
  took the return visit's place and pushed every later stop to the end of the path (552650:1135
  stuck before Brozany, off route). Stops are now placed all at once, in call order, nearest to
  the shape in total; a stop over 500 m from every part of the shape is interpolated by time.
  On the Litoměřice-area lines (5526xx) 144 of 1571 trips change, none left unplaced. Unit test;
  not replayed.
- **2026-10-12** — A bus reported by several sources (DÚK and a city's own feed) was two
  vehicles in GTFS-RT. Its journey now publishes the vehicles of one source only, the one the
  tracker follows, and its TripUpdate names that vehicle. Unit test; not replayed.
- **2026-10-12** — Realtime worker CPU and memory pass (policy v5). Memory: the lazy index and
  plan cache are swept hourly in place of keys not named for 4 h that no live journey needs,
  and rebuilt daily at 03:30 from the live journeys; tracker history keeps only
  the ends of a standstill (was one placement per fix, copied per fix); warm start streams
  stored observations in chunks; worker poll stats are summarized and cleared every 10 min;
  `MALLOC_ARENA_MAX=2` and `gc.freeze()` after warm start. CPU: current-state tables are
  upserted by change instead of deleted and re-COPYed with every journey's calls JSON every
  10 s; GTFS-RT reuses each entity's bytes while its journey is unchanged (byte-identical
  output); estimates skip `dataclasses.replace` for unchanged calls; a repeated identical fix
  is no news (not stepped, not stored); faster path building, MPV net/DPMD time parsing and
  DPMD reader (4×, same output); one shared TLS context and proxy openers. New
  `obehy rt bench` (worker path over archived polls, CPU per phase, no DB writes): MPV net +
  DPMD 2026-10-12 06–07 local, under cProfile, 9.6 % → 6.6 % of a core (estimate 95 → 41 s,
  GTFS-RT 75 → 46 s, decode 29 → 18 s); the state-table rewrite, not in the bench, was the
  largest prod cost. Unit and DB tests pass; no soak run, and the corpus replay diff against
  the old code was skipped.
- **2026-10-12** — Off-path lateness (policy v4): while a vehicle is held off its path, its
  lateness follows a leg estimate instead of freezing. The share of the way between the last call
  left and the next call comes from the straight-line distances to both, is mapped onto the path,
  and is never behind the held reading, never faster than the speed cap and never past the next
  stop. There is no estimate on a detour longer than twice the leg plus 3 km. It gives lateness
  only, never events. Next-stop arrival predicted while off the path, error p50/p90, estimate
  vs frozen, against `20261012T080259Z` (shaped): Arriva 2026-10-09 to 10-12, 8.7 % of fixes
  off the path, 3.2/8.8 vs 4.5/10.1 min, better on 68 % of 1694 predictions, worse on 31 %;
  DÚK 2026-10-05/06, 3.9 % off the path, 1.1/6.3 vs 1.2/7.2 min, better on 62 % of 16755,
  worse on 36 %. Against `20261006T194555Z`, where Arriva trips had no shape (stop-to-stop chords
  5–12 km off the motorway, 50 % of fixes off the path): 3.0/9.1 vs 5.4/10.6 min.
- **2026-10-12** — Arriva Express on the server's capture (2026-10-09 to 10-12, over a weekend):
  158/158 episodes with a departure bound, 98.8 % of reports, none to two trips, every binding
  within its trip's scheduled times, GTFS-RT check clean. Found ARRIVA-Q9: the next stop can stay
  on the origin for a whole motorway leg, so a late name change looked like a departure an hour
  later (one episode briefly bound to the wrong trip). A change far from the stop left now gives
  no time, and the position falls back to the whole path; the 2026-10-05/06 capture now binds
  64/65 episodes. Arriva Express is live on jdf.
- **2026-10-12** — Arriva Express connector and keyless inference (`infer/keyless/`, policy v3
  `[keyless]`), replay only. Candidates are the line's trips to the destination; the departures
  seen as next-stop changes, else the position, pick one by time with a 15-minute margin; the
  plate keeps the binding while its episode agrees, and stop events reach history after two
  agreeing departures. New facts `LineRef`, `Destination`, `NextStopName` (fact schema 2; 1
  still reads). The 25 h capture against `20261006T194555Z`: all 60 episodes with a departure
  bound, each to the trip it fits, 96.2 % of reports; GTFS-RT check clean. ARRIVA-Q8: the
  source's next stop can be a motorway junction. Own GPS lateness differs from the source's
  delay by 132 s at the median; not yet evaluated against actual departures.
- **2026-10-12** — DPMD and MPV net buses live on jdf. A day of capture (2026-10-11 16:09 UTC to
  2026-10-12 12:51 UTC, over midnight and the Monday start) replayed against `20261006T194555Z`:
  DPMD 617/617 running key groups bound, MPV net buses 20,685/20,941 (98.8 %), GTFS-RT check clean
  for both. The MPV bus fields are settled against the timetable: field 6 is the current delay,
  field 4 the delay at the last stop (frozen on departure), field 7 the scheduled departure at
  the next stop. `ds` lags field 6 (MPVNET-Q9), so buses now read field 6 (decoder version 2).
  MPV trains stay off live (MPVNET-Q8).
- **2026-10-11** — Recording two new sources (no connectors yet):
  - `mpvnet` (`docs/sources/mpvnet.md`): the MPV net maps of IDOL, JIKORD, ODIS and IDZK, one
    channel each, every 15 s. Regional buses carry literal CIS keys and trains their numbers:
    83–99 % name a trip running at the fix time (2026-10-06 release). City buses of DPO
    (prefix `915`) and DSZO (`825`/`826`) carry the bare line and a course number, not a trip
    number; they are out of scope (MPVNET-Q3).
  - `dpmd/vehicles` every 10 s. The `dpmd@1` filter reads the JavaScript literals and keeps the
    vehicles in service as JSON, without the stops, shapes or drivers: 530 KB becomes 24 KB.

  The fetcher fills `{epoch_ms}` in a URL and stores gzip responses decompressed. The `mpvnet`
  connector is written and replayable but not live (new manifest field `live_feeds`, empty for
  now): on the 40-second capture 95.9 % of running bus key groups bound and the GTFS-RT check is
  clean. Next: about 24 h of capture, then settle the bus delay fields, replay and set
  `live_feeds = ["jdf"]`; trains only once their positions prove to be GPS (MPVNET-Q8). The
  DPMD connector is written the same way (decodes the archived JSON; the worker now decodes the
  stored, filtered body, as replay does): 11/11 running trips bound on the capture, GTFS-RT
  clean, not live yet. Then matching to a trip with an identical timetable (DPmÚL, DPMD) as a per-source
  binding option, then shapes, then Arriva Express, then the API.
- **2026-10-11** — SZT-Q9: boards headed `Nást./kolej` (Ústí n.L. hl.n., Teplice v Čechách)
  show `<platform> / <track>` and were skipped whole by the decoder (read, never recorded);
  now split into a platform and a track assignment. Ústí fixture: 14 assignments from 11 rows.
- **2026-10-10** — DUK-Q1 corrected: Teplice buses and RJÚK trains apply the local offset
  twice to their GPS time (`LastActivityDT` is right); the old "UTC digits" reading put them
  4 h ahead, so all their positions were dropped. Now detected per entry against the unit's
  activity time, only ever subtracted. Corpus: every Teplice/`206xx` entry fixed, no other
  vehicle touched; Teplice positions 0 → 5,357 in the bus golden snapshots (digests
  regenerated). Open: a Teplice bus switching to its next trip while finishing the last over
  the same streets reads as 19 min early (`585101:65`).
- **2026-10-10** — Early running only when observed. 28 DÚK corpus journeys were "30+ min
  early": the tracker took a loop route's second pass at the start (Klášterec `527356`), and
  DPmÚL vehicles say running on a stand past the first stop under the next trip (DUK-Q19).
  Fixed with an asymmetric first-fix prior (early sigma 2 min); before the start, a running state
  counts only at the first stop or when the vehicle is seen moving along the path, plausibly
  early. A vehicle standing at a stop ahead of time is waiting, not running early (7% of bus
  stop predictions later, median +42 s). Trains never get a predicted early departure
  (`max_early_departure_s`, rail 0). Now 0 journeys under −30 min; the rest under −10 min are
  GPS-observed (line `001590` runs ~10 min ahead of its 2024-12 timetable all day). Golden
  digests regenerated.
- **2026-10-10** — R2 implemented (`docs/R2_SLICE.md`):
  - SŽ requests only through a proxy pool from secret config, with no User-Agent, failing
    closed; a 403 opens the circuit.
  - JrUtil serving 5.1 publishes `sr70`/`sr70:track` location keys.
  - Rail runs: one instance per CZPTT path, journeys per train number with `journey_link`,
    GTFS-RT per part (`0007_rail.sql`).
  - SŽ map connector (Křovák via pyproj, NÁZEV20 names) and DÚK + SŽ fusion with the
    `anchor_change` predictor, which beat SŽ's own prediction and plain propagation in replay.
  - Station boards read on demand (about 64/min nationally at noon, 60/min ceiling) give
    platforms; only tracks reach GTFS-RT.
  - Fixed replay tagging every poll with the last channel when replaying several.
  - A train is one GTFS-RT vehicle (opaque per-run ID, train-number label), not one per
    coupled DÚK unit plus SŽ.
  - Validated: 283 unit + 39 DB tests, JrUtil 313 tests, the DÚK golden corpus unchanged, a 2 h
    rail replay clean. Open: the R2 corpus and acceptance.
- **2026-10-10** — `docs/R2_SLICE.md` (rail slice contract) and `docs/sources/sz-tabule.md`
  (SŽ station boards, probed by hand: one request per station, about 20 arrivals and 20
  departures, platforms about 60 min ahead, numbered by platform at big stations and by track at
  small ones; big-station platforms are shown labels only and stay out of GTFS-RT). SŽ is reported to
  IP-ban services: all SŽ requests will go through a proxy pool without a User-Agent. No code yet.
- **2026-10-10** — `docs/sources/dpmd.md`: dossier for the DPMD (Děčín city buses) vehicle map,
  from its page script and a 3-minute capture. Keys are `515<line>:<trip>` (all 15 DPMD lines in
  the release), 8 of 9 live trips resolve; quirks DPMD-Q1–Q9. No connector or 25-hour capture yet.
- **2026-10-10** — Source-specific readings in the core come from the manifest's
  `[channel.semantics]` (`SourceSemantics`): DÚK sets `pre_trip_delay_is_elapsed` (DUK-Q14)
  and `pre_trip_after_end_is_stale` (DUK-Q15); other sources take their facts at face value.
  The DUK-Q18 missed-departure rule applies to every source.
- **2026-10-10** — DUK-Q18: a bus whose onboard unit missed the departure (State 3 all trip long,
  `TODepartureDT` rolled to the next run) runs once it is on the path past the first stop after
  the scheduled start, so it gets GPS delays instead of a bare position. New `SourceDeparture`
  fact; DÚK decoder version 2.
- **2026-10-10** — The feed list page and `feeds.json` name the realtime sources and what they
  cover (DÚK vehicle positions → `cz-jdf-gtfs-rt.pb`).
- **2026-10-10** — The server stack serves feeds with stock nginx instead of Caddy, for its
  per-download `limit_rate` (about 100 Mbit/s); the legacy `/gtfs-rt/jdf.pb` route is gone,
  the realtime feed is `/get-feeds/cz-jdf-gtfs-rt.pb`. Config not run here (no Docker).
- **2026-10-10** — `/get-feeds/` on the server stack: the active release's JDF, filtered JDF and
  CZPTT GTFS plus the live GTFS-RT under stable names (those of the MOTIS node's old directory),
  with a list page and `feeds.json` written by `obehy release feed-list` after each release
  update. Unit-tested; the Caddy routes are not run here (no Docker).
- **2026-10-10** — DPmÚL gaps from the first live night documented and parked: Friday-night
  weekend numbers on night lines (DUK-Q16), trip numbers missing from the release (DUK-Q17).
- **2026-10-10** — First live day exposed DUK-Q14/Q15: a bus in the depot in State 3 with its
  evening trip's key got that trip predicted 113 min late from DÚK's pre-departure `Delay`.
  Source delay is now ignored before departure, and a pre-departure key after the trip's
  scheduled end is `stale_key` (unbound, unstarted journey dropped). Pinned corpus: 15,666
  observations newly `stale_key`, running match rates unchanged, GTFS-RT check clean, golden
  digests regenerated.
- **2026-10-09** — Server image (`Dockerfile`, built and pushed to GHCR by CI on green main, with
  a smoke test) and `deploy/compose.yaml`: PostGIS, migrate, hourly release update, realtime
  worker, nightly jobs at 03:30, Caddy serving the GTFS-RT and the active `gtfs.zip`. Replaces
  the systemd units. Not built locally (no Docker here); the first CI run is the check.
- **2026-10-09** — `obehy jobs nightly` (vehicle days of the last two service dates, then drop
  `rt.observation` days older than 30, policy `[retention]`) run at 03:30 Prague by the server stack. DB test for the drop; raw-archive retention is still missing.
- **2026-10-09** — `release activate --if-newer` (newer than every release published before, so a
  rollback sticks) and `deploy/` systemd service + hourly timer running fetch → load → activate.
  DB test added; the units are not yet installed on a server.
- **2026-10-09** — `obehy release fetch`: newest (or named) `build-*` GitHub release, assets
  checked against GitHub's digests while streaming, packages against `release.json` and their
  manifests, unpacked atomically, three newest kept. Unit-tested with a fake GitHub; the real
  `20261009T030215Z-8cf199243726` (800 MB) fetched and verified in 43 s, a re-run skips it.
- **2026-10-09** — Realtime through reception gaps: predictions use the tracker's GPS lateness
  (source delay as fallback) and hold it through gaps; a silent journey loses its position
  after `stale_after_s` and its predictions after `predict_without_data_s` (per mode, longer
  for rail), counted on the reception clock; calls passed in a gap get an ex-post `inferred`
  time but no history event. Tracking: lateness against the dwell window (waiting at a stop is
  not early), off-path option instead of killing a reading, chord sigma capped, speed slack
  is GPS jitter only, commit agreement among non-negligible readings, crossing times placed by
  timetable time. 522586:107 checked tick by tick (frozen GPS clock at the origin, loop off
  the chord, gap before Vejprty).
- **2026-10-09** — Progress rebuilt as map matching (`timeline/progress.py`): beam of
  hypotheses, commit only events all hypotheses agree on (same bracketing fixes), events over
  `max_event_interval_s` dropped, DUK-Q13 (Azimut 0 = no bearing). 12 scenario tests + real
  závlek traces (001521:104, 522586:103/107/111, 522591:112) pass. Not yet re-run: full replay
  GTFS-RT check on this commit, history replay, golden digests (`tests/golden` uncommitted).
- **2026-10-09** — Progress redesigned (docs): greedy per-fix projection could not handle
  *závleky*, loops, stops passed before being served, corner-cutting chords and reception gaps
  (001521:104 skipped a branch; 522586:103 jumped across one after a gap). Replaced in
  `BASE_PLAN.md` 20.4 / `docs/R1_SLICE.md` 9 by map matching over the trip's path with a beam
  of hypotheses and commit-when-all-agree. Implementation next.
- **2026-10-09** — Realtime speed: 290 → 85 µs per observation (25 h DÚK replay 7m17s → 2m20s):
  projection only within reachable distance of current progress (policy `max_speed_mps`; full
  scan after gaps), shapes simplified to ~5 m, out-of-tolerance segments skipped, estimates only
  at emit time, scheduled instants cached, replay prefetches keys 40 polls ahead. Bindings
  unchanged (identical reasons and rates); 3 % of trip updates changed, because a fix can no
  longer snap several stops ahead at once. Real replay of 2026-10-05/06 on release
  20261006T194555Z: running key groups bound DÚK 99.4 %, Teplice 99.1 %, DPmÚL 54.7 % (old
  resolver 99.1 / 96.7 / 52.7 % on the same release).
- **2026-10-09** — R1 pipeline complete in code: per-connector manifests
  (`realtime/sources/*.toml`, recorder unchanged in behaviour), DÚK connector with quirk tests,
  shared scheduler, `Runner` (lazy index, invariants), `obehy rt replay` rebuilt on it
  (GTFS-RT snapshots, `--write-history`), `obehy realtime` worker (warm replay, emit tick,
  release rebase on NOTIFY), `obehy jobs vehicle-day`, `obehy rt corpus pin`. Legacy
  `resolve`/`episodes`/`decode`/`release_index` removed. End-to-end DB tests: deterministic
  replay and history rebuild, warm restart equals an uninterrupted run, mid-day release switch
  orphans vanished calls. Not yet run on the real corpus.
- **2026-10-09** — Migrations 0005 `rt` and 0006 `history` (journey-keyed, partitioned by
  service-date month, `tour_id` reserved); `emit/db.Writer` (COPY observations, revisioned
  snapshots with orphaning, events, assignments, current state, `clear_history`, partitions on
  demand); per-feed GTFS-RT (matched only, deterministic); `jobs.vehicle_day` SQL (T13). DB tests
  pass on the remote dev database.
- **2026-10-09** — Timeline (single source): path from shape or straight stops, monotone
  progress with backtrack tolerance, off-route hold/flag/rejoin, arrival and departure events as
  fix-bounded intervals (loops attach to the right visit), predictions from the source delay with
  monotone repair, `pre_trip` → `running` → `finished`. 10 scenario tests incl. DUK-Q5/Q6.
  `stale` is set at emit time (ticket 6).
- **2026-10-09** — `core.step` with keyed binding (`infer/keyed.py`: date rule of §19.3,
  binding continuity, reason codes), vehicle states and the pre-trip lifecycle; scenario tests
  T2–T5, DUK-Q3, DUK-Q4, DUK-Q11 pass. The timeline is still a stub that only tracks delay.
- **2026-10-09** — Realtime foundation: `model.py` (facts, journeys, state, effects, JSON
  round-trip), `policy-v1.toml` + loader, `index.py`, the test timetable builder and the
  import-linter purity contract; `index_sql.IndexLoader` fills the index lazily by source key from
  `static.*` by load_id, and `ensure_release` loads a release directory on demand. DB tests (index
  equals builder) pass against the remote dev database.
- **2026-10-09** — `realtime/times.py` (T1, T6–T12, T14, T15 pass) and its SQL twin
  `control.obehy_instant` (migration 0004; agrees with Python on the DST cases against the remote
  dev database). ruff `DTZ` on, with ignores only for the legacy `decode.py` and its test. DB tests
  read `[database] test_url` from the local config.
- **2026-10-09** — `docs/R1_SLICE.md`: core types, time scenario table T1–T14, `rt`/`history`
  DDL sketch, connector manifest and policy shapes, fixtures, R1 acceptance. Restart by warm
  replay replaces the checkpoint; stable `tour_id` added to section 22. Docs only. Schedule times
  are wall-clock (DST nights may be slightly wrong); nonexistent or skewed source times are
  dropped, never guessed.
- **2026-10-08** — `ARCHITECTURE.md` (Mermaid diagrams) and the remaining long-lived decisions
  (docs only).
  - Connector contract: polled channels and lazy lookups (`plan` → `fetch` → `decode`), run by
    a generic scheduler and lookup broker; the API never calls upstream.
  - Capability routing, including minimal "line + trip + delay" sources.
  - Vehicles: identity levels, minted `vehicle_id`, curated files via `obehy ref import`, the
    effective-attribute view, media.
  - Compositions as journey segments, separate from `vehicle_assignment`.
  - Four circulation sources with their precedence (§22, §27–28).
  - Fixed now:
    - rail journey = train number + date with `journey_link`;
    - core partitioned by feed;
    - observation envelope and lookup replay;
    - journey-key public URLs and a minimal public realtime model;
    - no human input.
  - Validated: diagrams previewed in light and dark mode, `git diff --check`; no code changed.

- **2026-10-08** — Core runtime architecture decided (docs only).
  - `BASE_PLAN.md`:
    - module layout with an import-linter layering rule; `core.step` shared by worker and
      replay; SQL for set-wise work;
    - release index built from `active.*` in PostgreSQL, `release_id` on every realtime row;
    - literal keyed matching, with keyless inference isolated;
    - time rules in one `times.py` (§19.3);
    - multi-source arbitration with the "anchor plus predicted change" rule (§20.6);
    - trip lifecycle and off-route grace (§20.7);
    - circulation edges keyed by literal keys, with a fingerprint validity guard (§22);
    - journey-keyed, self-describing, revisioned history (§29);
    - API v1, PMTiles and vehicle states (§30);
    - rolling raw window plus pinned corpora (§18.4).
  - `AGENTS.md` gains realtime code rules and documentation roles. The dossiers gain quirk
    ledgers (DUK-Q1–Q12, SZ-Q1–Q9, ARRIVA-Q1–Q7).
  - Stale v4 references fixed in README, STATIC_PIPELINE and JDF_SEMANTICS (v5 counts from
    `20261006T194555Z`).
  - Validated: `git diff --check` and review only; no code changed.

- **2026-10-08** — DPmÚL replay against the 2026-10-08 packages (JrUtil `17179c9`): 1,573 of
  1,973 running episodes resolve (79.7%; 52.7% before the merge fix).
  - Most of the rest is upstream, not a JrUtil bug: 268 of 275 off-calendar episodes are
    weekend (`3xx`) trip numbers reported briefly on weekdays, mostly between two resolved
    trips. Line 595200's JDF (batches 4312, 10217) and the release calendar agree.
  - Inference must not rebind a vehicle on such keys. Details are in `duk.md`.
  - The 7 DÚK-range losses are lines whose 2026-10-06 version is no longer in the release.

- **2026-10-08** — `obehy rt replay` (§5 step 4, replay only).
  - `src/obehy/realtime/`: `decode` (DÚK/SŽ/Arriva payloads → rows: fleets, Teplice UTC
    and Arriva local-time fixes, SŽ TR keys), `release_index` (pyarrow indexes over the
    serving Parquet: keys, services, trip/run spans, calls), `episodes`, `resolve` (the
    dossier rules, SŽ train-number fallback, Arriva next-stop scoring, stale-repeat
    collapse), `replay` (`report.json` + `episodes.parquet`). No DB, no new dependencies.
  - Validated: 6 new unit tests (134 total), ruff, pyright. The 25-hour capture against
    `20261006T194555Z` reproduces every dossier table and is byte-identical across runs:
    41 s, 2.5 GiB peak (all decoded rows are held in memory, so it grows with the range).
  - Correction: the 19 unresolved DÚK train episodes have CZPTT train-number keys, but no
    timetable for them runs that day (`duk.md` said they were missing from the package).

- **2026-10-08** — CZPTT source cache and download concurrency.
  - GH Actions spent 1h+ fetching ~170k sub-KB objects over 8 connections (round-trip bound).
    Objects are now cached across runs (`cache/czptt-sources`, rolling Actions cache) and fetched
    over 32 connections independent of `--jobs`. Unit tests, ruff, pyright pass; no live-portal or
    GH run yet.

- **2026-10-08** — Reviewed Czech data moved to jrunify-ext-geodata; route presentation overrides.
  - `routes/transport-modes.csv` (was `obehy/data/jdf_transport_mode_rules.csv`),
    `overlay/pid-stop-overrides.csv` and `filtered-jdf/rules-v1.json` now live in the geodata
    checkout; the run manifest records them under `route_rules`. The empty CZPTT OSM alias file and
    JrUtil's `--osm-aliases` are gone: foreign passenger CZPTT points without coordinates fail.
  - New `routes/presentation.csv` overrides route marking and colours by licence (exact, range,
    prefix) and optional agency IČO; JrUtil applies it in `jdf-to-bundle` and again after
    `regional-gtfs-overlay`, so it wins over PID/IDS JMK values. Route IDs are unaffected.
  - Validated: JrUtil tests (313), obehy unit tests, ruff, pyright, geodata `test_routes`. No
    real-data run yet; the rules file is still empty.

- **2026-10-08** — Sources fetched up front; filtered JDF from LinExt instead of the line portal.
  - Three CI builds failed ~45 min in on a TLS handshake timeout to portal.radekpapez.cz (no retry,
    no source named). The portal's IDS query equals preferred `LinExt` rows (PID 1921/1921, IDS
    JMK 1208/1208 on 2026-10-08); on that day's merged JDF the derived filter matches the portal
    except 235005 (no LinExt row in any source version, accepted) and adds DPMO 895xxx, PMDP
    446007 and six FlixBus-co-operated international lines (`Altdop`). `--line-filter-snapshot`
    is gone.
  - New `fetch-sources` stage before the JrUtil build (`build_sources.py`): national JDF and
    CZPTT become source snapshots for their builders; every download retries 3× (5 s, 15 s) and
    fails as `Download <source> failed after N attempts: <url>: <reason>`; `release.json` gains
    `retrieval`. Validated: unit tests, ruff, pyright; live fetch of JDF/PID/IDS JMK (17.5 s) and a
    refused host (named error after 26 s). CZPTT fetching only via unit tests; no CI run yet.
  - Not done: LinExt is not in the serving contract; its secondary rows (another system's tariff
    valid on a line) would need a `route_integration` relation for fares.

- **2026-10-07** — Release mirror (§5.3, milestone C1 without fetch).
  - `src/obehy/release/`: migration runner (`control.schema_migration`, checksums), `control`
    schema (release, package, load, publication + history), static DDL generated from the
    vendored `serving-v5.json` (19 relations + `service_date`, `shape_line`, location `geom`),
    loader (hash/contract verification, COPY via pyarrow CSV, PK/index build, set-wise FK and
    row-count checks, unknown-enum warnings, attach in one transaction), activation through
    regenerated `active.*` views with NOTIFY, stack rollback, retention (active + 2
    predecessors + staged loads). New deps: psycopg 3, pyarrow. `compose.yaml` for PostGIS 17;
    CI runs the DB tests in a postgis service.
  - Validation: 129 tests (13 against PostgreSQL), ruff, pyright. Real load and activation of
    `20261006T194555Z`; the serving-v4 release `20261003T144231Z` is rejected.
  - Finding for the API: departure boards must drop each trip's final passenger call. PID leaves
    pickup allowed there, and CZPTT run parts meet at the line change (Os 8503 arrives at
    Nymburk as S31 and continues as S2 → Poděbrady, linked by an in-seat transfer).
  - Remaining: `release fetch`; GTFS paths and resolver version in the publication; inference
    indexes.

- **2026-10-06** — Realtime replay (§5.1): 25 hours of DÚK, SŽ and Arriva Express payloads
  resolved against the v5 release; dossiers updated with the results. Findings: Arriva's
  `lastStopName` is the next stop and `updated` is local time; DÚK `Delay` is signed (unsigned
  for the DPmÚL and Teplice fleets), DÚK also carries trains (resolved through CZPTT by train
  number), and vehicles keep stale trip keys while positioning; DÚK vehicle chains are 90%
  same-stop links. Fixes in JrUtil found along the way: overlay `call_key` positions (`0d85ece`),
  CZPTT call features and stopless in-seat transfers (`b65cc9b`), and date-by-date JDF version
  resolution for DPmÚL's parallel versions (`6a86278`; bounded old/new merge comparison on 804
  urban-rail batches and 518 bus lines: no overlapping versions, only corrections). Validation:
  JrUtil `dotnet test` 309/309. The replay became a repo tool on 2026-10-08.

- **2026-10-06** — Serving schema 5.0 implemented in JrUtil (§6): writer, `validate-package`
  enumeration/prefix/key-encoding/trip-part/GTFS-projection/source-digest checks, contract
  `serving-v5.json` normative, `serving-v4.json` removed, golden expectation `serving-v5.txt`.
  Oběhy's manifest gate accepts any `5.<minor>`. Validation: JrUtil `dotnet test` 304/304; Oběhy
  unit tests, ruff, pyright clean. Skipped: the bounded real-data run (no golden inputs on disk).

- **2026-10-05** — Serving schema 5 drafted (§6) after a v4 fitness check on the 2026-10-03
  release: CZPTT trips already link to their PA through `czptt_pa_id` bindings (all 583,171
  calls align, 53 corrected times differ); GTFS `stop_times` equal the passenger `trip_call`s in
  both feeds; CZPTT `source_snapshot_sha256` is all zeros; `location.domain` is `scheduled`
  everywhere. The planned CZPTT contract checks and the DB foundation were dropped in favour of
  v5. `BASE_PLAN.md` now targets v5. Validation: documentation and draft JSON only.

- **2026-10-05** — daily `build` workflow (`.github/workflows/build.yml`).
  - 02:30 UTC and on demand: `obehy build --estimated-posts --memory-budget 8GiB` on
    `ubuntu-latest`, work on `/mnt`, JrUtil and geodata from their standalone `main`.
  - Caches the merged OSM snapshot plus derived extracts per month (`--refresh-osm` only on a
    miss) and the routing cache per run; publishes `build-<run-id>` Releases (release.json + one
    tar per package), keeps 14; run logs/diagnostics as 14-day artifacts.
  - Validation: actionlint clean. Not yet run on Actions.
- **2026-10-05** — `obehy rt record` (core runtime step 1).
  - Polls the channels in `src/obehy/data/realtime/sources.toml` (DÚK 15 s, SŽ 30 s, Arriva
    30 s) into `data/rt-raw/<source>/<channel>/<UTC date>/`: an `index.jsonl` line per poll
    (errors included) and content-addressed zstd objects. New dependency: `zstandard`.
  - Arriva's fleet-wide GraphQL feed is reduced to Arriva Express before storage
    (`arriva-express@1`; source size and hash are kept in the index). Arriva exposes no trip
    number: introspection is off, no trip fields or arguments exist, and there is no detail
    endpoint.
  - Validation: Oběhy unit 91, ruff and pyright clean; a live `--once` run and a 2-minute run of
    all three channels. Storage is about 6.5 KB per DÚK poll and 28 KB per SŽ poll (about
    120 MB/day). Remaining: record several days on Linux, then answer the dossiers' open
    questions from the capture.

- **2026-10-05** — JrUtil `d26bf0b`: `location.district_code` now carries the JDF okres code,
  and the regional overlay keeps base location metadata (municipality, district, nearby place,
  country, coordinate precision); before, every one of these columns was null in the published
  `jdf` package. New overlay test; Release suite 303 passed. Takes effect with the next build.

- **2026-10-05** — Architecture rewrite of `BASE_PLAN.md` for the core runtime.
  - Decided: two feeds (`jdf`, `czptt`); the file registry is the permanent identity model (no
    identity service; `IDENTITY_REGISTRY.md` removed; `jrutil-identity-v1` is final); builds on
    GitHub Actions; one realtime process with in-memory state and a Postgres log.
  - New realtime design: fact-based trip inference with date inference, rail runs, interval
    timeline engine, progress integrity on A→B→A routes, own GPS delay, pluggable travel-time
    providers for long segments only, learned circulations.
  - Validation: documentation only; no code or tests changed.

- **2026-10-02/03** — Two complete live `obehy build` runs published (`20261002T184241Z`,
  `20261003T144231Z`; timings under Last validation evidence). The 2026-10-03 run used the
  freshly seeded stop registry and serving schema 4. An earlier 2026-10-03 attempt failed on a
  missing JDF post-candidate OSM extract (`obehy-osm build` fixes it).

- **2026-10-03** — Serving schema 4 (bundle v3), the final pre-core contract revision.
  - Zones: `fare_system`, `fare_zone` removed; zones are codes with an optional system, kept on
    the route stop slot when all its calls agree, otherwise on the calls; `location_zone` is the
    per-stop union.
  - `route_stop`: merged per route direction from the final calls of every producer (LCS
    alignment, one slot per visit); `trip_call.route_stop_id` and restrictions point at it.
  - Removed `route_segment`, `identifier_alias`, `object_origin`, `binding_evidence` and the
    null `source_run_id`/`source_duty_id`; `validate-package` checks foreign keys.
  - Oběhy accepts only bundle v3 / schema v4.
  - Validation: JrUtil Release 302 tests; Oběhy unit 75, ruff and pyright clean.
    No golden-subset or live run yet: route-stop merge cost, zone row counts and FK validation
    time on national data are unmeasured.

- **2026-10-03** — Stop-ID registry (§2).
  - JrUtil `--stop-registry`/`--stop-registry-candidates` for `merge-jdf`, `jdf-to-bundle` and
    `regional-gtfs-overlay`; `source_stop_metadata` gains `okres` and `stop_id_provisional`.
  - jrunify-ext-geodata `registry/` plus `registry.py validate|promote`.
  - Oběhy passes the registry and keeps the review CSVs in the release.
  - Validation: JrUtil Release 296 tests; Oběhy unit 75, ruff and pyright clean; geodata
    `test_registry` passes. No live or bounded real-data run yet.

- **2026-10-02** — Speed pass and routing cache.
  - JrUtil: CZPTT 305 → 33 s, bundle-posts 392 → 182 s, overlay 232 → 170 s on the golden
    subset; CZPTT, overlay and the no-posts bundle are byte-identical.
  - Road thread identities are now deterministic (canonical walk); a few estimated posts change.
  - `obehy build` passes `--routing-cache` by default (`workdir/cache/routing`,
    `--no-routing-cache` to disable). Entries are revalidated per graph tile, so they survive daily
    demand clips and monthly OSM updates where the network did not change.

- **2026-10-01** — Learned post scorer by default; post-inference and overlay cuts.
  - `obehy build --estimated-posts` passes `learned-v1.json` unless another policy is named.
    On the golden subset, calls left at the stop centroid fall from 354k to 186k.
  - Removed evidence-backed replay, review GeoJSON, diagnostic labels, the
    `derived_post_scores` table, side groups and same-stop pairs. Bundles always route live;
    capture and `jdf-export-post-features` remain for retraining.
  - Overlay: one combined-source path (profile schema v4, capabilities as a list); calibration,
    publication flags, coverage floors, route/trip overrides and unread reports removed. The
    PID Národní třída stop override now applies (it was silently ignored).
  - Validation: JrUtil Release 274, post-scorer 26, Oběhy unit 70, ruff and pyright clean.
    Golden gate `learned` → `cuts`: GTFS, serving and diagnostics identical in all four
    packages; only compiler provenance and build-spec hashes differ.
