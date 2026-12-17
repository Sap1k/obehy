import type { Schemas, Trip, TripCall } from "../../api/client";

// A trip's calls as the API sends them: each says whether it is passed, and with
// `include=run` the API merges the run's parts before and after it in (`Trip.run`: in-seat
// transfers, a train path's parts). Here only where the opened trip starts in it, which call
// the rider opened the trip at, and which time a call shows.

/** A call of the whole run: the parts before the trip, its own calls, the parts after it. */
export type RunCall = Schemas["RunCall"];

/** The run's calls: the API's, else (no run asked) the trip's own. */
export function runCalls(trip: Trip): RunCall[] {
  return (
    trip.run?.calls ??
    trip.calls.map((call) => ({ call, continues_as: null, trip_id: trip.trip_id }))
  );
}

/** Where the opened trip starts in the run's calls: its first call, the previous part's last
 * where the two meet (the API's `run.start`). */
export function runStart(trip: Trip): number {
  return trip.run?.start ?? 0;
}

/** The call one boards at: the board row's (`sequence` of the opened trip), else the first at
 * the stop `od` from where the opened trip starts on, not yet passed, else the first at it
 * (earlier parts last). */
export function boardedCall(
  calls: readonly RunCall[],
  tripId: string,
  od: string | undefined,
  sequence: number | undefined,
  start = 0,
): RunCall | undefined {
  if (!od) return undefined;
  const at = (from: readonly RunCall[]) => from.filter((c) => c.call.location_id === od);
  const own = at(calls.slice(start));
  const all = at(calls);
  return (
    all.find((c) => c.trip_id === tripId && c.call.sequence === sequence) ??
    own.find((c) => !c.call.passed) ??
    own[0] ??
    all.find((c) => !c.call.passed) ??
    all[0]
  );
}

/** The time a call shows: its departure, or its arrival at the terminus. */
export function callTimes(call: TripCall): { scheduled: string | null; estimated: string | null } {
  return {
    scheduled: call.scheduled_departure ?? call.scheduled_arrival,
    estimated: call.estimated_departure ?? call.estimated_arrival,
  };
}
