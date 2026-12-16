# R1 slice: what is fixed before the first realtime code

The decisions every realtime module or stored row depends on, settled before ticket 1
(`BASE_PLAN.md` section 34). Architecture and reasons stay in `BASE_PLAN.md`; this file is the
concrete contract for the first slice and is updated when the slice changes it.

**Scope.** DÚK buses only: the `jdf` feed, keyed by CIS line + trip number. DÚK trains and SŽ
fusion are the R2 slice. The slice writes history, so the history schema is proven by replay
before live rows accumulate. The worker has no checkpoint format: it restarts by warm replay.

Everything else (API, web, lookups, keyless inference, circulations, compositions, `ref`) is
designed when its milestone starts; `ARCHITECTURE.md` already fixes its boundaries.

## 1. Core types (`realtime/model.py`)

Frozen, slotted dataclasses. Facts are a closed union; each observation stores the version of
the fact schema it was decoded with.

```text
Observation   source, channel, feed, received_at: Instant, observed_at: Instant | None,
              raw_ref (sha256, index line), decoder_version, facts: tuple[Fact, ...]
Fact          VehicleKey(source_vehicle_id) | TripKey(namespace, key)
              | Position(lat, lon, bearing?) | Delay(seconds, reference: arrival|departure|unknown)
              | SourceState(code)
JourneyKey    feed, namespace, key, service_date          public and history identity
Binding       vehicle_key → JourneyKey, method, bound_at; service_date fixed once
Instance      JourneyKey, release_id, trip_id, mode, lifecycle, flags {off_route, stale, lost},
              progress (last call visit, fraction), timeline (per call: recorded arrival and
              departure intervals, passed times (realtime only), estimate, status, source_class)
VehicleState  vehicle_key, binding?, last observation, position?,
              state: running | positioning | layover | unmatched | not_in_service
Effect        EmitTripUpdate | EmitPosition | WriteEvent | SnapshotJourney | LogUnmatched | …
```

- `core.step(state, observation, ctx) -> (state, effects)` is the only entry. `ctx` is the
  release index, the policy and the clock. Effects are data; the worker and replay execute them.
- A new fact type is additive. A changed meaning bumps `fact_schema_version`; stored rows are
  re-decoded from raw inside the archive window.

## 2. Time scenario table

Written as tests before `realtime/times.py`; the module is whatever makes them pass. `ST(d, t)`
is a `ServiceTime`: wall-clock time `t` (may exceed 24:00) of service date `d`, as written by
JrUtil (`BASE_PLAN.md` 19.3). Values were checked with `zoneinfo`.

| # | Case | Input | Expected |
|---|---|---|---|
| T1 | `24:xx` time | `ST(10-08, 24:30)` | 2026-10-08T22:30Z |
| T2 | night trip belongs to yesterday | 00:20 local on 10-09, key of the 23:50 trip of 10-08 | binding service date 10-08 |
| T3 | waiting for tomorrow | 23:55 local on 10-08, key of a 00:05 trip running only on 10-09 | service date 10-09, `pre_trip` |
| T4 | rollover of a running trip | keyed binding at 23:58, observations after 00:00 | service date unchanged |
| T5 | yesterday's key in the morning (DUK-Q4) | 06:00 on 10-09, key of a 22:00 trip of 10-08 not running on 10-09 | `not_in_service`; the old journey is not extended |
| T6 | spring forward | `ST(03-29, 01:30)`, `ST(03-29, 02:30)` (skipped), `ST(03-29, 05:00)` | 00:30Z, 01:30Z (read as 03:30 CEST; accepted), 03:00Z |
| T7 | fall back | `ST(10-25, 02:30)` (repeated), `ST(10-25, 05:00)` | 00:30Z (first occurrence), 04:00Z |
| T8 | source local time in the repeated hour | bare `02:30` on 10-25, received 00:31Z / 01:31Z | 00:30Z / 01:30Z (the reading closest to `received_at`) |
| T9 | source local time in the missing hour | bare `02:30` on 03-29, received 00:31Z | rejected; the observation is untimed |
| T10 | DUK-Q1: the local offset applied twice | `12:00:00+02:00` in summer, `10:00:00+01:00` in winter, activity 08:00:10Z | 08:00Z both; a time not one offset ahead of its activity time is read as labelled |
| T11 | ARRIVA-Q1: local time labelled UTC | `10:00:00+00:00` in summer | 08:00Z |
| T12 | SZ-Q2: bare `HH:mm` across midnight | `23:59`, received 00:01 local | 23:59 local of the previous day |
| T13 | a vehicle day across midnight | journeys 22:00–23:30 and 00:15–01:00 | one vehicle day dated by its first journey; split at gaps over 3 h |
| T14 | trip spanning the fall-back change | `ST(10-25, 01:00)` → `ST(10-25, 04:00)` | 23:00Z → 03:00Z: 4 h of real time, not 3 |
| T15 | clock lags the DST switch | correctly labelled DÚK bus still sends `+02:00` on 10-25 after 01:00Z, 1 h off `received_at` | beyond `max_clock_skew`: time dropped, observation untimed |

