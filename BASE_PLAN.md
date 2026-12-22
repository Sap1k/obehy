# Oběhy — Czech Nationwide Public-Transport Data Platform

## Authoritative architecture plan

**Working goal:** build **Oběhy**, a nationwide Czech public-transport data platform that:

- publishes two coordinated nationwide GTFS Schedule feeds: road and urban transport from JDF
  (`jdf`), and rail from CZPTT (`czptt`);
- overlays higher-quality regional and operator data onto the national conversions;
- publishes fused GTFS-Realtime feeds for each static feed;
- infers trips, delays and vehicle circulations (*oběhy*) from realtime sources of very
  different quality;
- powers a public vehicle and departures map;
- preserves Czech-specific identifiers and metadata where useful;
- supports dynamic platforms/posts, alerts, vehicle details, train compositions and historical
  arrival/departure data;
- runs as a community project on one application server.

Additional regions and providers must be addable incrementally without rewriting the frontend or
the core matching logic. Adding a realtime source should mean writing a connector that emits
facts, a manifest and fixtures, not a new matcher.

`PROGRESS.md` holds the current state and working backlog. The executable static contract is
JrUtil's `docs/PRODUCTION_CONTRACT.md` together with its `contracts/serving-v5.json` (serving
schema 5.0, bundle v3), vendored in Oběhy as `src/obehy/data/serving/serving-v5.json`. Serving
versions are `major.minor`: a minor version only adds relations, nullable fields, enumeration
values or namespaces, and Oběhy accepts every minor of its major.

---

# 1. Architecture and ownership

```text
GitHub Actions: obehy build ──► GitHub Release (release.json + jdf/ + czptt/ packages)
                                        │  pull, verify hashes
application server:                     ▼
  obehy release fetch → obehy release load ──► PostgreSQL + PostGIS ◄─────────────┐
                                                control / static / rt              │ observation log,
                                                  │        ▲ NOTIFY publication    │ events, current
                                                  │        │                       │ state projection
           upstream realtime APIs ──► obehy-rt worker (one Rust process, in-memory state)
                                                  │
                                                  ├─► /gtfs-rt/{jdf,czptt}/*.pb (atomic files)
                                                  ▼
                                          obehy api (FastAPI) ──► /api/*, /gtfs/{feed}.zip
```

Ownership:

- **JrUtil** compiles every static build: national JDF and CZPTT conversion, regional overlays,
  stop and post identity, GTFS and the typed serving package. It is the only static compiler.
- **The GitHub Actions pipeline** runs `obehy build`, which acquires sources, drives JrUtil and
  publishes one immutable release. **Static feeds are never built on the application server.**
- **Oběhy on the application server** fetches releases, loads them into its PostgreSQL mirror,
  activates them atomically, runs the realtime core and serves the API and feeds. It never
  compiles, reconciles or arbitrates static source data.
- **Identity** is owned by JrUtil's deterministic ID rules plus the reviewed, append-only
  registry files in `jrunify-ext-geodata/registry/` (section 6). There is no identity service.
- **MOTIS** remains the connection-search engine and the source of the route-shapes companion
  (section 17).

Oběhy is a **modular monolith**: one Python package (`src/obehy/`) and one Rust program, the
realtime worker `obehy-rt` (`rust/`, an image of its own; `docs/RUST_PORT.md`), with a few
processes. The two meet only through PostgreSQL, the raw archive, the GTFS-RT files and the
shared TOML (policy and connector manifests); nothing calls across. On the application server:

```text
obehy release fetch|load|activate   one-shot, run hourly by the server stack
obehy ref import                    one-shot: curated reference datasets → ref.*
obehy-rt worker                     long-running realtime worker (Rust); the only upstream I/O
obehy jobs                          nightly set-wise SQL (vehicle days, circulations, retention)
obehy api                           FastAPI; never calls upstream
web                                 React static assets in nginx
motis                               later: managed MOTIS instance
```

`ARCHITECTURE.md` draws these processes, the connector contract, the vehicle and tour model and
the public identity contracts as diagrams.

There is no job queue, message broker or stream processor. PostgreSQL, the filesystem and one
realtime process are enough for one machine. Revisit only when measurements show otherwise.

---

# 2. Project scope

## First public release

- nationwide static data from JDF and CZPTT as two GTFS feeds, with the PID and IDS JMK overlays;
- stable public stop, route and trip IDs from the JrUtil identity rules and reviewed registry;
- the static mirror loaded and activated through Oběhy;
- DÚK realtime (buses and trains) and SŽ rail realtime, fused per train;
- PID realtime from the Golemio APIs, and PID alerts from GTFS-RT;
- realtime for long-tail sources without trip IDs, starting with Arriva Express;
- delay derived from Oběhy's own GPS progress where that beats the source's delay;
- per-feed GTFS-RT and a project API with scheduled and realtime departures;
- a basic map of vehicles and departures.

## Later capabilities

- learned vehicle circulations (*oběhy*): trip forecasts, knock-on delays, expected vehicles;
- additional regional static feeds and realtime connectors;
- dynamic bus posts and train platforms;
- inferred arrivals, departures and pass-through events, and historical punctuality;
- vehicle registries and features;
- ČD train compositions, and 55p.cz compositions after explicit permission;
- external travel-time providers for long coach segments;
- historical trip replay.

---

# 3. Non-negotiable design rules

1. Public IDs come from JrUtil's identity rules and the reviewed registry, never directly from a
   mutable source-local ID.
2. Never recycle public IDs.
3. Never replace an entire trip with a regional trip that only covers part of it.
4. Overlay fields and journey segments, not ZIP files as opaque units.
5. Keep every realtime observation with provenance, even when it loses arbitration.
6. Never interpret a coarse zero-minute delay as proof that a vehicle is exactly on time.
7. Never average contradictory vehicle positions.
8. Never expose railway pass-through points as passenger stops.
9. Never publish a realtime platform/post assignment that cannot be mapped to a boarding point in
   the active static build.
10. Never broaden a regional alert beyond the area or journey segment it actually affects.
11. Activate a new static release and its realtime mappings atomically.
12. Quarantine ambiguous matches instead of guessing. An inferred match is accepted only when it
    is unique by a policy margin, and its explanation is retained.
13. Trip progress never jumps backwards or skips unvisited calls without evidence. A bad
    observation holds the state; it does not move it.
14. Prefer a degraded but valid feed over publishing corrupted data.
15. Every static build must be reproducible from stored input snapshots and configuration.
16. Every realtime output must be reproducible by replaying the archived source payloads.
17. Every selected realtime value must be explainable by its source, timestamp, method and
    confidence.
18. GTFS is not the semantic archive: every useful JDF 1.11 fixed code, note, restriction and
    connection claim must survive in a typed serving relation at its original scope.
19. Preserve each JDF code's actual closed- or open-world semantics. A useful GTFS approximation
    may coexist with, but never replace, the exact typed fact needed by Oběhy and NeTEx.
20. A NeTEx v2.0.0 export with zero unexplained semantic loss is the acceptance gate for the
    static serving model. See `JDF_SEMANTICS.md`.

---

# 4. Implementation stack

## Static build (GitHub Actions)

- **Python 3.14** — `obehy build`: source acquisition, GVD resolution, OSM snapshot, the build
  specification, validation and publication.
- **Rust and jrutil-rs** — national conversion, overlays, identity, the filtered feed, GTFS and
  serving packages.
- **Parquet** — the typed serving relations.

## Application server

- **Python 3.14** — the API, release loading, migrations, `obehy jobs` and the diagnostics
  over the worker's output.
- **Rust** (stable) — the realtime worker `obehy-rt`: tokio, tokio-postgres (binary COPY),
  reqwest with rustls, prost for GTFS-RT; the core and the decoders synchronous and free of I/O.
- **PostgreSQL + PostGIS** — the static mirror, the realtime log and projections, history.
- **psycopg 3** with raw SQL migrations; no ORM.
- **pyarrow** — reading serving Parquet and encoding it for COPY.
- **FastAPI** — project API, feed endpoints and debugging endpoints.
- **prost** (Rust) encodes GTFS-RT; **gtfs-realtime-bindings** decodes it for `obehy rt
  check-gtfs-rt`.
- **Parquet** — cold historical archive.

## Frontend

- **React**, **MapLibre GL JS** for the map and **deck.gl** for the vehicles drawn on it.

## Deployment

- systemd units (or Docker Compose) on one server; reverse proxy for public endpoints;
- one PostgreSQL server;
- local filesystem directories for releases and the raw realtime archive;
- GTFS-RT files written atomically and served directly by the reverse proxy.

---

# 5. Repository layout

```text
obehy/                         (this repository)
├── src/obehy/
│   ├── cli.py                 obehy build and the command entry points
│   ├── pipeline/              shared static-build plumbing
│   ├── static_build.py, national_jdf.py, national_czptt.py, regional_overlay.py, ...
│   ├── release/               commands, contract, ddl, load, activate, migrate, migrations/
│   ├── reference/             importers/ (one per dataset), load (versioned snapshot → ref.*)
│   ├── realtime_config.py     what Python reads of the policy and manifests; Prague
│   │                          time at the edge
│   ├── realtime/              what Python keeps: jobs.py, disk_guard.py (retention),
│   │                          gtfs_rt_check.py, the replay diagnostics over the
│   │                          worker's output stream (replay_report.py, evaluate.py, ...)
│   ├── api/                   FastAPI app, /api/v1 routers, debug
│   └── data/                  versioned rules and policies; realtime/sources/
│                              (connector manifests), realtime/sql/ (compiled into obehy-rt)
├── rust/                      the realtime worker, a Cargo workspace (rust/README.md)
│   ├── obehy-core/            time (the only time conversions, section 19.3), geo,
│   │                          model (facts, instances, effects), config, index (section
│   │                          18.3), infer (keyed, keyless), timeline, core (step),
│   │                          runner, publish (GTFS-RT), vehicles (section 27); no I/O
│   ├── obehy-sources/         connectors: readers, declarative decoding, normalizers,
│   │                          code decoders; bytes in, facts out (section 18.2)
│   └── obehy-rt/              the binary: worker/ (core thread, pipeline, reorder
│                              buffer), scheduler, fetch, egress, demand, lookups
│                              (section 18.2), store/ (the writer), archive, record,
│                              replay, warm, bench, compare
├── web/                       Vite + React frontend
├── config/                    obehy.example.toml, local config (not committed)
├── docs/sources/              one dossier per realtime source, with its quirk ledger
├── tests/                     unit/, db/; realtime/ (corpus, compare windows), golden/
│                              corpus-stream/ (the pinned output streams)
├── Dockerfile                 server (Python) and worker (obehy-rt) image targets
├── deploy/compose.yaml        the server stack
├── compose.yaml               PostGIS for development and DB tests
└── converters/
    ├── jrutil/                pinned submodule
    └── jrunify-ext-geodata/   pinned submodule (geodata and identity registry)
```

Dependencies point inward: `obehy-rt` → `obehy-sources` → `obehy-core`. `obehy-core` uses no
I/O crate, `obehy-sources` neither I/O nor an async runtime; only `obehy-rt` has tokio,
PostgreSQL and HTTP. A test over `Cargo.lock` (`obehy-rt/tests/dependency_direction.rs`)
enforces this in CI. On the Python side, import-linter contracts keep the API off the realtime
modules (only `realtime_config.py`) and the diagnostics off the database. Live operation and
replay run the same core; there is no replay-only twin of any core rule.

JrUtil and JrUnify-Ext-GeoData are developed in their standalone checkouts and pinned here. The
route-shapes companion lives in jrutil-rs (`route-shapes/`), pinned to the osr commit that MOTIS
release `v2.11.0` (`dc441d684099afbf4ce82d605f26e46504c70c28`) uses, initially.

---

# 6. Identity

There is no identity service. Public identity consists of:

1. **Deterministic JrUtil ID rules** that derive IDs from stable source identities:

   ```text
   jdf:route:<cis line>                     regular line route
   jdf:route:<cis line>:detour              výluka timetable route
   jdf:trip:<line>:<yymmdd>[:det][:<hash>][:pN]:<cis trip>
   czptt:stop:<country>:<SR70>              railway primary location
   czptt:stop:<country>:<SR70>:platform:<n> railway platform
   czptt:route:…, czptt:trip:<PA id>:<part>, czptt:block:<PA id>
   ```

2. **The reviewed, append-only registry** in `jrunify-ext-geodata/registry/`, for identities
   that the sources do not keep stable:

   ```text
   stops.csv            jdf:stop:<N>  ← (town, district, nearby place, okres, country, coordinates)
   posts.csv            posts of a registered stop, including pinned inferred est:<k> posts
   overlay_places.csv   source-native stop places created by regional overlays
   ```

   - The compiler's JDF merge preloads registered stops, so `jdf:stop:N` does not depend on
     batch order. Same-named stops are split by reference coordinates; ambiguity is quarantined.
   - An unregistered stop gets a provisional number ≥ 1 000 000 000 hashed from name, okres and
     country, and it appears in the release's `stop-registry/` candidate CSVs.
   - `registry.py promote` adds reviewed rows. Rows are never deleted or renumbered; retirement
     is a status change. A future redirect or alias is another reviewed registry file applied
     by JrUtil.

Stability scope, stated honestly:

- stop, post and rail-location IDs are stable across builds;
- route IDs are stable while the CIS line exists;
- **trip IDs are stable for one timetable version** of a line. A new version (`yymmdd`) yields
  new trip IDs. Realtime never depends on trip-ID stability across releases because it resolves
  through timetable-stable keys (CIS line + CIS trip, train number, source bindings) against the
  active release.

Every package declares `identity_contract = "jrutil-identity-v1"` and the identifier namespaces
it uses. Oběhy stores every ID as unrestricted text.

Surface (JDF) and heavy-rail (CZPTT) identities never merge. Their namespaces are disjoint, which
is also what lets the two feeds share one database without stitching.

## 6.1 Identity claims versus source bindings

1. An **identity claim** is an explicit source assertion such as a CIS line, CIS trip, CIS stop
   or a trip ID documented to contain a CIS trip. JrUtil validates it against the national
   snapshot.
2. A **source binding** links a source-local object (a PID or IDS JMK GTFS trip, stop or route)
   to a public entity after identifiers, calendars and structure have been considered. Bindings
   are published in `source_key` (with the binding method) and, where call sequences differ,
   `call_key`, both with explicit identifier namespaces.

Never copy a guessed CIS identifier into normalized source data to make matching look uniform.
Store the original fact and the binding separately. Trivial transformations of identifiers by a
realtime API (prefixes, padding, formatting) are normalized by that source's connector and
documented in its dossier; they are not an identity mechanism. A source that gives only a public
line number supplies it as a `LineRef`, and the inference engine resolves it (section 19).

Treat a provider-supplied operational-to-static crosswalk as a candidate relation, not a unique
dictionary. IDS JMK `api.txt`, for example, maps `(source line code, course/train number)` to a
GTFS `trip_id`; the same key can map to several rows for different calendars. Resolve by
operating date and context; quarantine what stays ambiguous.

---

# 7. Stop and location model

A single generic "stop" entity is insufficient. The model distinguishes three classes.

## 7.1 Stop place

A rider-facing geographic place or station, such as `Praha, hlavní nádraží` or
`Teplice, Benešovo náměstí`. Used for search, map labels, nearby-departure grouping,
interchange grouping, parent-station relationships, and accessibility and place-level metadata.

## 7.2 Boarding point

A concrete place where passengers board or alight: a platform, track, post or direction-specific
pole. A stop place may have many boarding points. A stop place with boarding points also has an
**unspecified** child (`…:unspecified`); calls without a known post or platform use it until an
exact claim exists.

```text
czptt:stop:CZ:<SR70>               stop place
czptt:stop:CZ:<SR70>:unspecified   unspecified boarding point
czptt:stop:CZ:<SR70>:platform:1    platform 1
```

Realtime can reassign a call to a known boarding point of the same stop place (section 24).

## 7.3 Operational point

A location used for vehicle progress and timing, but not shown as a passenger stop: a railway
station passed without stopping, a junction, a block or timing point, a non-passenger CZPTT
location, potentially a bus timing checkpoint.

Operational points stay outside public `stop_times.txt`. A railway location keeps its SR70
identity whether a call is passenger-facing or operational-only. Operational points are
`location` rows of kind `operational_point`, and the calls at them are non-passenger rows of the
trip's `trip_call` sequence, used by the realtime core (section 19.4).

## 7.4 Disjoint transport domains and nearby presentation

Locations belong permanently to either the `surface` or `heavy_rail` domain. National JDF defines
the surface domain and national CZPTT defines heavy rail. They never resolve to the same stop
place, even when a railway station and bus stop share a name and coordinates.

