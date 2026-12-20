# Trip links and runs

A **run** is the trips one rides through without getting off: a train path's parts, or a bus
that goes on in seat as another line (001398 → 360 at Altenberg). The API shows it as one trip,
and the realtime worker follows it as one journey. Both build it from the same links, by the
same rule.

## Links (`static.trip_link`, migration 0034)

A link says that a trip may go on as another trip. One row per pair of trips:

| Column | Meaning |
|---|---|
| `from_trip_id`, `to_trip_id` | The trip and the trip it goes on as. |
| `kind` | `in_seat`: passengers stay aboard, so the trips are one run. `vehicle` (reserved): the same vehicle goes on but passengers change (a block or circulation). It is never a run. |
| `source` | Where the link comes from: `transfer` (an in-seat transfer, GTFS type 4), `run` (a later part of the same CZPTT path), later `learned`. |
| `rank` | Of the linked trips running on a day, the lowest rank is the one the trip goes on as. Transfers rank 0; a path's later part ranks by how many parts later it is (1 for the next one). |

`release.load` derives the links per load (`load._derive`). The worker's Parquet source
(`obehy-rt/src/index/serving.rs`) derives the same rows from `transfer` and `trip`. Where both
sources give a pair, the lower rank is kept.

## The rule (`Index::chain`, `api/sql/trip_chain.sql`)

To find the run of a trip on a date:

1. **Walk the links.** From the trip, follow its in-seat links forwards and backwards. Each step
   goes to the trip of the lowest rank (then the lowest trip ID) among the linked trips that run
   that day and are not in the run yet. Stop after at most 16 steps each way.
2. **Check for ties.** If any trip of the run has two in-seat links of its lowest rank to trips
   running that day, in either direction, which trip it goes on as is unknown. The run is then
   ambiguous:
   - the API shows the trip alone;
   - the worker binds a road trip alone;
   - the worker does not bind a rail trip at all (`ambiguous`), as before. On a train path this
     usually means two versions of one part run that day.

## Identity in the worker

One rule for every run (`runs.rs`), a train path, a train going on as another path, or a bus
going on as another line:

- **Instance key:** the first part's identity. For a train that is its path (`czptt:pa`).
  Otherwise it is the part's key in the policy's journey namespaces (`[journey] namespaces`,
  `Index::journey_key`), and failing that the key the run was found by. So whichever part a
  source names, the run is one instance, and after a new release it is found again by that key
  (`core::resolve`). A train path's run is keyed as before.
- **Public journeys:** each part is the journey of its own key: a train's number, else its key
  in those namespaces. A part without one is the run's journey. Consecutive parts of one key
  are one journey, and different journeys follow each other `continues_as`. History keeps every
  train number and line trip under its own key, as before.
- **Junction calls:** consecutive parts of one train path share the junction call (one sequence
  number across the path), so it is merged. Parts of different paths, or of none, keep their
  own calls where they meet, so every call keeps its part's stop sequence. GTFS-RT
  TripUpdates and the API's per-part slices (`rt.trip_current`) match on that sequence.
- **Vehicles:** a run keyed by a path is a train, one vehicle under the train's own ID
  (`train:<number>`, `runs::run_is_vehicle`). Any other run's vehicle is the one its sources
  report, the same over all its parts. Which vehicles stand for a journey follows one rule
  (`publish::represent::standing`).
- **Run trip ID:** `run:<PA>:<parts>` for one path, as before; otherwise
  `run:<trip>+<trip>…`.

**Keyless sources.** A candidate trip of a run is scored as itself but known by the run's key
(`runs::journey_of`). It is bound as the run (`core::onto_run`).

## Loading

The index loader reads a loaded trip's links (`Rows::links`). The trips those links reach are
named, and those running on a loaded date load too, together with their own links, so a run
loads as far as its links go. It also reads the journey-namespace keys of linked trips
(`Rows::trip_keys`). A sweep keeps every trip that in-seat links reach from a kept trip.

## Later: learned links

Links learned from realtime (a vehicle seen running one trip and then the next) go into the
same table, with `source = learned`. Their rank must be above every published link, so a
published link always wins. A learned link of kind `vehicle` describes a circulation (oběh)
and is never shown or followed as an in-seat run. Nothing else needs to change: both readers
already take any source and leave out a kind they don't know.