Rules the table implies:

- Schedule `ServiceTime` → `Instant` reads wall clock: repeated hour → first occurrence,
  skipped hour → pre-change offset. DST nights are allowed to be somewhat wrong; no further
  special cases.
- Arithmetic is on UTC instants only: Python adds a `timedelta` to an aware non-UTC datetime in
  wall-clock time, which silently breaks durations across the change.
- Source local times that do not exist are rejected; source times beyond `max_clock_skew` from
  `received_at` are dropped. No offset guessing.
- The SQL helper `obehy_instant(service_date, seconds)` and `times.py` share the definition; a
  DB test checks that they agree on T1, T6, T7 and T14.
- `serving-v5.json` still describes times as "seconds after noon minus 12 h"; that contract
  text is corrected to wall-clock in JrUtil (the data already is).

## 3. Database (`0004_rt.sql`, `0005_history.sql`)

```text
rt.observation              received_at, source, channel, feed, raw_sha, raw_line,
                            decoder_version, fact_schema_version, facts jsonb, result jsonb,
                            release_id; daily partitions by received_at, dropped after the
                            policy window
rt.vehicle_state_current    one row per (feed, vehicle_key), upserted each emit tick, with the
                            vehicle_id it is and how it was bound; UNLOGGED
rt.trip_state_current       one row per journey of service dates today ± 1; the public per-call
                            model and the sources its realtime came from as jsonb; UNLOGGED
rt.trip_part_current        per journey, the feed trips it publishes and their slice of its
                            calls (a rail run's parts; a road trip is its own); UNLOGGED
rt.source_health            source, channel, minute, polls, errors, rows, lag
rt.alert                    source, alert_id; channel, cause, effect, severity, periods, texts,
                            entities as named, first/last seen, changed_at, withdrawn_at
rt.lookup_request           what the API was asked to look up (a trip's composition from a
                            call), pending or answered, one outcome per lookup
rt.lookup_fetch             every upstream request a lookup sent, its raw answer and outcome
rt.detail_cache             the last answer per (source, lookup, cache key), until it expires
rt.composition              a source's answer about a journey's formation, from a call until a
                            later answer closes it; its units in rt.composition_unit
rt.vehicle_attribute_observed  per source vehicle and attribute: value, first and last seen
rt.vehicle_pairing          reports of two sources seen side by side on one journey
rt.vehicle_profile          per vehicle: the resolved attributes and their statements; UNLOGGED

history.derivation          id, core_version, policy_version, release_id
history.journey             PK (feed, key_namespace, key, service_date); journey_id (a
                            sequence, unique with service_date), first_bound_at,
                            latest_revision; daily partitions by service_date (every table)
history.term                term_id, value: the strings below stored once (0020)
history.journey_schedule    journey, revision; release_id, trip_id, route and headsign text,
                            derivation_id
history.journey_call        journey_id, revision, ordinal; location_term, visit_n,
                            passenger_service, scheduled_arrival, scheduled_departure
                            (ServiceTime seconds), name_term; as text: history.named_call
history.actual_stop_event   journey_id, location_term, visit_n, event_type (enum); revision,
                            event_time, interval_lo, interval_hi, method_term, source_term,
                            orphaned, derivation_id; as text: history.named_stop_event
history.vehicle_assignment  feed, vehicle_key, journey, valid_from, valid_to, method,
                            derivation_id
history.journey_cancellation  journey, source; first_seen, last_seen, restored_at,
                            derivation_id
history.vehicle_chains(day) vehicle days, cut live from vehicle_assignment (its vehicle_id:
                            the vehicle the worker resolved the report as); not stored
```