Boarding points remain children of exactly one stop place in the same domain. Regional sources
that contain both domains, such as PID, classify each source object before matching.

The API and frontend may show nearby places of both domains together. That is presentation and
walking-transfer behaviour, not an identity merge.

**Station grouping.** A railway station shares its search result and its board with the surface
stop in front of it (`Kolín` with `Kolín,nádraží`). The pairing is decided once per release, at
activation, into `control.station_pairing` (one row per served station: outcome, reason, the
rule's own choice and the candidates it saw) and read through `active.stop_group`; IDs, boards
and history stay per stop place. The rule (versioned policy `data/stops/station-pairing-v1.toml`):
of the served surface stop places within 400 m, the nearest three, the one whose name says it is
the station's stop (`žel. st.`, `hl. n.`, `Bahnhof`) wins, else the nearest. Two named
candidates, or with none named the nearest two, within 40 m of each other are a tie and stay
`ambiguous`, ungrouped, never guessed. Curated overrides reviewed in git
(`jrunify-ext-geodata/stops/station-pairs.csv`, `ref.station_pair`) force a pair or keep one
apart; importing them pairs the active release again whenever its pairing is not current. `/debug/station-pairing` lists the
ambiguous stations with their candidates, and the overrides gone stale or made redundant.

---

# 8. Stop continuity across national exports

Czech national JDF exports do not provide immutable stop IDs. Continuity comes from the registry
(section 6):

1. registered stop by `(town, district, nearby place, okres, country)`, split by reference
   coordinates when names repeat;
2. stable identifiers such as PostID or ASW ID where genuinely supplied (overlays);
3. otherwise a provisional hashed number and a registry candidate for review.

Structural signals (coordinates, serving routes, neighbouring stops, mode, boarding points,
coordinate shift) are review evidence. They never override a conflicting registered identity
automatically.

Each build reports, in the release's `stop-registry/` output and diagnostics:

```text
Registered stops matched
Provisional (unregistered) stops
Ambiguous same-name stops (quarantined)
Large coordinate shifts against the registry
Registry candidates for review
```

A sudden increase in provisional stops should block publication of the release.

---

# 9. Route and trip identity

## 9.1 Road, tram and urban transit

The timetable-stable trip key is `CIS line + CIS trip`. The operating instance is
`CIS line + CIS trip + operating date`. These are identities of the national timetable, not
mandatory fields in every regional overlay: a regional GTFS trip reaches them through a source
binding without exposing the CIS identifiers itself. `source_key` publishes the key mapping with
validity ranges.

## 9.2 Rail

The timetable-stable key is the train number. The operating instance is
`train number + operating date`. `source_key` publishes the mapping. CZPTT may split one train
into several GTFS trips (`:1`, `:2`, rail-replacement parts); `trip.run_key` and `run_part` group
and order them, and the realtime core treats the parts of one train on one date as one **run**
(section 19.4).

## 9.3 Realtime instances

```text
TripInstance = (feed, trip_id, service_date)        road
RunInstance  = (train_number, operating_date)       rail; projects onto its trip parts
```

The release-independent identity of an operating instance is the **journey**
`(feed, key namespace, key, service date)` (section 29). For rail the key is the **train
number**. A train that changes number en route (Os 8503 arriving at Nymburk as S31 and
continuing as S2) is two journeys joined by a `journey_link` of kind `continues_as`; trains
that split or join are linked with `splits_from` and `joins`. The CZPTT run (`run_key`) and the
TR are attributes of the journey. Physical continuity across links comes from vehicle
assignments and composition segments (sections 27–28), never from merging journeys. Several
PAs under one train number on one date are a keyed candidate set like any other: unresolvable
ones are quarantined.

---

# 10. Trip calls

The serving model uses one ordered call sequence per trip (`trip_call`) with passenger flags,
scheduled arrival/departure/passage, an optional boarding point, the route stop slot, pickup and
drop-off types, the timepoint flag and shape distance. For CZPTT the sequence is complete:
it includes the timing points passed without stopping, with passage times and the CZPTT
subsidiary location and active line code.

```text
10  Praha hl.n.     passenger=true
20  Praha-Libeň     passenger=false
30  Český Brod      passenger=false
40  Kolín           passenger=true
```

The GTFS export publishes only passenger calls. The realtime core uses the full sequence, so
non-stop railway points anchor delay estimates without being exposed to riders as stops.

---

# 11. JrUtil workstream

JrUtil owns the complete production static pipeline; its implementation is the Rust compiler
jrutil-rs. `obehy build` fetches the sources, writes a build specification naming every input and
output, and runs one compiler invocation:

```text
jrutil build --spec <run>/build.toml --progress-events
  [czptt]          national rail package from the CZPTT snapshot
  [jdf]            national JDF package from the two national exports, with estimated posts,
                   the PID + IDS JMK overlay, route shapes and the filtered road feed
```

The compiler validates every package it writes and leaves no invalid one. Every package manifest
names the compiler and its version and each source by ID and SHA-256; `release.json` records the
compiler checkout. Sources reach the compiler only as checksum-pinned local snapshots; live URLs
and credentials never enter its inputs.

The production package contains standard `gtfs.zip`, the typed Parquet serving relations with
fixed schemas, unique keys and resolving foreign keys, a manifest with sizes, SHA-256 hashes,
namespaces, source snapshots, feed version and identity contract, and bounded diagnostics. Bundle
v3 carries serving schema 5.0 (19 relations): one call sequence per trip including rail
pass-throughs, `source_key`/`call_key` lookups
with documented identifier encodings, closed enumerations, feed-prefixed IDs, and the typed
semantics in `service_note`, `assignment`, `connection_claim` and `travel_restriction`. `gtfs.zip`
is a pure projection of the relations. `JDF_SEMANTICS.md` is the normative preservation addendum:
GTFS is a projection of the typed facts, not their storage.

Resource rules:

- national-sized relations are streamed once per stage; the compiler may not retain or emit a
  second 17-million-row JDF call relation;
- stage duration, peak memory and row counts are recorded;
- after the first accepted production benchmark, unexplained performance regressions above
  15 percent fail the build gate;
- the build must fit a GitHub Actions runner. If it cannot, a self-hosted runner is the fallback,
  never the application server.

Contract items needed by the realtime core are resolved by serving schema 5: the JDF district
code is published separately from stop-name components (JrUtil `d26bf0b`), CZPTT operational
points are part of `trip_call`, and GTFS `stop_sequence` equals `trip_call.sequence` because GTFS
is projected from it.

Maintain tiny golden fixtures for one JDF bus route, one JDF trip with multiple posts, one CZPTT
train with passenger and pass-through points, one overnight service, and one export where local
source IDs change.

---

# 12. Static source precedence and overlays

Static overlays apply to road and urban transport (the `jdf` feed) only. **No regional static rail
data is used**: rail static is national CZPTT alone, and regional sources contribute to rail only
through realtime (section 13).

Generic GTFS merging is not sufficient. JrUtil's overlay compiler overlays selected fields,
calls, journey segments and metadata. It does not replace entire trips merely because a matching
trip exists. Every imported notice, zone, connection and travel restriction is a positive source
claim; a regional feed that omits a field makes no deletion claim against national data.
Precedence is resolved during compilation; runtime requests never scan Parquet or arbitrate
static source claims.

## 12.1 Field-level precedence

For every source, mode, coverage scope and capability, the versioned policy sets an integer
priority and one of:

```text
disabled       ignore this capability
fill_missing   use it only when no selected value exists
preferred      beat lower-priority eligible claims
authoritative  must win inside proven coverage or produce a blocking conflict
```

Capabilities include schedules/calendars, names/coordinates, posts/platforms, route display,
shapes, accessibility, zones/fares, notices, restrictions and connections. Equal-priority
conflicts are quarantined. Permission to add unmatched stops, routes and trips is configured
independently per source. Do not implement an implicit "PID wins everything" rule.

## 12.2 Entity-specific deduplication

- **Trips:** road/MHD by CIS line + CIS trip.
- **Routes:** road/MHD by CIS line; source route IDs remain bindings.
- **Stops:** PostID, ASW ID or CIS stop ID; explicit crosswalk; registry continuity; structural
  candidate for review; reviewed manual mapping; otherwise a new provisional identity.

## 12.3 Regional GTFS adapter and matching contract

GTFS identifiers are source-local unless the provider documents another namespace. Every adapter
preserves the original rows and emits typed hints or identity claims; it never manufactures CIS
identifiers. Raw custom columns and companion files (such as IDS JMK `api.txt`) stay in snapshot
storage so adapter rules can be audited and replayed.

Static road/MHD matching order:

1. documented CIS line/trip claims, validated against the national snapshot;
2. an already reviewed source binding that remains structurally consistent;
3. candidate routes constrained by operator, mode, validity, public designation and geography;
4. operating-instance comparison by active service date, ordered stops and scheduled times;
5. a reviewed manual binding;
6. unresolved or ambiguous quarantine.

Names, public line numbers and zero-padding may generate candidates but never establish a CIS
identity on their own. Route, trip, stop and post resolution stay independent, so useful post or
shape data is not discarded because another entity is unresolved. When rows with different CIS
trips have identical calls and times, compare calendars; if ambiguity remains, trip-specific
replacement stays quarantined.

---

# 13. Rail: national static, regional realtime

Rail static data comes only from national CZPTT. Regional GTFS rail trips (PID, IDS JMK and
others) are never overlaid onto CZPTT and never published as separate trains.

Regional and operator sources still matter for rail in realtime, and they usually cover only part
of a train:

```text
CZPTT run:      Cheb -> Plzeň -> Beroun -> Praha -> Kolín -> Pardubice
SŽ:             ===================================================  (whole run)
PID realtime:                     ==================                 (inside PID's area)
DÚK realtime:   (none on this train)
```

So a rail run regularly **gains and loses sources en route**. The realtime core (section 19.4)
treats this as normal:

- each source's evidence applies to the calls it actually describes; a source never truncates
  or extends the run;
- when a source starts reporting mid-run, its first observations must agree with the run's
  current progress (section 20.4) before they move the state;
- when a source stops reporting at its area boundary, that is coverage ending, not a stale or
  failed train; the run continues on the remaining sources, or on propagation from the last
  anchor until a source picks it up again;
- the selected position and delay hand over between sources without jumps: a new source's
  values must be continuous with the current state within the plausibility rules, or they are
  held until consistent.

# 14. Static stop and post overlays

A regional source may provide exact posts where the national feed provides only the stop place.
The compiler resolves both to the same stop place, resolves or creates the post, binds the source
post ID, assigns that boarding point only to matching trip calls, and leaves other calls at the
stop place's unspecified boarding point.

```text
Trip 1 -> post B
Trip 2 -> post D
Trip 3 -> unspecified boarding point
```

## 14.1 Flat regional stop feeds

Do not assume a parentless GTFS `location_type=0` row is a complete stop place. Many feeds publish
one boarding post per GTFS stop without `parent_station`. Import such rows as source
boarding-point observations and resolve their grouping separately from identity, preferring:

1. a valid explicit `parent_station`;
2. a documented stop-place key such as PID `asw_node_id` or DÚK `cis_stop_id`/`duk_stop_id`;
3. reviewed provider-specific parsing of a source stop ID;
4. a grouping carried forward from an earlier snapshot;
5. structural candidates (name, coordinates, call structure, post labels);
6. otherwise a singleton source stop place.

Similar names and nearby coordinates may generate candidates but must not silently merge railway
facilities, grade-separated stops or similarly named nearby places. Uncertain groupings remain
unresolved rather than forcing a false merge.

## 14.2 Regional coverage never limits the national stop universe

The national baseline defines timetable completeness. A regional feed may add a stop place, posts
or exact call assignments, but its trip coverage never determines which trips may use that stop.
Creating or matching posts never assigns them to every call at the stop.

---

# 15. Static build and release pipeline

## 15.1 Build (GitHub Actions)

The `obehy build` workflow runs on GitHub Actions on a schedule and on demand:

1. resolve the GVD year, the GVD bridge (the first 7 days of the next GVD when its cutover is at
   most 7 days away) and the reference date;
2. restore caches (OSM snapshot, routing cache) and validate the OSM manifest;
3. download each static source, store the raw bytes by SHA-256 and record a source manifest
   (source, retrieval time, URL or method, checksum, declared version, licence);
4. build jrutil-rs at its pinned commit;
5. compile both packages, the overlay and the filtered JDF feed in one `jrutil build`;
6. validate both production packages and the official GTFS validator;
7. publish the release only when every configured gate passes.

## 15.2 Release

A release is one immutable, content-addressed directory, published as a GitHub Release:

```text
release/<run-id>/
├── release.json        run id, packages with manifest SHA-256 and feed_version, build inputs
├── jdf/                production package: gtfs.zip, serving/, manifest.json, diagnostics.json
├── czptt/              production package
├── jdf-filtered/       derived plain GTFS (gtfs.zip, filter and line reports)
└── stop-registry/      registry candidate CSVs for review
```

Source snapshots, orchestration logs and detailed diagnostics are retained as workflow artifacts
for the configured period.

## 15.3 Gates and last-known-good

Publication is blocked by manifest/hash/schema, referential-integrity, domain, identity,
required-mapping, configured count/drift and official GTFS validation errors. Warnings stay
advisory unless a versioned gate promotes them.

If a regional source fails validation, has catastrophic match-rate changes, contains ambiguous
trip mappings or loses required identity fields, its last-known-good snapshot is used only when
that source explicitly enables fallback and the snapshot is within its maximum age. Otherwise the
optional overlay is omitted and diagnosed. One broken upstream source must not destroy the
nationwide feeds.

---

# 16. Static publication and the Oběhy mirror

## 16.1 Fetch and load

On the application server:

1. `obehy release fetch` polls for new releases, downloads, verifies every hash against
   `release.json` and the package manifests, and unpacks into `data/releases/<run-id>`.
2. `obehy release load` verifies the contract versions (serving schema major 5), then:
   - builds each package load as standalone tables in `static.*` (one LIST partition per load);
   - streams every relation through COPY (Parquet → CSV encoded by pyarrow);
   - builds indexes after loading, matching the parents' so ATTACH adopts them;
   - checks counts, keys and references set-wise; unknown enumeration values are warnings;
   - derives non-semantic helpers: `service_date` (service × operating day over the service
     horizon), PostGIS geometry for locations and shapes, and the inference indexes;
   - attaches all partitions and records the load in `control`, in the same transaction.
3. `obehy release activate` switches `control.publication` in one transaction (GTFS files, static
   mirror, source mappings and realtime resolver version together), recreates the `active.*`
   views over the two active loads (literal load ids, so partitions are pruned at plan time) and
   sends `NOTIFY obehy_publication`. Readers query `active.*` only. `--rollback` returns to the
   publication that preceded the current one.

A failed load leaves no attached partitions. The active release and its most recent
predecessor keep their database payloads; older releases keep only metadata.

The loader never performs identity matching, trip collapse, overlay precedence, fuzzy matching or
static claim arbitration.

## 16.2 Database

```text
control   release, package, load, publication (+ history), source health, configuration digests
static    the serving relations per package load, plus derived helpers
ref       curated reference datasets (vehicles, models, bindings, rosters, media) per version;
          a mirror of git-reviewed files, never a source of truth
rt        realtime observations, events, conflicts, alerts, assignments, compositions,
          lookups, current-state projection
history   journeys with schedule snapshots, actual events, vehicle days, circulation model
          (section 29); never references static.*
```

All public IDs are unrestricted text. Migrations are raw SQL, versioned in
`src/obehy/release/migrations/`. The static DDL is generated from `contracts/serving-v5.json` so
column types cannot drift from the contract.

## 16.3 Two feeds

| Feed | Static | Realtime |
|---|---|---|
| `jdf` | `/gtfs/jdf.zip` | `/gtfs-rt/jdf/{trip-updates,vehicle-positions,alerts}.pb` |
| `czptt` | `/gtfs/czptt.zip` | `/gtfs-rt/czptt/{trip-updates,vehicle-positions,alerts}.pb` |

`/gtfs/manifest.json` lists the active release, both `feed_version`s and hashes; versioned copies
are available under `/gtfs/versions/<run-id>/`. Each GTFS-RT feed names its static
`feed_version` and refers only to its own feed's IDs. The project API is feed-agnostic: a stop's
departures mix both feeds.

## 16.4 Typed semantic subset

The typed relations are not optional. `assignment` preserves route, trip and call features
(reservations, bicycle and luggage carriage, vehicle accessibility, on-request and conditional
operation), stop accessibility, facilities and interchange hints, and note links, each with its
original JDF code and source object. `service_note` preserves `Udaje`, `Caskody` and `Mistenky`
verbatim and typed. `connection_claim` preserves `m`/`M` at the supplied specificity, including
unresolved claims. `travel_restriction` retains its original scope.

CZPTT uses the same relations: notes stay lossless; codes `17`/`34` become wheelchair-capable
vehicle features; `22`/`26`–`29` positive bicycle features; `36` an authoritative bicycle
prohibition. Only whole-trip, all-date claims enter GTFS trip flags. Activity `0030` is both an
`on_request` call feature and GTFS pickup/drop-off type `3`. Rail-replacement boundaries use
stop-pair `transfer_type=2` rows with `min_transfer_time=0`. Only uniquely resolved connection
claims become `transfer` rows.

---

# 17. MOTIS route-shapes companion

Shape generation is part of the static build on GitHub Actions: an optional phase of JrUtil's
package writer, switched on for the final packages (`jdf` after the regional overlay, and
`czptt`), so shapes are in the relations before `gtfs.zip` is projected and the manifest
is written, and its output ships in the release. It is an internal build tool, not an Oběhy
API, and has no pfaedle fallback. The application server only loads the resulting shapes.

**Status: built and enabled in the nightly build.** Until a release carries generated shapes,
the realtime core uses stop-to-stop polylines (section 21.2).

Every shape is generated: regional feeds' shapes are not taken (the overlay policies leave the
`shapes` capability off), so all trips get geometry of one method and quality, and distances of
one meaning. A trip without a shape is preferable to a build failure.