- Journey key columns are repeated in every table except the two large ones, which use
  `journey_id` and `history.term` (0020: about half the size); `history.named_call` and
  `history.named_stop_event` read them as before.
- Replay rewrites a day by deleting and re-inserting `(service_date, derivation_id)`.
- `tour_id` and `tour_match_share` are reserved now and filled in R5 (`BASE_PLAN.md` section
  22), so the history schema needs no migration then.

## 4. Connector manifest and policy

Each connector has `realtime/sources/<source>.toml`; the recorder's single `sources.toml` is
split into these.

```toml
source = "duk"
manifest_version = 1
title = "DÚK vehicle positions (Ústecký kraj)"   # the public feed list (obehy release feed-list)
covers = "DÚK regional buses and trains, …"      # names the source by these, and lists the
                                                 # GTFS-RT files its channels feed live

[[channel]]
name = "vehicles"
poll = { kind = "interval", seconds = 15 }
backoff = { initial_s = 15, max_s = 300 }
timeout_s = 20
request = { method = "GET", url = "https://tabule.portabo.cz/api/v1-tabule/cis/GetTraffic/0" }
feeds = ["jdf", "czptt"]            # decode routes each observation to exactly one feed
# live_feeds = ["jdf"]              # optional: feeds the worker processes live (default: all);
                                    # replay decodes every feed, so a new source is checked first
# trip_key_feed = "czptt"           # optional, one of `feeds`: an observation whose trip key
                                    # this feed's static data holds goes there, not to the
                                    # decoder's feed; one without a trip key follows its vehicle
                                    # (IDSJMK-Q1: GTFS-RT does not say which trips are trains)
capabilities = ["vehicle_key", "trip_key", "position", "delay", "source_state"]

[channel.semantics]
# How the core reads the facts where sources differ (`SourceSemantics`); absent means false,
# and any other key is an error: what a connector produces (its keys, its delay's reference)
# is in its decoder, not restated here.
pre_trip_delay_is_elapsed = true    # DUK-Q14
pre_trip_after_end_is_stale = true  # DUK-Q15

# [[lookup]] sections arrive with the first lookup connector (R2 or later).
```

`src/obehy/data/realtime/policy-v1.toml`:

| Section | Values |
|---|---|
| `[time]` | date window `pre(mode)` and `max_delay(mode)`; vehicle-day gap 3 h; `max_clock_skew` (proposed 20 min) |
| `[lifecycle]` | stale and lost after N s (by mode); trigger radius and margin; how long a finished trip stays published; forget after |
| `[progress]` | the progress model of section 9 (geometry trust, speed, lateness change, beam, commit lag, off-route hold) |
| `[prediction]` | propagation (BASE_PLAN.md 20.5): dwell recovery, early departure limit, observed dwell credit, early fade; hop running times `runtime_decay_s`, `runtime_prior_weight`, `runtime_ratio_max`, `publish_deadband_s`, `floor_fresh_s` (v11) |
| `[delay]` | discard floor −30 min (DUK-Q6) |
| `[warm_replay]` | mode = "vehicles", max_hours = 6 (v6; was hours = 4) |
| `[retention]` | observation_hours = 6 (v20; hourly partitions dropped by `obehy jobs hourly`; 8 in v13–v19, 1 day in v12), raw_days = { default = 1, "sz-tabule" = 14 } (v14; raw archive days per source, a channel's own `raw_days` in its manifest first; 14 for all in v9–v13), history_days = 14 (v20; with the compositions of those days; 21 in v13–v19), both dropped by `obehy jobs nightly` |
| `[guard]` | free_gb = 6, min_raw_days = 3, min_history_days = 7 (v13): `obehy jobs hourly` deletes the oldest raw, then history days below the free space; release loads keep it |

The file carries `policy_version`, which goes into `derivation`. Code holds no defaults for
policy values: a missing key is a load error.

## 5. Restart by warm replay

On start the worker loads the release index, then runs the core over stored observations of
the last `warm_replay.max_hours` with the replay clock (housekeeping ticks on round multiples of the
emit tick, as in `obehy rt replay`), discarding effects except the final state rows. The replay
runs on a thread that reads ahead of the core on its own connection. Channels are polled and
archived from the start; their observations wait in a backlog that runs with the writer attached
once the replay is done, so a restart leaves no gap in the archive or `rt.observation`. There is
no checkpoint file and no second serialization format; the replay path is exercised on every
restart.

With `warm_replay.mode = "vehicles"` (policy v6) only what the live state depends on is read.
Each stored observation carries its vehicle and `state_since`: the reception time from which
the vehicle's state depends on its observations (the start of its binding, or of its keyless
episode, which inference reads whole; otherwise the observation itself). A vehicle is live when
its last observation is younger than `lifecycle.forget_after_s` plus the clock skew; the replay
reads each live vehicle's observations from its `state_since`, and every observation of the
journeys live vehicles and recent station boards are on, so a journey is rebuilt from its first
observation whichever vehicle or source made it (a cancellation, stated without a vehicle, is
read like a board row). The guarantee: every live vehicle and every
journey it is bound to continue exactly as in an uninterrupted run. A journey no live vehicle is
on (finished before the restart) is not restored; its events are already in history. Warm-up
then grows with the vehicles running, not with hours of history. `mode = "window"` reads
everything, as before v6.