## 17.1 Companion boundary

A thin C++ CLI in jrutil-rs's `route-shapes/` against a pinned **osr** (MOTIS's routing
library) map-matches stop patterns directly. It does what MOTIS's import-time `route_shapes` does
per route (`osr::map_match` with the class profile, then segments concatenated by
`segment_offsets_` into one polyline with per-stop offsets), but without a Nigiri timetable, a
GTFS round-trip or a MOTIS server:

```text
obehy-motis-shapes extract --osm <routing.osm.pbf> --graph <dir> --key <text>
obehy-motis-shapes route   --graph <dir> --patterns <patterns.csv> --out <dir>
                           [--cache <dir>] [--threads auto|N]
```

Oběhy prepares the routing PBF and the graph (`extract`) and passes them to JrUtil
(`--route-shapes=<companion> --route-shapes-graph [--route-shapes-cache]`).
Without these options a package is exactly what it would be without the phase.

In its `route-shapes` phase, after `trip_call` is final, JrUtil reduces the trips to distinct
(class, ordered match-point coordinates). Classes map to osr profiles: bus, coach and trolleybus
→ `bus`; tram, metro and rail → `railway`; water → `ferry`. Cable modes and funiculars have no
profile. CZPTT railway points with coordinates (`passenger_service = false`) are extra match
points that hold the line through junctions. Calls whose coordinate is estimated or missing are
left out as match points and get no offset. Unsupported modes stay unshaped.

The cache is keyed by the routing PBF hash, the osr commit, the profile, the simplification
tolerance and the pattern. Cold and warm runs over identical inputs must be byte-identical.

Output, sorted by pattern: `shapes.csv` (points with cumulative metres), `offsets.csv` (match
point → point index and metres), `pattern_status.csv` (routed, partially beelined or failed, with
routed and beelined length), `diagnostics.json` and `manifest.json`. JrUtil writes every shape
the companion produced: `generation_method = motis`, IDs
`<feed>:shape:motis:<hash of class and geometry>`, and per-call offsets in
`trip_call.shape_distance_traveled`. Since serving 5.2 every shape distance in a package is metres
from the shape's first point. A source's own distance is kept apart, as
`trip_call.source_kilometre`: the JDF kilometre of the call (tariff distance); CZPTT has none.
A companion that fails or is missing leaves every trip unshaped; the package's diagnostics carry a
`route_shapes` section either way.
`shape-patterns <package>` writes a finished package's patterns without routing them, for pattern
counts and companion benchmarks.

**Shapes with stop offsets are also the preferred path for the realtime progress engine
(section 21).** Until they exist, the realtime core uses stop-to-stop polylines.

## 17.2 Quality

Shapes are best effort: osr's output is taken as it is, partly beelined or not, because the stop
data is not perfect and any distance gate would reject good shapes with it. Beelined length is
reported per pattern (`pattern_status.csv`) for review, not used to reject. The companion's
fixtures cover bus, rail with a branch, ferry, a loop, a beeline and an unsupported class; an osr
upgrade gets a fixture and output review.

---

# 18. Realtime core: layers, connectors and execution

The realtime core is the heart of Oběhy. It must cope with sources ranging from exact trip IDs
with per-stop predictions down to "line, trip, delay, untimed GPS".

## 18.1 Layers

```text
connector.fetch ─► raw archive ─► decode ─► Observation (source-shaped, unresolved)
   ─► Trip inference (trip/run instance + vehicle binding; method, confidence, explanation)
   ─► Evidence extraction (declared source semantics → interval constraints / events / predictions)
   ─► Timeline engine (per instance: actuals, progress, predictions, conflicts)
   ─► Arbitration (per call field and capability, by policy)
   ─► Projection: GTFS-RT per feed, rt.trip_state_current, rt.stop_event, debug output
```

Every layer after the connector is a pure function of its inputs, the active release and an
injected clock. Connectors are the only part that performs I/O. That is what makes deterministic
replay possible.

The core is one function, `step(state, observation, ctx) → (state, effects)`, where `ctx` is the
release index, the policy and the clock. `obehy-rt worker` and `obehy-rt replay` both drive it,
through the same runner.

**SQL versus the Rust core.** Work over many rows at once is SQL in PostgreSQL: building the
release index, departures and the API, history aggregation, punctuality, circulation learning
and `rt evaluate`. The Rust core holds only the per-vehicle hot path (binding, consistency
checks, progress and interval updates). A database round trip per observation at 1–2k
observations per second would be slower and much harder to test and replay.

## 18.2 Connectors

**One connector per upstream system.** The boundary is a shared base URL, authentication, rate
limits, payload family and ID semantics. Inside it, **channels** are individual endpoints or
polls with their own intervals (for example SŽ train positions versus SŽ station departure
boards). Capabilities are a declared feature set of the connector, not separate connectors.

Each connector is a TOML manifest (`src/obehy/data/realtime/sources/<source>.toml`). Its
payloads are decoded declaratively (`[channel.decode]`: a reader, the mapping of fields to
facts, and named normalizers for the quirks that need logic, each carrying its quirk ID;
`rust/docs/DECODE_SPEC.md`), or, for what is not one entity per vehicle (station boards,
compositions, alerts), by a code decoder in `obehy-sources` that the manifest names. A source
with a GTFS-RT or plain JSON feed needs a manifest and no code. **The connector declares how it
fetches; the generic connector runtime of `obehy-rt` (scheduler, fetch, egress, demand polling,
lookup broker) executes it.** No connector implements scheduling, rate limits, budgets or
caching. Two kinds of operation exist:

- **channels** are polled: endpoint, poll strategy (interval, service hours, adaptive), backoff,
  timeout, payload type and the feed each observation is routed to. A channel is
  `fetch() → bytes → decode(bytes) → Observations`. Slow channels are ordinary channels: a
  55p.cz-style vehicle-assignment batch every 30–60 minutes is one.
- **lookups** are lazy details for APIs that must not be polled (compositions, vehicle or trip
  detail). Each declares its kind, TTL, token-bucket rate, daily budget, prefetch rule and which
  trips it answers for (`applies`: key patterns and days around today, so the broker and the API
  agree without asking upstream), and is three steps:

  ```text
  plan(subject, view) → UpstreamRequest | not_available     pure
  fetch(request) → bytes                                     I/O, run by the broker under budget
  decode(bytes, request) → the detail                        pure; holds from the request's call
  ```

  The subject is what the caller asks about (a journey, optionally from a call onward, or a
  vehicle). The view is read-only context the worker holds: the journey's schedule snapshot,
  live state (progress, next call, bound vehicle) and identifier crosswalks (`source_key`/
  `call_key` namespaces such as SR70, `ref` mappings to the upstream's own IDs). That is how a
  lookup asks for "the composition from the SR70 of the next passenger call". The cache key is
  the connector's `request.cache_key`, so different questions that need the same upstream call
  share one fetch.

The **lookup broker** (`obehy-rt` `lookups.rs`, in the worker on its own connection and
task) owns `rt.detail_cache` and answers `rt.lookup_request`: it reads the view in SQL
(`data/realtime/sql/lookup_view.sql`), reuses a cached answer by cache key, enforces the token
bucket (a request without a token waits) and the daily budget (spent: failed), and will run
prefetch rules through the same `plan` (none yet). **The API never calls upstream**: on a
missing or older answer it upserts a lookup request (the only row it writes, on a small pool of
its own), NOTIFYs `obehy_lookup` and answers `pending` with `retry_after`, or `stale` with the
older answer. Every lookup response is archived like a poll and logged in `rt.lookup_fetch`. A
detail is not core state: nothing replays it through the core.

The manifest also declares:

- **capabilities per channel or lookup:** `vehicle_position`, `trip_progress`
  (last/current/next stop), `stop_event` (actual arrival/departure/passage), `delay`,
  `prediction` (per-call ETA/ETD), `platform`, `vehicle_assignment`, `vehicle_attributes`,
  `vehicle_media`, `occupancy`, `trip_status` (cancelled/skipped/added/detour), `alert`,
  `composition`. Each fact goes to the component that consumes it (`ARCHITECTURE.md`,
  capability table); a missing capability means that component never hears from the source. A
  source giving only line, trip and delay minutes is `TripKey` plus a `Delay` of unknown
  reference: one wide constraint and a TripUpdate only, with no special case;
- **fact semantics:** which facts it supplies (section 19) and in which namespaces, whether it
  supplies an operating date, timezone;
- **time and delay semantics** (section 20.2): granularity, rounding, signedness, reference
  event, whether there is a source clock, typical latency, maximum staleness;
- **coverage:** modes and region.

Deployment configuration enables or disables channels and capabilities; a disabled capability's
channels are not polled. Policy (section 23) is a separate versioned file. Provenance records
`source_id` plus `channel`, and a policy may target either.

Connectors parse and normalize only. They never resolve trips, rank sources or know output IDs.
**Trivial source quirks are normalized in the connector**: line-number prefixes, plate
formatting, "Jede včas" and similar texts. There is no alias machinery in the core.

```text
Observation
    source_id, channel
    received_at
    observed_at          interval: source clock at its precision,
                         or [received_at − max_staleness, received_at] without a source clock
    vehicle_key          stable source vehicle identifier if any (RZ plate, vhc_id, fleet number)
    facts                open typed bag (section 19.1)
    payload              position, delay, events, predictions, platform, status, alerts
    raw_ref              pointer into the raw archive
```

`rt.observation` stores `raw_ref`, `decoder_version`, `fact_schema_version` and the decoded facts
as JSONB, so any observation inside the raw window can be decoded again.

Every source gets a dossier in `docs/sources/<source>.md` before its connector is written:
endpoints, terms and licence, identifier namespaces, delay rounding, sign and reference event,
timestamp semantics, update rates and captured edge cases (midnight, regressions, platform
changes). Its manifest semantics must be backed by captured examples.

## 18.3 Execution

- One process, `obehy-rt worker`: a tokio shell around a synchronous core. Pollers (tokio
  tasks, one per channel), the tick timer, publications, the lookup broker and the summaries
  are async; payloads are archived and decoded on a blocking pool. One core thread owns the
  runner, the writer, the vehicle book and the GTFS-RT emitters. Every poll takes a ticket as
  it leaves the fetch, and a reorder buffer before the core releases polls strictly in ticket
  (reception) order, each tick before the first poll at or after it, exactly as replay runs
  them, so state changes are deterministic. Within a tick the due journeys' estimates run in
  parallel and go back to their own slots, so the result does not depend on the thread count;
  each feed's state is independent.
- **Core state is partitioned by feed.** No in-memory state crosses `jdf` and `czptt`; each
  observation is routed to exactly one feed by its channel (DÚK buses go to `jdf`, DÚK trains
  to `czptt`). Vehicle state is per feed as well; a vehicle seen in both feeds is joined only in
  SQL. Sharding the core by feed later needs no redesign.
- An emit tick (default 10 s) writes GTFS-RT `.pb` files per feed by atomic rename, upserts
  changed rows of the UNLOGGED `rt.trip_state_current` and `rt.trip_part_current` (joined by the
  API with static departures by feed trip ID).
- The inference index is built in memory (IDs interned, times as integer seconds, calls in
  flat slices) from SQL queries over the active publication's loads, so the realtime core and
  the API see exactly the same static data and the same derived helpers (`service_date`). When
  `NOTIFY` announces a new publication, the core switches between polls: live journeys are
  rebased onto the new release under a new writer. Instances are re-keyed through their
  timetable-stable key and service date (section 9.3), never through `trip_id`. A file cache of
  the built index keyed by `release_id` may be added if restarts are slow; it is a cache, never
  a source of truth. In the worker the index is loaded lazily, per key as observations name
  it, and so only grows. Every hour the data of keys no observation named in the last hours
  (policy, 4 h) that no live journey needs is swept out in place, and once a day at a quiet hour
  the index is rebuilt from the live journeys alone; anything dropped reloads when named again.
  Memory follows the working set of the last hours, not the day.
- An observation that repeats a vehicle's last one (the same fix time and the same facts: an
  unchanged payload, a vehicle listed by two portals) is no news: it is neither stepped nor
  stored. Each emit tick does work in proportion to what changed: estimates of journeys with new
  fixes, GTFS-RT entities re-serialized only for changed journeys, state rows upserted.
- **Every realtime row and output carries `release_id`.** The API joins only realtime state
  whose `release_id` matches the active publication, so a release swap never mixes releases.
- Releases normally activate at night. A mid-day activation (a hotfix rerun) is allowed: every
  journey is re-snapshotted against the new release (section 29).
- **Restart is a warm replay; there is no checkpoint format.** The worker loads the index and
  re-runs the same runner with the replay clock, and no writer, over the stored observations
  (`rt.observation`, read with binary COPY and decoded beside the core) the live state depends
  on: those of the vehicles still live from where their state begins (their binding or keyless
  episode), and all of the journeys they are on, within the last few hours (policy). Live
  vehicles and their journeys continue as in an uninterrupted run; a journey already finished
  is not restored. Channels are polled and archived meanwhile, so a restart leaves no gap.
  Bindings are re-made from their keys, and the date rule (section 19.3) gives the same service
  date because it depends only on schedule and observation time.
- Scale target: about 20k vehicles updating every 10–30 s, roughly 1–2k observations per second,
  handled by one worker process with in-memory indexes. Shard per feed only if measurements
  require it.

## 18.4 Persistence, archive and replay

- `rt.observation`: normalized observations with their inference result. Daily partitions,
  batched COPY, retention by dropping partitions.
- `rt.vehicle_assignment`: vehicle → instance bindings with method, confidence and validity.
- `rt.stop_event`: accepted actual events (kept long term).
- `rt.conflict`, `rt.alert`, `rt.source_health`.
- Raw archive: `data/rt-raw/<source>/<channel>/<date>/…`, zstd-compressed and content-addressed,
  retained per source licence.
- `obehy-rt record` archives sources without processing them, so replay corpora can be collected
  before a connector exists.
- `obehy-rt replay --from-files R --from --to [--sources]` runs archived payloads through the
  same runner with a simulated clock, decoding on a pool ahead of the core with polls kept in
  archive order. Outputs are deterministic and golden-testable. The index is read from the
  release's serving Parquet, so any fetched release can be replayed without a database.
  `obehy-rt warm` times a warm start, `obehy-rt bench` the phases over a window, and
  `obehy-rt compare` writes a window's exact output stream (`--diagnostics`, `--quality` add the
  records the diagnostics read; `--check` tells where it parts from a reference); Python reads
  that stream (`obehy rt report --from-stream`) and never re-runs the core. `obehy rt corpus pin` copies archive
  days into a pinned corpus, and `obehy rt check-gtfs-rt` checks the files the worker writes.
  Lookups never pass through the core, so replay does not need them; their answers are archived
  with the request (`rt.lookup_fetch` holds the recorded pairs) and can be decoded again. A
  lookup that one day yields core facts is replayed from those recorded pairs at their received
  time, never by re-running `plan`.
- Raw retention is a rolling window (default 3 months, per-source where a licence requires
  less; the single server keeps yesterday and today, SŽ station boards 14 days, `[retention]
  raw_days`, since all sources with PID are about 1 GB a day). **Pinned corpora** — the dossier captures, regression days, DST and holiday days — are
  copied to a pinned archive kept indefinitely; they are the replay and golden test set. The
  first one to pin is 2026-10-25 (DST fall-back).