A binding made before the window starts is re-made from its key inside the window, and the
date rule (section 19.3: date chosen once from the admissible window) gives the same service date
because it depends on the schedule and the observation time only.

## 6. Acceptance (milestone R1 exit)

Pinned corpus: DÚK 2026-10-05/06 (the 25 h capture) against release
`20261006T194555Z-06c0829d89aa`. 2026-10-25 (DST fall-back) joins it once recorded, so the
recorder must run that day.

1. All T-table and DUK-Q scenario tests pass.
2. Replay is byte-identical across two runs: GTFS-RT snapshots at fixed ticks and a history
   dump.
3. Every emitted `trip_id` exists in the release; the GTFS-RT validator is clean on sampled
   ticks.
4. The keyed match rate is at least the current `obehy rt replay` resolve rate for the same
   buses; every unmatched vehicle carries a reason code.
5. Progress is monotonic per journey, and no journey's service date changes after binding.
6. Warm restart: stopping the worker mid-corpus and warm-replaying gives output equal to the
   uninterrupted run from the first tick after the window is caught up.
7. History rebuild: `replay --write-history` twice for one day gives the same rows; a mid-day
   release switch creates revision 2 with events re-attached or `orphaned`.

`resolve.py` and `episodes.py` are retired when item 4 passes.

## 7. Fixtures

- **Scenario tests, no database.** A small builder constructs the in-memory release index
  directly, for example
  `timetable().trip("582492:143", days=…, calls=[("A", "23:50"), ("B", "24:20")])`. The core
  never needs PostgreSQL in unit tests.
- **Index tests (`tests/db`).** The same builder fixture is loaded through the real loader; the
  test asserts that the index built from `active.*` equals the builder's index.
- **Pinned corpora.** Raw archive day directories plus `corpus.toml` (release id, sources, days,
  reason), stored outside git under `artifact_root/pinned/`. A digest file of the expected
  outputs is in git under `tests/golden/`, so golden checks need only the local corpus.
- **Quirk tests** are named after the quirk ID (`test_duk_q6_…`) and use the builder plus a
  hand-written payload snippet.

## 8. Oběh identity

Tours are plans keyed by trip keys; a vehicle is never part of a tour. A vehicle can run a
different oběh every day, and a mid-day swap changes only the live binding.

- `tour_id` is opaque and stable:
  - a roster or `block_key` tour keeps its own name: `roster:<dataset>:<name>`,
    `block:<key>`;
  - a learned chain is `learned:<feed>:<day_class>:<first journey key>`, renewed when the chain's
    first journey changes (for example at a timetable change).
- Each vehicle day (`history.vehicle_chains`) is matched to a tour with `tour_match_share`, the
  share of the day's journeys that follow the tour. "Which vehicle ran oběh X each day" is then
  one query.

## 9. Progress model (`timeline/progress.py`, `commit.py`, `plan.py`)

`plan.py` lays the timetable on the path once per trip and date (trigger points, timetable
windows); `progress.py` extends the hypotheses with each fix; `commit.py` commits the crossings
they agree on.

The design is `BASE_PLAN.md` section 20.4: map matching over the trip's own path, decoded online
with a small beam of hypotheses; events committed when all surviving hypotheses agree. This
section fixes the concrete shape.

**Per journey state** (`Instance.track`):

```text
Hypothesis   along_m, at (last fix placed on the path), lateness_s, log_p, off_path_since,
             history since the commit point: ((along_m, at), ...)
Track        hypotheses (≤ beam), committed_m (frontier), unmatched_since, crossed_at, seen_at (newest
             fix time used; a fix no newer is skipped and does not keep the journey fresh)
```

**Per fix**, for a running journey with a timed position newer than the last one used:

1. Candidates: one projection per path segment with lateral ≤ `reach_sigmas × σ`, where
   `σ = √(gps_sigma² + σ_geom²)` and `σ_geom` is `shape_sigma` on a real shape and
   `min(chord_max, max(chord_min, chord_k × length))` on a stop-to-stop chord.
2. Emission: `−½(lateral/σ)² − ln σ`, plus `−½(Δθ/bearing_sigma)²` when the fix has a bearing.
3. Transition from each hypothesis to each candidate: impossible if `b < a − jitter` or if
   `b − a − jitter` exceeds `max_speed(mode) × Δt`; otherwise `−½(ΔL/σ_L)²` with `ΔL` the
   change of lateness and `σ_L = base + rate × Δt`, using the `loss` parameters when time is
   lost and the `gain` ones when it is gained. Lateness is measured against the timetable
   window of the place (BASE_PLAN.md section 20.4): 0 inside a call's dwell, never early while
   waiting at the origin. On a real shape, from a hypothesis the last fix placed on the path, a
   move shorter than the fixes' distance `d` apart by more than `move_slack_m` also costs
   `−½(shortfall/move_sigma_m)²`.
4. Off path: every hypothesis also holds at `off_path_log_p` (`off_path_since` set). On a real
   shape it advances by `d` (between two fixes of one source), never into the next call's
   arrival trigger and never closer to the next call than the fix's straight-line distance to
   it; coming back onto the path it may step back by `reckon_slack` of what it advanced. On a
   stop-to-stop chord it stays, and the lateness comes from the leg estimate (the fix's share of
   distance to the last call left and the next). A held place never enters the history: a
   trigger it passes is committed once a fix on the path brackets it.
5. Every candidate keeps its best predecessor (Viterbi); the beam keeps the `beam` most likely,
   dropping any more than `prune` below the best. The most likely hypothesis holding off path
   for `off_route_hold_s` makes the journey `off_route`; a first fix with no candidate at all
   is unmatched.
6. Commit: every trigger with distance ≤ the smallest `along_m` of the hypotheses within
   `agree_within` of the best, bracketed by the same two fixes in all of them, is committed;
   the crossing time is interpolated between the fixes by timetable time; hypotheses below
   `agree_within` that are behind the new commit point are dropped and histories are cut at
   it. A decision open longer than `max_commit_lag_s` commits the best hypothesis and
   drops the rest.

The live position (`Instance.progress`, estimates, GTFS-RT) is the most likely hypothesis.

**Policy** (`[progress]` in `policy-v1.toml`, replacing the off-route base/k/cap, reach window
and backtrack tolerance): `gps_sigma_m`, `shape_sigma_m`, `chord_min_sigma_m`, `chord_k`,
`chord_max_sigma_m`, `reach_sigmas`, `bearing_sigma_deg`, `jitter_m`, `off_path_log_p`,
`max_speed_mps` (by mode), `agree_within`,
`loss_sigma_base_s`, `loss_sigma_rate`, `gain_sigma_base_s`, `gain_sigma_rate`,
`start_lateness_sigma_s`, `beam`, `prune`, `max_commit_lag_s`, `max_event_interval_s` (a crossing
bracketed by fixes further apart is not observed: realtime gets its time interpolated between
those fixes, status `inferred`), `max_inferred_spread_s` (history still records it, as an
`inferred` event, when the lateness at the two fixes differs by at most this),
`max_extrapolate_s` (the origin's departure before the first fix and the terminus arrival
after the last, inferred within this much timetable time), `off_route_hold_s`,
`move_sigma_m`, `move_slack_m`, `reckon_slack`.