- `obehy rt evaluate` compares predictions against later actual events: MAE and p90 by lead time,
  source, method and mode. **Source priorities, inference thresholds and the choice between
  source delay and own GPS delay are set from these numbers.**

---

# 19. Trip inference

## 19.1 One extensible, fact-based engine

**The common case is easy.** Almost every source supplies one of:

- a train number;
- CIS line + CIS trip;
- PID/IDS GTFS route and trip IDs (on the overlaid parts).

These resolve through the `TripKey` index built from `source_key`. Only the operating date
still has to be inferred (section 19.3).

**A keyed source is taken literally.** If the reported key's trip does not run in an admissible
window that day, the observation is `unmatched` (`not_active` or `wrong_time`) and the vehicle is
shown as unmatched. The core never reinterprets a key ("it probably meant trip 18"): DPmÚL's
weekend trip numbers reported on a weekday are different trips, and a stale key from yesterday
does not extend yesterday's trip. Source-declared semantics are not reinterpretation and do
apply: DÚK State 2/3 means the trip has not started, State 255 means off.

**The long tail is handled, not special-cased.** Some sources are much poorer:

- Arriva Express exposes line, destination, licence plate, last-position time, at-stop flag,
  "on time" text, next stop, product type and GPS — but no trip;
- DPKV exposes line, trip, delay and untimed GPS, and nothing else.

All of them go through one engine that takes whatever facts an observation carries and infers
the trip instance. A `TripKey` is just a very strong fact, so sane sources pay almost nothing for
the generality. Adding a source means emitting facts, not writing a matcher.

Keyless inference is new territory and is kept apart: its scorers live in `obehy-core`
`infer/keyless/` with their own policy, accept only hard-filtered candidates with a unique time
fit, and otherwise quarantine as `ambiguous`. It ships last (milestone R4) and emits nothing
public until `rt evaluate` has measured it on replay. The keyed path is built and proven end to
end first, with only the `TripKey`, operating-date and time-window scorers.

Facts are typed and versioned. A new kind is added by registering a fact type and its scorer.

| Fact | Example | Evaluated as |
|---|---|---|
| `TripKey(namespace, key)` | `gtfs_trip_id` (PID), `cis_line_id`+`cis_trip_id`, `train_number` | index lookup → candidates |
| `LineRef(namespace, value)` | CIS line `580916`; public line + operator | candidate generator |
| `OperatingDate`, `ScheduledStart` | explicit date, first departure | hard filter |
| `Destination(name or ref)` | "Teplice,Celní" | hard filter: last passenger call or headsign |
| `Origin(name or ref)` | — | hard filter |
| `NextStop(name or ref)` | "Teplice,Pražská" | call exists at or after current progress |
| `LastStop`, `CurrentStop(at_stop)` | "v zastávce" | ordering constraint (section 20) |
| `Position(lon, lat, accuracy, bearing)` | GPS | distance to the candidate's path at the implied progress |
| `EventTime(interval)` | "19:30" → [19:30:00, 19:30:59] | anchors time-based scorers |
| `Delay(value, semantics)` | "Jede včas" → `coarse_on_time` | residual of the implied scheduled time |
| `Mode`, `Product`, `Operator` | "Express", Arriva | hard filter where mapped |
| `VehicleKey` | RZ `6SA3700`, DÚK `vhc_id` | binding continuity; circulation prior |
| `CirculationPrior` | learned successor of the vehicle's previous trip | soft prior (section 22) |

**Names are matched only against a candidate's own calls, never globally.** "Teplice,Pražská"
only needs to match a call name on the candidate trip (normalized JDF `Obec,Část,Místo` form),
with GPS proximity as tie-breaker. Ambiguous stop names across the country therefore do not
matter. Stop references in a known namespace are matched through `source_key`.

## 19.2 Procedure

1. **Candidate generation** from the strongest generator available: `TripKey` lookup; else
   `LineRef` → routes → trips; else, as a bounded last resort, `Operator + Mode` within a radius
   of `Position`. Candidates are expanded to instances by operating-date inference.
2. **Hard filters**: each fact may eliminate a candidate by contradiction. Missing facts are
   unknown, never evidence.
3. **Soft scoring**: each scorer adds a log-likelihood contribution (time residual under the
   declared delay semantics, GPS distance to the implied position between `LastStop` and
   `NextStop`, circulation prior).
4. **Decision**: accept the best candidate only if its score reaches the floor **and** beats the
   runner-up by the margin. Otherwise `ambiguous` (quarantined with all candidates) or
   `unmatched`.
5. **Explanation**: every decision stores each fact's contribution for the debug API.

Floors and margins are versioned policy tuned on replay. An inferred match may by default emit
positions and predictions, but its actual stop events become history-grade only once continuity
confirms the binding.

Worked example (Arriva Express): line `580916`, destination "Teplice,Celní", RZ `6SA3700`, last
position 19:30, "v zastávce", "Jede včas", next stop "Teplice,Pražská", product Express, GPS at
Praha, Holešovice.

- Candidates: trips of line 580916 active around 19:30.
- Destination removes the opposite direction; "Teplice,Pražská" must be a later call; at a stop
  with that next stop means the current call is the one before it; GPS inside that call's stop
  area confirms Praha, Holešovice.
- "On time" at 19:30 under the declared semantics puts `S_dep(Holešovice)` in about
  [19:28, 19:31]. One departure fits: accept. Two would be ambiguous.
- From then on the source's coarse "on time" is weak evidence; delay comes from GPS progress
  (section 21).

## 19.3 Operating date and time

Midnight, `24:xx+` times and DST are where Czech realtime projects break, so time handling is a
set of fixed rules with one implementation.

**One time module.** `obehy-core`'s `time` is the only code in the worker that converts times
(`realtime_config.py` at the Python edge, for the API). It has two types:

```text
Instant       timezone-aware UTC instant
ServiceTime   (service_date, wall-clock seconds from local midnight of that date; ≥ 86400
              continues into the next day)
```

**Schedule times are wall-clock.** JrUtil writes what the timetable says: `05:00` means 05:00
on the clock of that day, also on DST days. `time` converts a `ServiceTime` to an `Instant`
by reading it as local wall time; a time in the repeated autumn hour takes the first
occurrence, and a time in the skipped spring hour is read with the pre-change offset (one hour
later on the clock). Trips in those hours rarely run as printed and operational changes on DST
nights mostly never reach CIS, so being occasionally wrong there is accepted; there is no
further special-casing. Durations always come from the converted instants, so a trip across the
change gets its real length. Naive datetimes are banned (ruff `DTZ`), and arithmetic is done on
UTC instants only.

**Operating date.** Practically no provider sends the operating date, so date inference is core:

1. Candidate service dates are local today − 1, today and today + 1. Yesterday covers trips past
   midnight and `24:xx+` schedule times; tomorrow covers a vehicle already standing at the origin
   at 23:55 for a 00:05 trip.
2. Keep dates where the service is active (`service_date`) and the observation time falls in
   `[S_start(d) − pre(mode), S_end(d) + max_delay(mode)]`.
3. If several dates survive, the time scorers decide; otherwise `ambiguous`.
4. **The date is chosen once per binding and never re-derived from the wall clock.** Continuity
   checks never re-guess it, and the midnight rollover never moves a running trip to the next
   day's service. A key still reported from yesterday's trip fails rule 2 for yesterday and is
   `not_in_service`; it is today's trip only if that trip runs in an admissible window today.

**Source local times.** A source time without an offset is resolved against `received_at`: the
unique instant within ±12 h of reception that reads as that local time and is closest to
`received_at`. This handles the repeated hour at the autumn change; a local time that does not exist (the
skipped spring hour) is rejected and the observation is treated as untimed. Mislabelled source timezones (Teplice `GPSPositionDT` is UTC labelled `+02:00`; Arriva
`updated` is local time labelled UTC) are corrected in the connector and recorded in the
dossier's quirk ledger.

**Clock sanity, not clock cleverness.** Around DST changes source clocks switch late or
inconsistently (a corrected `+02:00` label turns into `+01:00`; correctly labelled vehicles lag
behind). The connector does not try to guess offsets: a source time further from `received_at`
than the policy skew limit (`time.max_clock_skew`) is dropped and the observation is treated as
untimed for that poll (section 19.6).

**Service date everywhere.** Instances, history partitions, vehicle days and departure queries
are keyed by service date, never by the UTC or local calendar date: a 00:30 night trip belongs to
yesterday's service date. A vehicle's working day can cross midnight; a vehicle day is a chain of
consecutive journeys split at gaps longer than a policy limit (default 3 h), dated by its first
journey's service date.

**Mandatory scenario table:** midnight crossings, `24:xx+` times, both DST changes, waiting at
23:55 for a 00:05 trip, rollover of a running trip, yesterday's key reported in the morning, and
each mislabelled source timezone.

## 19.4 Rail runs

`RunInstance = (train_number, operating_date)` is the ordered concatenation of the train's CZPTT
trip parts plus its operational points with passage times. All rail evidence — SŽ events at
operational points, DÚK and PID positions and delays — feeds one timeline per run. Output is
projected back onto each passenger trip part; operational-only points are never exported.

Sources cover runs partially and change en route (section 13). Each run tracks per source the
call range that source has described so far and its last observation. A source entering
mid-run is accepted once its evidence agrees with current progress. A source falling silent at
the edge of its declared coverage ends that source's coverage without marking the run stale.
Staleness is judged across all sources of the run. Selected values switch between sources only
through the continuity and plausibility rules of section 20.4, so a handover never makes progress
or delay jump. Policy coverage scopes (section 23) say where each source is expected, so silence
inside a source's area is distinguishable from leaving it.

## 19.5 Vehicle binding and continuity

- A `Vehicle` is `(source_id, source_vehicle_id)`. A `VehicleAssignment` binds it to an instance
  with method, confidence and validity. One run may have several vehicles (an SŽ train-number
  position and a DÚK `vhc_id`).
- Once bound, further observations of the vehicle get a **cheap consistency check** (position
  near the path at plausible progress, consistent next stop, not past the trip end plus grace)
  instead of full inference.
- For a keyed source the binding is the key plus its service date: a new key is a new binding
  (or an unmatched observation), never a heuristic rebind. Keyless bindings are re-inferred on
  contradiction (section 20.4), at trip end, or when line or destination changes.
- At trip end the circulation model or `block_key` proposes the next trip as a forecast only
  (section 22); the next trip binds through its own key.

## 19.6 Untimed and stale data

- A connector without a source clock declares it; `observed_at` becomes a wide interval and every
  time-based scorer and constraint uses that width.
- The core detects frozen positions: identical coordinates across polls while the schedule or
  delay says the vehicle should move. Such fixes are downgraded and not used for progress.
- With a `TripKey` the match stays exact; only the GPS evidence gets weaker.

Unmatched observations stay in the log. The vehicle may appear in the API flagged as unmatched;
it never appears in a TripUpdate.

---

# 20. Evidence and the timeline engine

## 20.1 Event times as intervals

For each call `i` of an instance (passenger calls, and for rail also operational points) the core
knows scheduled instants `S_arr(i)` and `S_dep(i)` (a passage has arr = dep). The unknowns are
the actual instants `A_arr(i)` and `A_dep(i)`.

**Every piece of evidence becomes a constraint `A_x(i) ∈ [lo, hi]` or an ordering relation.**
That one mechanism serves sources reporting very different amounts of information:

| Source says (observed at t) | Constraint |
|---|---|
| actual departure from i at minute precision T | `A_dep(i) ∈ [T, T+59]` (per declared truncation) |
| passage of operational point i at T | `A_arr(i) = A_dep(i) ∈ [T, T+59]` |
| last stop k, not at a stop | `A_dep(k) ≤ t` and `A_arr(k+1) > t` |
| at stop k | `A_arr(k) ≤ t < A_dep(k)` |
| next stop k | `A_dep(k−1) ≤ t < A_arr(k)` |
| delay d, floor, non-negative, reference = last departure k | `A_dep(k) − S_dep(k) ∈ [60d, 60d+59]`; **d = 0 → (−∞, 59]** |
| delay d, rounded, signed | `∈ [60d−30, 60d+29]` |
| delay d, unknown rounding | `∈ [60d−59, 60d+59]` |
| delay d, reference = current position | anchored at the current progress gap |
| source prediction for call j | not a constraint: a prediction candidate (section 20.5) |
| GPS position | progress along the path (section 21) → `gps_derived` constraint |

Structural constraints always hold: `A_arr(i) ≤ A_dep(i) ≤ A_arr(i+1)`, optional minimum run and
dwell times per mode, and the no-early-departure rule where policy requires it (timepoints and
rail passenger stops: `A_dep(i) ≥ S_dep(i)`, unless precise signed evidence shows otherwise).

This is how **arrival versus departure** is handled: sources that know only departures (most
CIS-style delays), only passages (SŽ points) or only "between stops" each narrow the right event.
First and last calls with one scheduled time are handled naturally.

## 20.2 Delay semantics

Delay is never one integer internally. A coarse non-negative whole-minute delay is coarse
evidence: "3 minutes" is roughly 180–239 s depending on rounding; "0" is not proof of exact
on-time running and says nothing about early running. Each connector declares:

```text
granularity_seconds     e.g. 60
rounding                floor | round | ceil | unknown
signed                  whether early running can be reported
reference               last_departure | last_arrival | last_event | current_position | next_arrival
source_clock            whether the payload carries an event time; its precision
latency_seconds         typical lag between event and publication
text_values             e.g. "Jede včas" → coarse_on_time window
```

## 20.3 Propagation and point estimates

Lower bounds are pushed forward and upper bounds backward along the call chain, in O(n) per
update. Each event gets a feasible interval, a point estimate and a status:

```text
unknown      no evidence
bounded      interval narrowed, event not observed
tentative    derived and not yet confirmed (e.g. arrival without departure)
confirmed    source actual, or a derived event confirmed by later progress
```

The point estimate is the value preferred by the highest-ranked evidence, otherwise the interval
clipped toward schedule plus the last anchored delay.

## 20.4 Progress along the path: a tracked hypothesis

**Where a vehicle is along its trip is decided by a sequence of fixes, never by one fix.** A
single fix often cannot say which visit it belongs to. The trip's path can overlap itself: a
*závlek* (a side branch driven out and back), a loop, or a stop passed on the way out and served
on the way back. Geometry may be poor: straight stop-to-stop chords cut corners until real shapes
exist. Reception may drop for minutes. Only the following fixes resolve these cases, so progress
is estimated as map matching over the trip's own path: a hidden Markov model decoded online
(Newson & Krumm style), specialised to one trip whose position only moves forward.

**Candidates.** For each fix, every segment of the path within reach of the fix gives one
candidate position (its projection). On a *závlek* the way in and the way out each give one; on
a loop every pass does. Nothing is chosen at this step.

**Fit of a fix to a candidate** (emission), as log-likelihoods:

- *Lateral distance* against the combined uncertainty of the fix and of the geometry there:
  `σ = √(σ_gps² + σ_geom²)`. A real shape is trusted to tens of metres; a chord between stops
  much less, growing with its length up to a cap
  (`σ_geom = min(chord_max, max(chord_min, chord_k × length))`). Better geometry from the static
  build raises the trust with no code change. Candidates beyond a few σ are not considered.
- *Off the path.* A fix the geometry does not explain (a detour, a road winding far from a long
  chord) says nothing about where along the trip the vehicle is. Every hypothesis may also hold
  as if that fix were missing, at a fixed cost about that of a fit at the edge of reach. A
  reading is never killed by one fix the path cannot explain; it loses to a reading that
  explains the fixes. Holding longer than `T` is off-route (section 20.7). Shapes are never
  perfect (OSM roads, router choices; a bus takes the other of two roads of about the same
  length), and two such roads differ in where they go, not how far. So on a real shape a held
  reading advances by the distance the fixes moved apart: never into the next call's arrival
  trigger and never closer to the next call than the straight line from the fix to it (a fix
  off to the side or behind adds nothing). On another road of the same length the lateness
  stays what it was; on a longer detour the reading reaches that limit and the lateness grows
  while the vehicle really is late. On a stop-to-stop chord, which no road follows, the held
  reading stays and the fix is placed on the current leg by its share of distance to the last
  stop left and the next one, for the lateness only. Either way the held reading never gains
  time: the distance driven bounds progress only from above (a detour is longer than the road
  it leaves). Events come only from fixes on the path.
- *Heading*, when the source sends a bearing: the angle to the segment's direction. Opposite
  legs of a *závlek* or an out-and-back road are told apart by this alone.

**Plausibility of a move** (transition) from a hypothesis at path distance `a` (time `t₀`) to a
candidate at `b` (time `t₁`):

- *Forward only.* `b < a` beyond a small jitter allowance is impossible; jitter counts as no
  movement.