**Reception gaps in realtime.** Predictions use the lateness the tracker measures from GPS
(BASE_PLAN.md section 21.1), else the source's delay. Through a gap the last lateness holds; the
vehicle is never assumed back on time. A journey without observations is `stale` after
`stale_after_s` (its vehicle position is withdrawn, another claimant may lead) and `lost` after
`predict_without_data_s` (its predictions are withdrawn: the trip update keeps the calls made and
marks every call ahead `NO_DATA` until the journey is forgotten); both are per mode, longer for
rail, and count on the reception clock from the last observation bringing a new fix, so a vehicle
clock offset does not matter and a GPS time frozen while payloads keep coming is a gap. A
finished journey keeps its trip update, the calls made and no vehicle, for `publish_finished_s`
after its last call: a trip leaving the feed would be reverted to the timetable by consumers,
the calls already made included. A cancelled journey (`BASE_PLAN.md` section 20.7) is
`CANCELED`, one trip update per published part without calls or vehicle, until it is forgotten.

**Running time ahead (road vehicles).** Each call ahead also gets the time its hop (the two
consecutive passenger calls into it) takes now beyond the timetable's: the recency-weighted
ratio of every journey's recent arrival-to-arrival time over the same two stops
(`timeline/runtimes.py`, kept per feed in `FeedState.hops`), shrunk toward the timetable. A
call not yet reached is never predicted before the emit tick while the last fix is at most
`floor_fresh_s` old: PID fixes are about half a minute old when published, and a time before
now says the vehicle is there when it is not. A trip not yet
departed is never shown early, and a published prediction moves only by `publish_deadband_s`
or more. Rail runs
keep both as before: few trains share a hop, and SŽ positions are minutes apart (a train not
seen at a station yet may well be there; floored at now, trains two and three stations ahead
were 7-11 s worse on the 2026-10-12 peak).

**Scenario suite** (`tests/unit/realtime/test_progress.py`), one test each:

| Case | Expectation |
|---|---|
| straight run | events in order, finished at the last call |
| *závlek* out and back | every call of the branch in visit order |
| *závlek* with no reception inside it | branch committed only after the gap, in order |
| loop A → B → A | events attach to the right visit |
| stop passed on the way out, served on the way back | no event on the first pass |
| first fix inside a *závlek* (restart) | resolved by the following fixes |
| bus 10 min early from the start, and one losing 15 min | both followed; never rejected for lateness |
| reception gap of 20 min on a plain road, as late before as after | progress resumes; passed calls get `inferred` history events and realtime times |
| reception gap the lateness changes across | passed calls get no history event, but an `inferred` realtime time |
| first seen 2 min past the origin; lost 1 min before the terminus | departure and arrival inferred (not 10 min away) |
| a stop place served at three distant posts in a row | each visit placed at its post; waiting at the first is on time |
| a layover split into two calls at one post | standing there is the second visit; later stops not predicted late |
| reception gap while late | predictions keep the last lateness, not the timetable |
| waiting at the origin with a frozen GPS clock, then a loop off the chord (522586:107) | departure shown on time while waiting, late once it leaves; no stop claimed passed early |
| jitter around a stop | no backward move, no duplicate events |
| real detour off the path | off-route after the hold, resumes on rejoining |
| stops 50 m apart | event times in call order |
| chord far from the road (corner cut) | matched within chord trust, no jump ahead |

Real traces as regression fixtures, cut from the pinned corpus (`tests/realtime/traces/`):
`001521:104` on 2026-10-06 (Hora Sv. Kateřiny *závlek*) and `522586:103` on 2026-10-06
(Kryštofovy Hamry *závlek* with poor reception): every call of each branch committed in visit
order with plausible times.