- *Keeping up with the fixes.* On a real shape a reading may not advance much less than the
  fixes moved apart, the shortest road between them. Without this a fix on a parallel road
  projects onto the shape where the roads split and stays there while time passes, read as
  lateness that is dropped again where the roads meet.
- *Speed.* `(b − a) / (t₁ − t₀)` above the mode's maximum is impossible. Only GPS jitter is
  slack here: a loose chord widens where a fix may lie, not how far a vehicle may travel.
- *Change of lateness, never lateness itself.* The timetable gives each place a window
  `S(x) = [earliest, latest]`: at a call (between its arrival and departure triggers) the dwell
  `[arrival, departure]`, with no earliest time at the origin; between calls one instant,
  interpolated by distance. Lateness at a fix is how far `t` lies outside `S(x)`, 0 inside it: a
  bus waiting at a stop before its departure is not early, one still there after it is late.
  The move changes lateness by `ΔL`. Losing time (traffic, dwell) is common and gaining time is
  limited, so the penalty is asymmetric and its spread grows with the time between fixes. A bus
  running far early or late is never penalised for being so, only for implausibly sudden
  changes. Long gaps need no special case: the longer the gap, the larger the plausible change.

**Decoding.** Each journey keeps a small beam of the most likely histories (hypotheses), each
extended by every fix with the best plausible candidate; unlikely ones are pruned. A first fix,
including one in the middle of a trip after a restart, starts one hypothesis per candidate with a
broad, non-binding prior on absolute lateness; the next fixes decide.

**Commit when all agree.** Events come from the trigger points of section 20.7 (arrival before a
call, departure after it, never past the midpoint to the neighbouring call).

- An event is committed — written to history, `actual` in the public model — only when every
  hypothesis that is not negligible (within `agree_within` of the most likely) has passed its
  trigger between the same two fixes; negligible ones that disagree are dropped. Its interval
  is bounded by those fixes. Its time inside them follows the timetable's pace, not distance:
  lateness drifts between fixes, so the crossing is placed in proportion to timetable time
  between them (a vehicle that waited at a stop and drove on is placed by the dwell).
- At a *závlek* junction both readings live on until the bus drives into or past the branch;
  then one needs a backward move and dies, and the branch's events resolve correctly. Inside a
  reception gap the decision waits for the fixes after it instead of guessing.
- Live output (current position, GTFS-RT estimates) uses the most likely hypothesis and never
  waits. If a decision stays open longer than `max_commit_lag`, the most likely hypothesis is
  committed and the others are dropped, so history never lags without bound.
- The committed frontier only moves forward (an invariant checked in replay); the live position
  may be revised while hypotheses compete.
- **Stop presence (road vehicles).** Fixes within the departure margin of a stop's point bound
  its events whatever the reading makes of them: the arrival is no later than the first fix
  there; the departure is not committed while the newest fix is still there, lies between the
  last fix there and the first fix away (a typical dwell after the last at most, early enough
  to have driven to the fix away at the timetable's pace), and is the time shown as soon as the
  vehicle is seen away. A departure crossed on the first fix back on the path after a stretch
  off it waits for the next fix (a detour may join the road past the stop and pull back to it).
  The reading alone misses these: it cannot step back to a stop reached from the far side, holds
  a bay off the shape off the path, and creeps forward over the trigger on a standing vehicle's
  GPS noise.
- **Terminals.** Bus stations and stands lie up to a few hundred metres from the coordinates
  the timetable gives a first or last stop, often off the path. At those two calls a fix within
  `terminal_radius_m` counts while the vehicle stands (consecutive fixes under `standing_m`
  apart), before any reading exists too: standing there starts the trip (the start rule), the
  first stop's departure is timed by the last standing fix and the first away, and when a
  journey ends without its terminus arrival, the start of its final standstill there is that
  arrival. A stand on the path past the first stop stays DUK-Q19's layover, not a start. A
  vehicle lost just short of the terminus is inferred from its lateness on the final leg only:
  a long dwell at the stop before is not a change of pace.

**Unmatched fixes and off-route.** A fix with no candidate within reach of any segment matches
nothing: hypotheses keep their state and age. Unmatched fixes for longer than `T` set `off_route`
(section 20.7). The keyed binding is kept and the next matching fix resumes decoding; the larger
time step simply widens what is plausible.

**One model, no special cases.** Out-and-back branches, loops, stops passed before being served,
corner-cutting chords, reception gaps, mid-trip starts, early and late running, jitter and
detours are all handled by the same three terms (geometry fit, forward speed, change of lateness)
and the one commit rule; each has a scenario test (`docs/R1_SLICE.md`). Source-reported progress
(SŽ events, Arriva next stop) enters later as further evidence on the same hypotheses.

**Contradictions between sources** that survive this model show up as an **empty interval**, for
example a high-ranked "last stop k−2" after an accepted "last stop k":

1. Rank the conflicting evidence by policy priority for the capability, method (source actual >
   confirmed derived > progress > coarse delay > tentative), precision and recency. The weaker
   side is rejected for this state, kept in the log and flagged `regressive` or `conflict`.
2. A confirmed event is never revoked by lower-ranked evidence; one regressive report never moves
   the vehicle backwards.
3. If the same or an equal-ranked source repeats the regression N times or for longer than Δt,
   first revoke tentative and derived events beyond the regression point; if the contradiction
   remains, mark the binding `suspect` and re-run inference (next trip in the block, opposite
   direction, different date).
4. Every conflict lands in `rt.conflict` and the debug output.

## 20.5 Predictions

Project propagation runs call by call from the current lateness (own GPS where tracked, else
the source's delay):

```text
L          ← L + X(j)                                   X: the hop into j, now, beyond the timetable
pred_arr(j) = max(S_arr(j) + L, now)
pred_dep(j) = max(S_dep(j), pred_arr(j) + min_dwell)   when L > 0 and S_dep(j) > S_arr(j)
            = S_dep(j) + L                               otherwise
L          ← pred_dep(j) − S_dep(j)
```

- A constant lateness carried forward is wrong wherever the road runs slower (or faster) than
  its timetable: in the Prague morning peak buses lose about 10 s per stop, so carried
  lateness predicted them half a minute early at the next stop and over a minute early five
  stops on. The time a hop (two consecutive passenger calls) takes now is learned live from
  every journey over the same two stops: arrival to arrival, as a ratio to the timetable,
  weighted by recency and shrunk toward the timetable's own. `X(j)` is the timetable's running
  time into `j` times (ratio − 1); on the hop being driven, for the share of it left. A hop no
  one has driven lately keeps the timetable's. Ratios by weekday and time of day from history
  are the next fallback, before the timetable.
- A call not yet reached is never predicted before now while the last fix is fresh: a source's
  fixes can be half a minute old when published, and a time already past would show the
  vehicle there. In a reception gap the vehicle may have passed calls unseen, and the last
  fix's time holds.
- A trip not yet departed is never shown early: an early departure is observed, never
  assumed (a source's delay that says otherwise is ignored).
- A published prediction stays until a new estimate differs from it by a policy deadband: most
  moves of the measured lateness come from stop-and-go traffic, and every smoothing of the
  lateness itself cost accuracy.
- **One estimate for every mode.** Buses, trams and trains take the same propagation, chain and
  stop rules; what differs is policy by mode or source (the floor at now is off for rail: SŽ
  positions are minutes apart, a train not yet seen at a station may well be there; a source's
  position error decides whether its fixes can place a vehicle at a stop) and what a source
  gives (a point delay, a predicted next stop). A hop few trains share keeps close to the
  timetable's running time through the prior, not by a rail exception.

- A late vehicle recovers time only in a real timetabled dwell, down to the minimum dwell
  (policy: about a minute, two in long dwells). Buses mostly have none (arrival = departure);
  trains often do.
- A call without a timetabled dwell still has one inside its minute. Time the vehicle is seen
  standing there, up to a per-mode credit, is not lateness: while it stands, and on the next
  leg, fading out by the next call (the leg's running time absorbs it). Most road stops are
  request stops, so only a stop seen happening is credited; a train certainly stops at a call
  not on request. Per-stop dwell is learned from history later.
- Early running holds to the next call and fades beyond it: at each further call a per-mode
  share of the lead is kept. Officially a bus may leave at most 59 s early and should wait, but
  in practice it waits only at some stops (a busy stop where it is usually early) and not at
  others; that is a habit, not a rule, so there is no blanket no-early-departure clamp. Early
  vehicles do mostly lose their lead within a call or two, which the fade follows until
  per-stop holding is learned from history. Showing a vehicle that is early as on time would be
  wrong.
- Each estimate is the single best prediction; no uncertainty is published.
- A vehicle standing at a call gets a predicted departure; monotone repair keeps every estimate
  at or after the last fix and the previous call.
- **The calls ahead of a road vehicle are one feasible chain.** A predicted departure from a
  passenger stop without a timetabled dwell is the typical dwell (the credit above) after its
  arrival, and an arrival is never sooner than the previous departure plus the hop's least
  drive: its running time now less that dwell, and never less than its length at the mode's
  top speed (calls in one timetable minute are still a drive apart). Where the drive holds an
  arrival back, the lateness carried on grows with it. The chain starts from times anchored to
  the fixes (the departure the last fix at a stop allows, the measured lateness), never from
  the floor at now: a floor that moves every tick, carried forward, moves every call ahead
  with it and back once the next fix arrives (half a minute old), which doubled flicker.
- Across trips of one vehicle, the circulation anchor (section 22) gives the knock-on start of
  the next trip.

## 20.6 Per-field arbitration

Arbitration happens per call and field (arrival, departure), not per trip. Default order, which
policy may override per source and mode:

1. actual (source event, or confirmed progress event);
2. an external travel-time ETA where one is enabled (section 21.3), or a fresh source prediction
   from a policy-preferred source (typically rail);
3. project propagation from the best anchor (own GPS-derived delay on the road, infrastructure
   events on rail);
4. propagation of the source's scalar delay;
5. the schedule.

A lower-ranked source may fill calls a better one does not cover. A final monotone repair keeps
emitted times ordered, leaving the highest-confidence values fixed.

### Several sources on one instance

No source "owns" an instance. Each source contributes constraints and prediction candidates per
capability, and each capability is arbitrated separately. The typical case is a train in the
DÚK area, seen by SŽ nationwide and by DÚK GPS regionally:

| Capability | Preferred | Why |
|---|---|---|
| position | every source's newer fix, weighted by precision; while DÚK GPS is fresh an SŽ fix behind it is dropped; drawn from one source kept while fresh, never back | denser and more precise; an SŽ entry changes in only ~16% of polls |
| progress, current delay | both, intersected: SŽ actuals at points (minute precision) ∩ GPS progress (sub-minute) | both are true; GPS narrows inside SŽ's minute |
| actual events | SŽ point events, then GPS-derived crossings | infrastructure truth at points |
| forward prediction | anchor from the best current estimate, shape from the best predictor | below |
| coverage | DÚK inside Ústecký kraj only, SŽ nationwide | DÚK silence outside its scope is not staleness |

**Anchor plus predicted change.** SŽ knows things the core cannot see, such as a train waiting
for an oncoming train on single track, while the core's current delay from GPS is usually more
precise than SŽ's. The prediction applies SŽ's expected change in delay to the better anchor:

```text
pred(next) = S(next) + own_delay_now + (sz_predicted_delay(next) − sz_delay_now)
```

Calls beyond `next` propagate from `pred(next)` with slack recovery (section 20.5). Whether this
beats SŽ's own prediction or plain propagation is decided per mode and source by `rt evaluate`,
and policy is set from the result. A handover between sources never switches state: the same
interval mechanism takes the new evidence.

## 20.7 Trip lifecycle

Each call has separate `A_arr` and `A_dep` intervals: arrival and departure are different events.
The first call has only a departure, the last only an arrival, and a passage has `arr = dep`.

```text
forecast → pre_trip → running → finished          flags: off_route, stale, lost
     └──────┴→ cancelled ─(seen running)→ running
```

- **Forecast:** proposed by a circulation edge or `block_key` (section 22), before any
  observation binds the trip.
- **Pre-trip:** DÚK State 2/3, or a vehicle at the origin before `S_dep(first)`. Forecast
  assignment only: no progress and no events. A vehicle driving empty to its start may pass the
  trip's later stops; nothing fires.
- **Departure from the origin:** progress leaves the first call's offset window, or the source
  reports it. A vehicle still standing at the origin after `S_dep` has an open departure
  (`A_dep ≥ t`): its departure delay grows; it is not a late arrival.
- **Running:** entering a call's offset window gives `A_arr`; leaving it, or the next fix past
  it, gives `A_dep`. DÚK `ArrivalDT` is arrival-only evidence. SŽ `rr = 1` with `cr` is an
  arrival; moving with `cr` is a departure or passage.
- **Finished:** `A_arr(last)` or progress at the last call. Later observations with the same key
  are `layover`, never progress, and the vehicle is free for its next binding.
- Departure boards show departure delay, arrival boards arrival delay; they are never merged into
  one number.
- **Cancelled:** a source says the trip does not run (`TripCancelled`, stated without a
  vehicle: PID-Q4). A journey not yet running is cancelled, opened if need be: every call
  `cancelled`, no progress, events or estimates, never stale or lost, GTFS-RT `CANCELED` per
  published trip part until it is forgotten. Evidence of running beats a cancellation in either
  order: a journey already running ignores it, and a vehicle seen starting a cancelled one
  restores it. A run of several train numbers is not cancelled by one of them. History keeps
  each cancellation per journey and source, and when it was restored
  (`history.journey_cancellation`). Partial cancellations (skipped calls) come with alerts
  (section 25).

**Off-route with grace.** Until real shapes exist the path is the stop-to-stop polyline, so
deviations are expected and some are correct.

- How far a fix may lie from the path is the geometry trust of section 20.4: a straight line
  between distant stops is trusted less than a short urban hop or a real shape.
- Fixes matching no segment for less than `T` (default 3 min): hold. No progress, binding kept.
- For longer: set `off_route` (detour or diversion). A keyed binding is never dropped for
  geometry. Committed progress and events pause; the lateness follows the held reading
  (section 20.4: the distance driven on a shape, the leg estimate on a chord), so it neither
  freezes nor grows from a stalled projection.
- On rejoining, decoding resumes (section 20.4). Calls passed without matching fixes are shown
  as passed with an inferred time, never as departed; history records them only as inferred
  events when the lateness either side agrees (below).

**Reception gaps.** A call crossed between fixes further apart than `max_event_interval_s` is
not observed. Realtime still shows it passed, at a time interpolated between those fixes
(`inferred`). History records it as an `inferred` event when the vehicle was about as late at
both fixes (within `max_inferred_spread_s`): the timetable then says when it passed, and the
event's interval is what that lateness allows; when the lateness changed across the gap there
is no event. The same goes for the first call's departure before a journey's first fix and the
last call's arrival after its last one (the vehicle lost, or on to its next trip), within
`max_extrapolate_s` of timetable time; such a journey is then finished. The API marks inferred
times as estimated. Predictions hold the last measured lateness
through the gap and never fall back to the timetable as if the vehicle were on time. Without
observations a journey is `stale` after `stale_after_s` (position withdrawn) and `lost` after
`predict_without_data_s` (predictions withdrawn); both are per mode, longer for rail.

**Trigger points.** Arrival triggers `arrival_radius` before a call, departure
`departure_margin` after it, but never past the midpoint to the neighbouring call, so for stops
closer together than the two margins event times still follow call order.

---

# 21. Own delay from GPS and travel-time providers

## 21.1 Own delay by default where GPS is good

Most sources compute their delay the same way Oběhy can, usually worse: coarse, rounded and
stale. **Where GPS is good, Oběhy derives the delay itself and the source's scalar delay becomes
weak supporting evidence.** The main exception is rail: infrastructure events (SŽ passages at
operational points) and operator train delays stay strong. Policy encodes this per source and
mode; `rt evaluate` confirms it on replay.

## 21.2 Progress along the path

Once a vehicle is bound:

- **Path:** the trip's generated shape with its stop offsets when it has one, otherwise the
  stop-to-stop polyline of its calls. No router runs in the realtime core.
- **Progress:** decoded from the sequence of fixes as in section 20.4 (map matching over the
  trip's own path), giving a distance along the path and the gap `(i, i+1)`. Distances always
  come from the geometry; a package's stop offsets are metres along the shape (serving 5.2).
- **Stop events from path offsets, not proximity:** arrival and departure trigger points per
  call (section 20.7); an event is committed when every surviving hypothesis has passed it.
  Committed events are the strongest road anchors.
- **Between stops:** `t − S(position)` is the current delay, where `S(position)` interpolates the
  schedule between `S_dep(i)` and `S_arr(i+1)` along the path. It enters the timeline as a
  `gps_derived` constraint with uncertainty from fix age and accuracy.

## 21.3 Remaining time

- Progress along the path plus propagation with hop running times learned live (section 20.5)
  is the default and is sufficient wherever stops are close together. That covers urban and
  regional traffic.
- A pluggable `TravelTimeProvider` interface exists **only for long gaps between stops** (coaches,
  motorway sections). Input: the instance, current progress and target calls. Output: ETAs with
  uncertainty, entered as prediction candidates.
- A segment is eligible when the distance or scheduled running time to the next call exceeds a
  policy threshold (for example 20 km or 20 minutes) and the trip or line is enabled for the
  provider.
- **The core is built ready for providers, but none is implemented yet.** External routing or
  traffic APIs such as Mapy.com come later with forced corridors (waypoints), caching, sparse
  calls (never per GPS update), monthly request and cost limits, automatic fallback, and a
  historical benchmark. A provider is enabled only on lines where replay shows it beats
  propagation. API failure never breaks realtime output.

## 21.4 Railway estimation

Rail runs use passenger stops, operational points with scheduled passage times, SŽ passage events
and available GPS. A recent infrastructure passage anchors the state more strongly than an older
position. GPS-inferred passages of operational points (crossing the point's path offset,
interpolated between fixes) are derived events with lower rank than infrastructure events.

## 21.5 Confidence

Confidence reflects the age of the last observation, distance to the path, number of recent
observations, trajectory consistency, quality of scheduled timing points, source precision and
availability of actual events.

---

# 22. Learned vehicle circulations (oběhy)

An **oběh** is the chain of trips one vehicle works in a day. Static data rarely contains it: JDF
has no blocks, and only CZPTT and some GTFS sources supply `block_key`. Oběhy learns circulations
from history wherever a source provides a stable vehicle identifier: DÚK `ID`, Arriva licence
plates, PID vehicle IDs, later cross-source vehicles (section 27) and train sets (section 28).

Circulation knowledge comes from four sources:

| Source | Keyed by | Kind |
|---|---|---|
| static `block_key` (CZPTT, some GTFS) | release trips | static fact |
| imported rosters (operator rotation plans, `ref.roster`) | train number + validity + day mask; each step may name a unit, a vehicle type or nothing | plan |
| learned circulation edges (below) | literal timetable-stable keys + day class | prior |
| observed vehicle days (below) | journeys | fact |

Forecast precedence for "what runs next and with which vehicle" is static block > roster valid
that day > learned edge; a learned edge is shown only where the roster is silent, and
`rt evaluate` tracks how often rosters are wrong. Observed actuals always win for history.
Rosters resolve to the active release through `source_key(czptt:train_number)` on activation.

The learned and observed layers never depend on release-scoped trip IDs.

**Observed layer (facts).** `history.vehicle_chains` cuts vehicle days live from the
confirmed vehicle assignments: keyed bindings of a source `vehicle_key`, and `vehicle_assignment`
facts from sources that name which vehicle works which train numbers (section 28). For each
vehicle and service date (section 19.3) it gives the ordered journeys (section 29), with first
and last sightings, layovers and gaps; nothing is materialised, so today's are there too. Weak
inferences never enter it, so they cannot feed their own prior.

**Tour identity.** A tour is a plan keyed by journey keys; a vehicle is never part of it, so a
vehicle can work a different oběh every day and a mid-day swap changes only the live binding.
`tour_id` is opaque and stable: rosters and blocks keep their own names (`roster:<dataset>:<name>`,
`block:<key>`); a learned chain is `learned:<feed>:<day_class>:<first journey key>`, renewed when
its first journey changes. Each observed vehicle day is matched to a tour with
`tour_match_share` (the share of the day's journeys that follow the tour), so per-oběh history is
one query.

**Learned layer (successor edges).** Each edge reads "after journey key A, this vehicle usually
does key B next":

```text
circulation_edge
    feed, prev_key, next_key, day_class       keys are literal timetable-stable keys
                                              (cis:line_trip, czptt:train_number)
    support          decayed count of days a vehicle did A and then B
    trials           decayed count of days A was observed with any successor
    last_seen, layover_p10, layover_p50, same_stop_share
    prev_fingerprint, next_fingerprint        at learning time
    status           active | dormant
```

- **Learning** is one `INSERT … SELECT` over consecutive journeys of vehicle days where B starts
  within 90 minutes of A's end. Counts decay with a half-life of about 14 days, so the model
  follows roster and timetable changes. `p = support / trials`.
- **Day class** (working day, Saturday, Sunday or holiday, school holiday) comes from the
  service calendar.
- **Fingerprints guard validity; they never match.** A fingerprint is `(line, origin location,
  destination location, S_dep(origin))`.
  - If a release keeps key A but A's fingerprint changes (the number now names a different
    journey), the edge becomes `dormant`. It is re-learned in a few days; nothing is carried
    over fuzzily.
  - Edges whose keys vanish from the active release also go dormant. They revive when the key
    returns (seasonal and holiday versions).
  - Each activation runs this check as one SQL statement.
- CZPTT and GTFS `block_key` are used directly where present; they are static, not learned.
  CZPTT's names the train path (its run's parts), not a circulation.
- **Served** (section 30): the observed layer as `vehicles/<id>/days`,
  `trips/…/circulation` and `circulations` (a source's day, by company and mode, by route or
  by one source vehicle), cut live from `history.vehicle_assignment` by
  `history.vehicle_chains`, so today is there too. Each assignment keeps the vehicle the worker
  resolved its report as (registry key, stated identifier such as a plate, or co-located
  partner, as the live map names it; on a rail run the unit, not the train), so a vehicle's
  days are the reports that were it.
- **A journey's line as it ran.** The journey key stays its identity; each schedule snapshot
  also keeps opaque copies of its trip's `route_id`, mode and `agency_id`, so a past day scopes
  and draws by the line it ran as after its release is gone. With the calls this is the
  fingerprint above. Presentation (colours, current names) joins the active route by
  `route_id`, never a trip.
- **Physical vehicles only.** A source's manifest says per mode whether its vehicle IDs name
  physical vehicles (`[vehicles] physical`; PID's metro runs keyed by trip and trains keyed by
  number do not). Oběhy and the links to them follow only those, decided at read time, so
  turning a mode on applies to the days already kept.

Uses:

1. **Forecast assignment.** When a bound vehicle finishes A and an edge has `p ≥ 0.8` and
   `support ≥ 5` (policy), publish "expected next: B, vehicle V" as a forecast with `p` before B
   starts. It is never a binding: B binds only through its own key.
2. **Knock-on delay.** `pred_start(B) = max(S_dep(B, first), pred_arr(A, last) + layover_p10)`,
   a cross-trip anchor for section 20.5.
3. **Vehicle forecasts** in the API: the expected vehicle and its features (low floor, air
   conditioning from the DÚK register), flagged as a forecast with its confidence.
4. **Static feedback (optional, later).** High-confidence patterns may be exported as a reviewed
   candidate block file for JrUtil. They never become identity.

DÚK's first capture already gives a usable signal: 90% of consecutive links start at the stop
where the previous trip ended, with a median layover of 15 minutes.

**Guardrails.** Circulation evidence is a prior and never produces actual stop events.
Thresholds are versioned policy. Before the prior is enabled for a source, `rt evaluate` measures
the forecast hit rate and delay error with and without circulation anchors.

---

# 23. Capability policy and arbitration

There is no global source ranking. Trust is capability-specific, mode-specific, geographically
scoped, sequence-scoped and freshness-limited.

## 23.1 Default capability preferences

| Information | Preferred evidence |
|---|---|
| Train platform | Fresh infrastructure assignment |
| Actual rail passage | Infrastructure event at an operational point |
| Vehicle identity | Operator or IDS vehicle registry |
| Current position | Freshest spatially plausible AVL/GPS observation |
| Road delay | Own GPS progress where GPS is good; else the best source delay |
| Rail delay | Infrastructure events intersected with GPS progress (section 20.6), then operator delays |
| Per-stop ETA | Own anchor plus a validated source's predicted change (section 20.6), own propagation, or an enabled travel-time provider |
| Coarse scalar delay | Fallback |
| Alerts | Preserve and deduplicate; no universal winner |
| Composition | Most authoritative permitted source |

## 23.2 Policy configuration

```toml
[[policy]]
source = "sz"
mode = "rail"
capability = "platform"
scope = "nationwide"
priority = 100
max_age_seconds = 300

[[policy]]
source = "duk"
mode = "bus"
capability = "delay"
scope = "duk"
priority = 40              # below own GPS-derived delay
max_age_seconds = 90

[[policy]]
source = "arriva-express"
capability = "inference"
score_floor = 0.0          # tuned on replay
margin = 2.0
```

Priorities and thresholds are versioned and set from `rt evaluate` results, not guessed.

## 23.3 Eligibility gates

Before comparison, reject or downgrade evidence that fails: a binding of sufficient confidence,
plausible timestamp, freshness, source coverage, plausible speed and movement, proximity to the
expected path, consistent operating date, consistent sequence progression (section 20.4) and
acceptable source health.

## 23.4 Conflicting positions

Never average contradictory positions. Prefer the claim that best satisfies freshness, policy,
path plausibility, trajectory continuity, source accuracy and sequence scope. Record the conflict;
the losing observation stays stored.

## 23.5 Selected-state provenance

Every selected value exposes internally: value, interval, source and channel, source and received
timestamps, method, selection reason, confidence, and the competing evidence.

---

# 24. Dynamic posts and train platforms

Platform and post assignments are realtime evidence:

```text
platform_evidence
    instance, call sequence, raw platform/track value, boarding_point_id (if mapped),
    source, assigned_at, valid_until, confidence
```

Arbitration order: fresh infrastructure assignment > fresh operator or IDS assignment > previous
still-valid assignment > scheduled static boarding point > unspecified boarding point.

All known posts and platforms should exist in the static build, even if few scheduled calls use
them. An unmappable realtime post or platform keeps its raw value, is exposed in the API and
debug output, never becomes an invented GTFS stop ID, and becomes a review item for the next
static build. Where the assigned boarding point exists in static GTFS, publish it against the
correct stop sequence and keep the stop-place relationship intact.

---

# 25. Alerts

Alerts are independent evidence mapped to precise scope:

```text
alert_scope
    trip_id or run, route_id, from_sequence, to_sequence, stop place or boarding point,
    geographical scope
```

- Whole-trip incident: the whole trip or run.
- Stop-specific incident: the stop place or boarding point.
- Segment-only incident: the affected sequence range. Do not expose a PID-only segment disruption
  as a nationwide route disruption.

Deduplicate by normalized text, active period, scope, cause, effect and source references. Never
merge alerts only because they mention the same line. Where GTFS-RT cannot represent the exact
scope without becoming misleading, publish the closest safe selector, keep the precise scope in
the project API and expose provenance. Alerts are emitted per feed, with entities of that feed
only.

- **Any source, one shape** (`obehy-core` `alerts.rs`): cause, effect and severity in GTFS-RT
  terms, active periods, texts per language, and the entities as the source names them (an
  identifier in a source key namespace). An alert channel's poll states its whole current set:
  alerts are upserted into `rt.alert`, those missing withdrawn; withdrawn ones are deleted after
  the raw archive window.
- **Resolution is SQL** (`rt.alert_target`): entities join `source_key` of the active release,
  and the key's load gives the feed. A new release re-resolves them; an entity no key names
  stays unresolved and visible, never guessed.
- **Not core state.** An alert informs a scope; it does not move a vehicle or a journey. Alerts
  are not replayed and do not pass through the core. An alert that states a trip's fate (a
  trip-scoped NO_SERVICE, skipped calls of a trip) is also emitted by its decoder as a fact
  (`TripCancelled`, section 20.7) and goes through the core like any observation; a route- or
  stop-wide alert never does (rule 10). No source states one yet.
- **Published** in each feed's GTFS-RT message after its trip updates and positions, under our
  IDs, informing only that feed's entities; in the API at `/alerts` (by line, stop place,
  trip) and on boards (with each row's alert IDs) and trips (the trip's and its line's, and of its
  stops' only the severe ones, which the web app shows for stops still ahead: a stop's other
  alerts are shown on that stop's board, not on every trip calling there). Stop places
  and lines, cached per release, are not given alerts: their alerts are `/alerts?stop=` and
  `/alerts?line=`.
- **Sources:** PID's VYMI events (GTFS-RT, route-scoped) and infotexts (stop-scoped,
  `docs/sources/pid.md`). Trains: SŽ (to come).

---

# 26. Realtime sources

Order of implementation: **DÚK and SŽ first, then PID, then Arriva Express and further long-tail
sources.** Every source starts with a dossier and recorded payloads (section 18.2). Details below
are expectations to be confirmed by the dossier.

## 26.1 DÚK

Dossier: `docs/sources/duk.md` (25-hour capture replayed against a v5 release; quirks DUK-Q1–Q12).
The vehicle list covers DÚK-range buses (3–4 digit `ID`s), DPmÚL (`30xxxx`) and Teplice
(`40xxxx`) city buses, and trains in the DÚK area (`20xxx`, keyed by train number):

- the CIS line (zero-padded by the connector) and the CIS trip number →
  `TripKey(cis:line_trip)`, taken literally (section 19.1). In the capture 99.1% of DÚK-range
  and 96.7% of Teplice running episodes resolve to exactly one trip. DPmÚL resolves 79.7%; most of
  the rest are weekend trip numbers reported on weekdays, which stay unmatched;
- the public line, a signed delay in whole minutes, the actual arrival at the last stop and its
  timetabled departure (which identifies the call without stop mapping), and a vehicle state:
  off, running, at a stop, waiting before the trip, or running to the trip's first stop. The two
  pre-trip states give forecast assignments only and never advance the trip (section 20.7);
- GPS position, bearing and fix time, last activity time, low-floor flag.

This is a timed source with explicit arrival evidence. Its delay mixes arrival- and
departure-based values and jumps by the dwell slack: it is weak evidence spanning both events,
and own GPS-derived delay is DÚK's delay source. DÚK stop node/post IDs are not used: trips match
by key and progress comes from GPS. Bus `ID`s are the fleet numbers printed on the buses, stable
across trips and days, so DÚK history seeds the circulation model. DÚK train entries (95.3% of
running episodes resolve to one CZPTT run) add a dense GPS position and delay to the run that SŽ
also describes (section 20.6).

## 26.2 SŽ

Dossier: `docs/sources/sz.md` (25-hour capture replayed against a v5 release; quirks
SZ-Q1–Q9). The SŽ train map (`mapy.spravazeleznic.cz`, layer `OsVlaky`) returns all trains as
GeoJSON with a response timestamp. Per train:

- an ID `TR/<company>/<core>/<variant>/<year>/<date>`: the CZPTT TR identity and the operating
  date → `TripKey(czptt:tr)` + `OperatingDate`. 99.7% of train-days resolve to exactly one run;
  a TR with two timetables active that day falls back to the train number;
- position in S-JTSK/Křovák (EPSG:5514, transformed to WGS84) and bearing;
- train category, number and name, origin and destination;
- the last point by name, with timetabled and actual `HH:mm` times and a "standing there" flag →
  actual arrival, departure or passage at passenger and operational points;
- signed current delay in minutes, a predicted delay, the next point (SR70 with check digit) and
  the next passenger stop (5-digit SR70) with timetabled and predicted times;
- operator, rail-replacement and diversion flags.

Times carry no date and are recovered from the response timestamp (section 19.3). Last-point
names map to SR70 through the SR70 catalogue, then to the run's calls at or after current
progress. SŽ anchors rail runs strongly and supplies the forward prediction shape (section 20.6),
but does not override a fresher, spatially more precise GPS position. Platforms come from station
departure boards, a separate channel still to be investigated.

## 26.3 PID

Golemio APIs for vehicle positions, trip progress and departures (`TripKey` via `gtfs_trip_id`
keys in `source_key` on the overlaid parts, train numbers for trains), and PID GTFS-RT
**for alerts only**. PID protobuf is never proxied unchanged; every ID is rewritten to the active
release, and alerts are mapped to entities per feed. PID trains apply to the complete CZPTT run
(sections 13 and 19.4). Capabilities are handled independently: positions, progress, predictions, alerts,
occupancy and vehicle identity. Dossier: `docs/sources/pid.md`. Vehicle positions are polled as
deltas (`updatedSince`), so only vehicles that changed are observed; the API key is a runtime
secret.

## 26.4 Arriva Express and long-tail sources

Dossier: `docs/sources/arriva-express.md`. Arriva's fleet-wide location feed is filtered to
Arriva Express only. Per vehicle it gives the CIS line, the destination and the **next** stop
name (labelled `lastStopName`), an at-stop flag, a signed truncated delay in minutes, GPS with
bearing, the licence plate and a report time (local time mislabelled as UTC); no trip number and
no date (quirks ARRIVA-Q1–Q7). It is the reference keyless source: inferred matching by line,
destination, next-stop changes, time and GPS (section 19.2; 61 of 61 scoreable episodes of the
capture resolve to exactly one trip), continuity by plate, own GPS delay (section 21), and later a
travel-time provider on long motorway segments. DPKV-style sources (line, trip, delay, untimed
GPS) use the exact `TripKey` path with untimed-GPS handling (section 19.6). Each further source is a connector, a manifest, a dossier and
fixtures.

---

# 27. Vehicle registry

Vehicle data comes from the sources and from curated datasets.

- **Sources** state what they know live, mapped onto the vocabulary by each connector: PID
  (wheelchair access, air conditioning, USB, the operator running the trip, category, fleet
  number), DÚK (low floor, air conditioning), DPMD (fleet number, model, plate), MPVnet and
  Arriva (plate).
- **Curated datasets** are git-reviewed files loaded by `obehy ref import` into `ref.*`, each
  replaced as a whole per version and ranked by a priority; `ref` is a mirror, never a source
  of truth.
  - Oběhy's own list (`vehicles`, priority 0, public, `jrunify-ext-geodata/vehicles/`) is the
    registry being built up, keyed by plate or by source and ID.
  - Seeds fill it meanwhile: the DÚK register (`duk-register`, priority 10,
    `jrunify-ext-geodata/vehicles/duk.csv`, in the list's own format) and PID's vehicle models
    from Golemio (`pid-vehicles`, priority 20, fetched by the server). The curated files are to
    ship with releases; until then they are imported by hand.

A vehicle is identified at one of three levels:

```text
exact vehicle   a report bound to a vehicle_id by a key, or paired with one (below)
vehicle type    vehicle_model_id (Iveco Crossway LE 12M, ČD 814, Bmz 245)
category only   attributes without an entity ("low-floor bus")
```

**Keys.** A registered vehicle is known by keys valid over dates, because fleet numbers are
reused and plates change:
- a source's vehicle ID (`duk`, `1001`);
- an identifier any source may state: licence plate, EVN, series number. `[identifiers]` in
  `data/vehicles/attributes.toml` says how each is compared (plates as letters and digits,
  EVN and series numbers as digits).

A report is bound by its source key first, else by the identifiers it states live, in the
vocabulary's order; where two datasets' keys claim it, the lower priority wins. So a DÚK bus
the seed knows by its DÚK ID and our list by its plate is one vehicle when MPVnet reports that
plate. EVN/UIC and series numbers are the natural keys of rail vehicles.

**Co-location.** Two sources may report one vehicle with nothing to bind them (a DÚK ID and an
MPVnet plate no key connects). Reports of different sources on the same journey whose fixes,
at most `max_fix_gap_s` apart, lie within `distance_m` at least `min_fixes` times over
`confirm_s` are one vehicle while that holds (`bound_by = co_located`, `[pairing]` in the
vocabulary). They part when `apart_m` apart, on different journeys, or not seen together for
`hold_s`. Pairs join transitively. The vehicle is a member's registered vehicle when one has a
key, else the one its reports are already known by, else the report of the best-ranked source.
A report on a rail run is the train its number names (`train:<number>`), never co-located. Pairings never write keys: each is kept in `rt.vehicle_pairing` as a
candidate for review (`/debug/vehicles/pairings`).

- `vehicle_id` is opaque, minted in the curated files and never recycled. An operator move
  changes a key or attribute, not the vehicle.
- A report without a key or partner gets history and state under
  `{source}:{source_vehicle_id}` and re-attaches when a key is curated.

```text
ref.dataset                 dataset, version, title, private, priority, imported_at, rows
ref.vehicle                 vehicle_id, dataset, vehicle_model_id, public_label
ref.vehicle_key             vehicle_id, dataset, (source, source_vehicle_id) | (scheme,
                            identifier), valid_from, valid_to
ref.vehicle_model           vehicle_model_id, dataset, manufacturer, model, mode
ref.vehicle_attribute       vehicle_id, attribute, value, dataset
ref.model_attribute         vehicle_model_id, attribute, value, dataset
rt.vehicle_attribute_observed  source, source_vehicle_id, attribute, value, first_seen, last_seen
rt.vehicle_pairing          two reports, first and last seen, fixes, confirmed, last journey
rt.vehicle_profile          vehicle_id, the main attributes as columns, every statement (json)
vehicle_media (later)       vehicle_id | vehicle_model_id, url, licence, attribution, source
```

- **Attributes** use a closed vocabulary (`data/vehicles/attributes.toml`: low floor, air
  conditioning, USB, Wi-Fi, contactless payment, fuel, manufacturer, model, year, capacity,
  plate, fleet number, EVN, series number, operator, …). A field outside it may be kept as
  `raw:<source>:<field>`.
- Live values are written only on change and touched every `touch_s`, kept across restarts.
- **Precedence**, per attribute: curated (the best-priority dataset) > live (the attribute's
  own source order, else `live_sources`, then the latest statement) > the model's default.
  Disagreements are flagged, never averaged, and every statement is kept with its origin,
  source and time.
- **The worker resolves, the API reads.** Identity and precedence are decided once per change
  (a live value, a pairing, a registry reload announced by `NOTIFY obehy_registry`) and
  written: `rt.vehicle_state_current.vehicle_id` and `bound_by` per report, and
  `rt.vehicle_profile` per vehicle.
- **Provenance.** A vehicle names every source reporting it and how each report was bound; a
  trip names the sources its realtime came from (`rt.trip_state_current.sources`: when each
  last brought anything new, its last usable position, its delay, whether it leads the
  position).
- Media: whether an image is cached or linked is decided by its source licence; attribution is
  always shown.

---

# 28. Compositions and vehicle assignments

Two different facts, kept apart:

- **`vehicle_assignment`**: which vehicle works a journey. It comes from bound live reports,
  or from sources that publish assignments by train number. Assignments make vehicle days, so
  trains get observed tours too (section 22).
- **Composition**: the formation of a train, which may name exact vehicles, only vehicle
  types, or neither.

```text
rt.composition       journey (feed, key_namespace, key, service_date), source, from (location_id,
                     visit_n), to (location_id, visit_n) | open, digest, first_seen, observed_at,
                     fetch_id (→ rt.lookup_fetch: the raw answer)
rt.composition_unit  composition, sequence, kind, role, vehicle_id?, vehicle_type, coach_number,
                     classes, features, texts, destination, details, its own from/to | null
```

- **Kept per journey key**, the first a trip has of `czptt:tr`, `cis:line_trip`,
  `pid:gtfs_trip_id`: stable across timetable versions. The parts of one train can share a TR
  key; each trip shows the spans on its own calls (`rt.composition_spans`).

- **Each unit has its own span** within the journey: units join and leave en route.
  `650.002+650.003pk (Most – Ústí nad Labem hl.n.)` is 650.002 for the whole run and 650.003
  attached as a pusher (`pk`, postrk) between Most and Ústí. Roles come from a codes table;
  unknown suffixes are kept raw.
- **Segments are derived**: the journey split at every span boundary, each piece listing its
  units (start–Most `650.002`; Most–Ústí `650.002 + 650.003 (pusher)`; Ústí–end `650.002`).
  The API answers both `units[]` as stored and `segments[]`.
- **Answers "from station S onward"** (ČD) are units open from S until a later answer from a
  later station closes them; adjacent identical answers merge (an identical answer from
  further on only moves `observed_at`; one from the same station replaces its units).
- **A unit naming a vehicle binds through the registry's keys** (EVN, series number), so the
  unit, the vehicle's live report and its registry entry are one `vehicle_id`. A type-only unit
  gets features from its model.
- **Two sources on one segment combine, never overwrite.** A source naming exact vehicles (an
  EVN per unit) and ČD's type-level answer (series and coach numbers, classes, services) are
  matched per segment by sequence and type: the vehicle identity from the first, the coach
  detail from ČD. Units that do not match stay listed with their own source, and the segment
  is flagged. With ČD the only source so far, units are listed per source.
- Composition sources are **lookups** (section 18.2): fetched on demand or by bounded
  prefetch, never polled for every train. Their `plan` picks the station from the schedule and
  live state, for example the next passenger call.

Order: the ČD source first (`docs/sources/cd.md`: coach types, numbers, classes and services
from a station onward, for ČD's trains). 55p.cz (exact vehicles per train) is a future source only: nothing
retrieves its data until explicit permission covers retrieval, storage, display,
redistribution and caching duration. The project API is the rich source of truth; GTFS-RT
carriage details are populated only where suitable.

---

# 29. History

History must survive JrUtil reruns, timetable versions and release retention. The mirror keeps
only the active release (a rollback reloads a fetched one), so history **never references
`static.*`**: it is self-describing.

**Journey.** The history key of an operating instance is

```text
journey = (feed, key_namespace, key, service_date)
          e.g. jdf | cis:line_trip | 582492:143 | 2026-10-08
               czptt | czptt:train_number | 6608 | 2026-10-08
```

`trip_id` and `release_id` are attributes of a journey, never its key.

**Schedule snapshot.** When a journey is first bound, its planned calls are copied:

```text
journey_schedule    journey, revision, release_id, trip_id, route and headsign text
journey_call        journey, revision, ordinal, location_id, visit_n, passenger_service,
                    scheduled_arrival, scheduled_departure, location name
```

Stop and rail-location IDs are registry-stable; names are copied for display. `visit_n` counts
visits of a location within the journey, so A → B → A has two distinct calls at A.

**Events attach to `(journey, location_id, visit_n)`.** They never attach to `trip_call.sequence`
or an ordinal, because those can shift between versions. Keep these distinct: scheduled event,
source prediction, project prediction, source-reported actual event, GPS-inferred actual event.

```text
actual_stop_event
    journey, location_id, visit_n, revision, event_type (arrival | departure | passage),
    event_time, interval, method (source | progress | inferred),
    confidence, source_ids, derivation
```

**Mid-day activation.** A new release re-snapshots every journey as a new revision; old
revisions are kept. Events re-attach by `(location_id, visit_n)`. An event whose call no longer
exists stays with the revision it was recorded under and is flagged `orphaned`. It is never
deleted and never moved to another stop. The revision diff is logged.

**Derivation.** Every history row carries `derivation = (core_version, policy_version,
release_id)`. Inside the raw-archive window (section 18.4), history is a rebuildable cache:
`obehy-rt replay --write-history --from --to` regenerates days after a fix. Outside the window
it is frozen and kept as recorded, which is why the snapshot must be complete.

**Storage.** With PID a day is about 2.9 million stop events and 1.5 million scheduled calls, so
the two large tables stay narrow. `history.journey` numbers each journey (`journey_id`); its
natural key stays its primary key and identity. `journey_call` and `actual_stop_event` refer to
the journey by that number and to stop IDs, names, methods and sources through `history.term`, a
dictionary of the strings history keeps (still self-describing). `history.named_call` and
`history.named_stop_event` read them back as text. Every history table is partitioned per
service date.

Retention on one machine (64 GB):

- partition high-volume tables by time: `rt.observation` per UTC hour, history per service date;
- keep high-resolution observations for hours (`[retention] observation_hours`, past the warm
  replay window);
- keep history for a window, `[retention] history_days` (21), dropped a day at a time; the API's
  history spans stay within it. Longer history needs more disk or an export;
- keep raw payloads for the rolling window, and pinned corpora indefinitely;
- a disk guard (`obehy jobs hourly`, `[guard]`) keeps free space: below it the oldest raw days
  go, then the oldest history days, never below their minimums. Release loads wait for room for
  their copy of the timetables.

---

# 30. Project API and map

The frontend consumes only project-owned contracts. It never knows whether a vehicle came from
PID, DÚK, SŽ or another provider.

```text
/gtfs/jdf.zip, /gtfs/czptt.zip, /gtfs/manifest.json, /gtfs/versions/<run-id>/…
/gtfs-rt/{jdf,czptt}/{vehicle-positions,trip-updates,alerts}.pb
/tiles/<run-id>/{stops,routes}.pmtiles

/api/v1/status                              release, activation, source freshness
/api/v1/stops?q=…|bbox=…|near=lat,lon       stop places by name (case and diacritics folded),
                                            viewport or distance
/api/v1/stop-places/<id>                    facilities, boarding points and lines
/api/v1/stop-places/<id>/departures|arrivals
/api/v1/departures|arrivals?stops=a,b,…     both feeds; scheduled + realtime + the vehicle;
                                            `next` cursor for the following rows
/api/v1/trips/<trip_id>/<service_date>      calls, amenities, features, notes, connections,
                                            journey links, vehicles, realtime state
/api/v1/trips/<trip_id>/<service_date>/live what changes while it runs: realtime, vehicles, the
                                            boards' platforms, alerts
/api/v1/trips/by-key/<namespace>/<key>/<service_date>
                                            308 to the trip a source key names
/api/v1/trips/…/composition?from=<location> pending | fresh | stale | not_available:
                                            units with spans, segments (section 28)
/api/v1/trips/<trip_id>/<service_date>/circulation
                                            its oběh that day: the vehicles that worked it,
                                            each with its chain; the feed's block (section 22)
/api/v1/trips/<trip_id>/history             its journey's recorded runs under every trip ID
                                            it had: actual times, delays, vehicles; per stop
                                            the on-time share, median and 90th percentile
GET  /api/v1/app/notice?build=               what the app tells those with an old build (or null)
POST /api/v1/trips/match                    a MOTIS trip (Transitous, motis.obehy.cz) → the whole
                                            Oběhy trip and which call each stop is, or why none
                                            (unknown dataset, not found, …); for the native app
                                            (data/api/motis-datasets-v1.toml)
/api/v1/lines?q=…                           search
/api/v1/lines/<route_id>                    validity, integrated systems, features and notes;
                                            the date's trips, first and last departure, and
                                            stop patterns
/api/v1/lines/<route_id>/timetable[?date=]  the printed timetable: per direction one stop
                                            order, every trip a column with its codes,
                                            notes and calendar text, arrival and departure,
                                            boarding and passing per stop
/api/v1/lines/<route_id>/trips              the date's trips, realtime state and vehicles
/api/v1/vehicles?bbox=…[&include=unmatched,not_in_service]
/api/v1/vehicles/<vehicle_id>               state, registry entry, source reports and how each
                                            was bound, attributes with every statement
/api/v1/vehicles/<vehicle_id>/days          its oběhy: the journeys it worked, day by day
/api/v1/circulations?source=&date=&agency_id=…[&mode=…] | &route_id=
                                            a source's oběhy on a date: the chains of its
                                            vehicles that worked a journey of the companies
                                            (and modes) or of the route, each whole, the
                                            matching journeys marked; /circulations/scopes the
                                            date's sources, a source's companies, modes and
                                            the lines its vehicles worked
/api/v1/alerts?line=…|stop=…|trip=…[&at=…]  current alerts by scope; /alerts/<id> any

/api/v1/debug/release                       the active release, packages, loads, activations
/api/v1/debug/realtime/sources              polls per channel; what each source feeds now
/api/v1/debug/realtime/unmatched            unbound observations by reason, with examples
/api/v1/debug/realtime/instances/<instance> state, parts, vehicle reports, observations
/api/v1/debug/vehicles/<vehicle_id>         reports, keys, pairings, statements, profile
/api/v1/debug/lookups                       lookup requests and the upstream requests they sent
/api/v1/debug/vehicles/pairings             co-located reports: candidate registry keys
/api/v1/debug/vehicles/registry             datasets and what they hold; conflicts
/api/v1/debug/static/trips/<trip_id>        the raw static codes behind the readable features
```

- **Punctuality is a journey's,** never a line's or a stop's: a line's journeys differ too
  much to share one figure. A trip's history gives, per stop, how its journey ran over the
  days as a distribution (on-time share, median, 90th percentile, worst).
- **The API decides how late, once for every client** (`api/punctuality.py`): a delay is in
  shown minutes (expected less scheduled, each cut to the minute; a delay known only in seconds
  is floored), with a band from `api-v1.toml` `[punctuality]` (early ≤ −2, on time −1…+2, late
  3…9, very late ≥ 10; unknown without a live estimate or when stale; cancelled). Boards, trip
  calls (the time a rider meets: the departure, at the last call the arrival), vehicles, a
  trip's realtime and history carry `delay_min` and `punctuality`; clients only colour and word
  them. Which trip and journey a request means is decided once too (`api/resolve.py`).
- **Clients word and draw; the API decides.** What every client would otherwise work out the
  same way is the API's: which calls are passed and the next one, a run's merged calls (in-seat
  parts before and after the trip) and the alerts it shows (`include=run`), a composition's stretches, cab ends and where the rider is
  (`api/formations.py`), notes grouped in print order with how each sign shows (`codes-v1.toml`
  `[signs]`), step-free boarding, a board that fills its page, oběhy rows per vehicle, which
  MOTIS stop is which call (by stop key), colours, plates and vehicle names (`api/labels.py`).
  The web and the app keep wording, tone, layout (a timeline's bars, a map's labels), animation
  and what ticks with the clock: the API answers with facts and rules, not one screen's drawing.
- **Trips are identified by the feed's `trip_id` and the service date;** vehicles by their
  vehicle ID. Source keys (`cis:line_trip`, `pid:gtfs_trip_id`, `czptt:train_number`, …) are
  lookup aliases only, answered with a redirect, and a trip's preferred journey key is an
  attribute. A `trip_id` lasts one timetable version of its line (section 6): an older one
  answers 410 with the journey it ran as (from `history.journey_schedule`), whose key resolves
  through `by-key` against the active release.
- **The public realtime model** is, per call: `estimate`, `status` (`scheduled`, `predicted`,
  `actual`, `inferred`, `no_realtime`, `cancelled`) and `source_class`. Intervals, confidence and
  provenance stay in the debug API. Public fields are only ever added. `no_realtime` needs
  per-region coverage and is not emitted yet: a trip without realtime state is `scheduled`.
- `obehy api` is FastAPI over a read-only pool; each request is one repeatable-read snapshot
  that reads the active publication first, so static and realtime rows are of one release. Its
  OpenAPI schema generates the frontend's TypeScript types. Its limits (search, viewport
  areas, departure lookback, vehicle age, cache ages) are the versioned
  `src/obehy/data/api/api-v1.toml`.
- **Static codes are readable.** JDF fixed codes (pevné kódy) and CZPTT KADR codes, typed by
  JrUtil into `assignment.kind`, are answered as features: one per source code at one place,
  with the kinds it means, its Czech label the code's official text (JDF 1.11 Tabulka pevných
  kódů, with its trip and stop wordings; the KJŘ text of CZPTT central notes 10–46; the train
  activities), an English label and an icon key. From them come whole-trip `amenities`
  (wheelchair, bicycles, reservation, …, the strongest statement winning), per-call `flags`
  and `boarding`/`alighting` (from the GTFS codes; an origin's no alighting and a terminus's
  no boarding are no flag), stop `facilities`, calendar designations as text and integrated
  transport systems by name. The vocabulary is the versioned
  `src/obehy/data/api/codes-v1.toml`; integrated transport codes come from the CIS JŘ MHD
  list and, at 30000 + its code, the IDS list. Raw rows in `/debug/static`.
- **Debug endpoints are in the OpenAPI document** under the `debug` tag, uncached; they answer
  raw rows whose shapes follow the tables and may change.
- The frontend lives in `web/` (Vite, React, MapLibre GL JS) with its own toolchain.
- The base map is OpenStreetMap vector tiles in the OpenMapTiles schema from a public host
  (OpenFreeMap, no key) in the project's own style; it puts no load on our servers. Stops and
  routes are PMTiles, generated per release and served as static files.
- Vehicles are drawn on the map's WebGL canvas (deck.gl, never DOM markers) and glide to each new
  position. The map asks `/vehicles` by fixed grid cells, not by its viewport, so every viewer
  asks for the same URLs and nginx's 5 s micro-cache answers them all.
- One marker per journey, by the GTFS-RT rule (`obehy-core` `publish/represent.rs`): a rail
  run is one train (the SŽ map's train and a unit's GPS are one), a bus several sources report
  is the vehicles of the source the tracker follows. The worker writes it as `represents`;
  `/vehicles` lists only those. A vehicle two sources report takes its trip and state from its
  best-ranked report (standing for its journey, then the state, then the source), its position
  from its freshest.
- On the desktop the map is the base under every tab; a tab's content is fixed-width panels
  over it on the left (a trip opened from a board beside the board), and the map draws what
  they focus on: a board's stop, a trip's path and vehicle. The phone shows tabs as pages and
  the map tab with the vehicle in a bottom sheet.
- Vehicles are read from `rt.vehicle_state_current` of the active release, filtered by bounding
  box and the maximum age; a vehicle's trip is the feed trip (rail: the run's part) it is on.
- Departures join `active.*` with the realtime state of the active `release_id` by feed trip
  ID: `rt.trip_part_current` maps each feed trip, a rail run's part included, to its slice of
  the journey's calls in `rt.trip_state_current`. A departure scheduled before the board's
  start stays while its estimate is still to come; each trip's final passenger call is dropped.
- A board covers one stop place and its boarding points, or with `group=true` its station
  group (section 7.4): a railway station and the stop in front of it, as one board.

**Vehicles without an active trip.** Every vehicle has a `state`:

| State | Meaning | Default in `/vehicles` |
|---|---|---|
| `running` | bound and running | shown |
| `positioning` | pre-trip or empty run to the start; carries the forecast next trip | shown |
| `layover` | finished a trip, waiting; carries the next trip from a circulation edge | shown |
| `unmatched` | its key does not resolve today; carries the reported line | `include=unmatched` |
| `not_in_service` | parked, yesterday's key, or DÚK State 255 | `include=not_in_service` |

Positions older than the source's maximum age appear only in the debug API. All of these vehicles
stay in the observation log. GTFS-RT VehiclePositions and TripUpdates contain matched vehicles
only.

Initial frontend: nationwide stops and routes, current vehicles, scheduled and realtime
departures, vehicle details, alerts, stale-data state, and a source/confidence indicator in debug
views. Later: dynamic platforms and posts, circulations and vehicle forecasts, historical replay,
compositions, disagreement diagnostics, nearby grouped departures, quality metrics.

Use viewport-based queries. Polling every few seconds is acceptable; WebSockets are not an early
milestone.

---

# 31. Observability

## Technical metrics

Source download success, parse time, connector response time, source age, core-loop lag, load
duration, active instance count, database write latency, API latency, GTFS-RT generation time.

## Data-quality metrics

Inference outcome rates per source (exact, inferred, ambiguous, unmatched), date-ambiguity rate,
rejected jumps and regressions, suspect bindings, source conflicts, position rejection rate,
frozen positions, stale evidence, platform mapping failures, delay disagreement (source versus
own), prediction error by lead time, circulation forecast hit rate, feed entity counts, alert
mapping failures.

## Source health

```text
healthy | degraded | stale | invalid | disabled | using_last_known_good
```

## Realtime instance state

```text
fresh | stale | unmatched | ambiguous | suspect | suppressed_by_better_source
```

---

# 32. Testing strategy

## Unit tests

- fact scorers and the inference decision rule;
- operating-date inference (past midnight, `24:xx+`, waiting before midnight, DST, rollover);
- delay semantics → intervals;
- interval propagation and the timeline engine;
- progress gating: A → B → A both variants, out-and-back roads, naive source reports, loops;
- lifecycle: pre-trip empty runs past later stops, open departure at the origin, layover after
  the last call, off-route hold and `off_route` with rejoin;
- every quirk-ledger entry of every dossier, as a test named after its ID;
- rail source handover: a source entering mid-run, leaving at its coverage edge, and silence
  inside its coverage;
- arbitration and monotone repair;
- circulation edge learning.

Scenario tables with small synthetic timetables are the main form.

## Static tests

JrUtil golden conversion tests (JDF, CZPTT, operational points, posts, zones, overlays). Oběhy:
release verification, contract-to-DDL generation, load/activate/rollback on tiny fixture
packages, failed-load cleanup.

## Replay tests

Recorded payloads replayed deterministically against a fixed release, for connector parsing,
inference, arbitration, alert mapping, arrival inference and output stability. Replay output is
golden-tested on the pinned corpora (section 18.4): `obehy-rt compare`'s exact output stream of
each corpus journey (`tests/golden/corpus-stream/`) and of a few real windows
(`tests/realtime/compare/`) is pinned, and a deliberate change of behaviour rewrites the
streams it moves in the same change.

## Invariants

```text
One observation resolves to at most one instance.
One instance emits at most one vehicle position per feed.
Every exported realtime trip ID exists in the active release of its feed.
Every assigned platform ID exists in the active release.
Every passenger stop_time references a passenger location.
Operational points never leak into passenger stop_times or TripUpdates.
Progress of an instance is monotonic in emitted output.
Every realtime row and output names its release_id; outputs never mix releases.
An instance's service date never changes after binding.
History rows never reference static.*.
```

Real-data checks run on bounded subsets; full national builds are not a test tool.

---

# 33. Roadmap

## Done or obsolete

- National JDF and CZPTT compilation, PID + IDS JMK overlays, typed serving package (bundle v3,
  serving schema 5.0), `obehy build` with atomic release publication.
- Release mirror without `fetch` (`obehy db migrate`, `obehy release load|activate|status`).
- The recorder and replay (archive → episodes → trips of a release; now `obehy-rt record`
  and `obehy-rt replay`), with the DÚK, SŽ and Arriva Express dossiers.
- The realtime worker in Rust (`obehy-rt`, `docs/RUST_PORT.md`), replacing the Python worker
  with identical output.
- The provisional `v0` identity phase and the identity-registry service are dropped; identity is
  section 6.

## Milestone S — Static release acceptance

One complete live release built by the GitHub Actions pipeline, published, and accepted (package
validation, GTFS validator, MOTIS import sanity check). This is the single permitted full run.

## Milestone C1 — Mirror and API foundation

PostgreSQL schemas, generated static DDL, `obehy release fetch|load|activate`, derived helpers,
rollback; static stops, departures and trips in the API; per-feed GTFS downloads.

Exit: fixture packages load, activate and roll back; a failed load leaves nothing attached; the
real CZPTT package loads in a bounded check.

## Milestone R1 — Realtime core

Recorder, raw archive, replay and evaluate; observation model and core loop; inference engine
with exact and inferred paths and date inference; rail runs; timeline engine with progress
integrity; arbitration; per-feed GTFS-RT emitters; debug endpoints.

Exit: the first slice (DÚK buses with history) meets the acceptance list in
`docs/R1_SLICE.md`: all scenario tables pass and replay is byte-deterministic.

## Milestone R2 — DÚK and SŽ

DÚK buses and trains, SŽ positions, operational-point events and platforms; one train fused from
DÚK and SŽ with provenance.

Exit: replays of recorded days pass the GTFS-RT validator against the matching static feed;
every emitted ID exists; inference rates and accuracy per source are reported.

## Milestone R3 — PID

Golemio APIs and GTFS-RT alerts; PID trains on CZPTT runs.

Exit: PID and DÚK coexist without duplicate positions per instance; alerts keep their scope.

## Milestone R4 — Long tail and own delay

Arriva Express with inferred matching and own GPS delay; the travel-time provider interface with
segment eligibility (no provider yet); DPKV-style untimed sources.

Exit: inference and ambiguity rates are reported; own delay versus source delay is measured per
source, and policy prefers own delay only where it wins.

## Milestone R5 — Circulations

Nightly circulation build, successor graph, forecast assignments, knock-on delays, expected
vehicles in the API.

Exit: on a held-out week, forecast hit rate is reported and next-trip delay error improves over
propagation without circulations.

## Later milestones

- MOTIS route-shapes companion as a static build stage (gives section 21 real paths through the
  release);
- history archive, punctuality and trip replay;
- vehicle registry and attributes;
- train compositions;
- external travel-time providers for whitelisted coach lines;
- public frontend and managed MOTIS (blue-green loading, health checks, activation and rollback
  always naming the same release as GTFS, mappings and realtime);
- additional regions and providers. Each new source requires configuration, licence metadata, a
  dossier, a connector manifest, fixtures and a conformance report (download, parsing, licence,
  inference rate, freshness, duplicates, vehicle identity stability, static/realtime
  compatibility).

---

# 34. Next implementation tickets

Done: recorder and dossiers, serving schema 5, database foundation, `release load|activate
--rollback`, replay over Parquet. Next:

The first slice is DÚK buses with history; its types, time table, DDL, manifests and acceptance
are fixed in `docs/R1_SLICE.md`.

1. The time module (section 19.3; now `obehy-core` `time`) with its scenario table.
2. The model (now `obehy-core` `model`), the test timetable builder, the layering contract in
   CI (now the crate dependency test).
3. Release index from `active.*` in PostgreSQL; replay reads a non-retained release from its
   serving Parquet (`obehy-rt replay --from-files`).
4. `core.step` with keyed binding, operating-date and time-window scorers, explanations.
5. Timeline engine: intervals, delay semantics, propagation, lifecycle and off-route (section
   20.7), progress integrity, conflicts, predictions, arbitration, monotone repair.
6. Emitters and the `rt` and `history` migrations: per-feed GTFS-RT, state rows, journey
   snapshots and actual events, `release_id` on every row.
7. DÚK connector manifest, worker with poll scheduler and warm replay; the slice acceptance.
   `resolve.py` and `episodes.py` are retired.
8. DÚK trains and SŽ connectors, rail fusion (section 20.6): the R2 slice.
9. `release fetch`; project API with realtime departures and vehicles.
10. PID: Golemio APIs and GTFS-RT alerts.
11. Arriva Express: keyless inference, own GPS delay, travel-time provider interface.
12. Circulation learning v1 (vehicle days, `circulation_edge`, `tour_id`).
13. Frontend in `web/` with per-release PMTiles.

The first end-to-end success is:

```text
one DÚK bus (R1), then one DÚK/SŽ train (R2)
 -> resolved against the active release of their feeds
 -> per-call actuals and predictions with explained evidence
 -> emitted in valid per-feed GTFS-RT and the project API
```

After that, adding regions and providers is controlled repetition rather than architecture
discovery.

---

# 35. Example realtime debugging output

```json
{
  "instance": "czptt:run:6608/2026-10-05",
  "inference": {
    "method": "trip_key",
    "facts": [
      {"fact": "TripKey", "namespace": "train_number", "value": "6608", "effect": "candidates=1"},
      {"fact": "OperatingDate", "inferred": "2026-10-05", "rejected": ["2026-10-04"]}
    ]
  },
  "selected": {
    "position": {
      "source": "duk", "observed_at": "2026-10-05T17:31:04+02:00",
      "reason": "freshest eligible path-consistent position", "confidence": 0.96
    },
    "call:Ústí nad Labem hl.n.:departure": {
      "interval": ["17:42:00", "17:42:59"], "estimate": "17:42:30",
      "status": "bounded", "method": "propagation from SŽ passage at Ústí n.L.-Střekov",
      "confidence": 0.88
    },
    "platform": {
      "source": "sz", "boarding_point_id": "czptt:stop:CZ:<SR70>:platform:3",
      "reason": "fresh infrastructure assignment", "confidence": 0.99
    }
  },
  "suppressed": [
    {"source": "duk", "capability": "delay", "reason": "coarse non-negative whole-minute value"},
    {"source": "duk", "capability": "trip_progress", "reason": "regressive: last stop behind accepted progress"}
  ]
}
```

---

# 36. Decisions intentionally deferred

- WebSockets versus polling;
- human input (sightings, corrections, a stop-coordinate or post-fixing portal): none for now;
  the app is read-only, and any future portal would produce reviewed files like other curated
  data;
- scaling beyond one realtime process;
- the permanent high-resolution position retention period;
- exact source priorities and inference thresholds before replay benchmarking;
- whether operational sidecars are publicly downloadable;
- whether compositions are projected into experimental GTFS-RT fields;
- which external travel-time provider, if any, is worth its cost;
- the release transport beyond GitHub Releases if size or retention requires it.

These are decided when the relevant milestone produces real evidence.

---

# 37. Definition of project success

- national source ID churn does not break public stop, route or rail IDs;
- regional static feeds improve national data without duplicating or truncating journeys;
- exact posts and platforms are preserved where known;
- realtime from several providers coexists without silent corruption;
- poor sources (no trip IDs, no dates, untimed GPS) still produce correct, explained matches or
  are visibly quarantined;
- trip progress never jumps, and delays never sawtooth on loops or out-and-back routes;
- own GPS-derived delays replace coarse provider delays wherever they measurably win;
- non-passenger railway points improve predictions without appearing as public stops;
- learned circulations forecast vehicles and knock-on delays measurably;
- alerts retain correct geographic and sequence scope;
- the frontend remains backend-source agnostic;
- historical events can be replayed and explained;
- adding another provider is mostly a connector, manifest, dossier and fixture task;
- the system stays operable on one community-hosted application server, with builds on GitHub
  Actions.

Build in usable vertical slices: prove the mirror, then one exact-key source end to end, then rail
fusion, then the long tail, then circulations. Then expand coverage.
