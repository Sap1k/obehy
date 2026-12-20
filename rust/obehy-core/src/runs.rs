//! Runs and their public journeys (docs/R2_SLICE.md section 2, docs/TRIP_LINKS.md). Pure.
//!
//! The core follows a CZPTT path (PA) as one run instance keyed `czptt:pa`; the public and
//! history identity is the train number on its service date. A run whose train number changes
//! is two journeys sharing the call where it changes, linked `continues_as`.
//!
//! Any run of in-seat links is one instance the same way (a bus going on as another line, a
//! train going on as another path): keyed by its first part's identity, its path (PA) for a
//! train, else its public key ([`Index::journey_key`]: the policy's journey namespaces), else
//! by the key it was found by. A part is the public journey of its own key (its train number,
//! else its public key), else of the run's, consecutive parts of one key one journey. A trip
//! linked to none is its own journey and its own part: nothing here applies to it.

use std::sync::Arc;

use sha2::{Digest, Sha256};

use crate::index::{Id, Index, IndexMiss, Trip};
use crate::model::{
    Effect, Instance, JourneyKey, JourneyLinkKind, JourneySpan, LinkJourneys, PartSpan,
    ScheduledCall, SnapshotJourney, visit_numbers,
};
use crate::time::{Date, Instant};

pub const RUN_NAMESPACE: &str = "czptt:pa";
pub const TRAIN_NAMESPACE: &str = "czptt:train_number";
/// A train's vehicle ID: the train its number names.
pub const TRAIN_PREFIX: &str = "train:";

/// The run instance's key on `day`: its first part's identity (its path, else its public key)
/// that has one, else `found` (the key it was found by).
pub fn run_journey(index: &Index, run: &Trip, day: Date, found: &JourneyKey) -> JourneyKey {
    let parts = run.parts.iter();
    first_key(
        index,
        parts.map(|p| (&p.trip_id, p.run_key.as_ref())),
        day,
        found,
    )
}

/// The key of the run a trip found by `found` is part of on `day`, without building the run
/// ([`run_journey`]); `found` for a trip not in a run that day. Not for rail paths.
pub fn journey_of(
    index: &Index,
    trip: &Arc<Trip>,
    day: Date,
    found: &JourneyKey,
) -> Result<JourneyKey, IndexMiss> {
    if !index.links.contains_key(&trip.trip_id) {
        return Ok(found.clone());
    }
    Ok(match index.chain(trip, day)? {
        Some(chain) if chain.len() > 1 => {
            let parts = chain.iter();
            first_key(
                index,
                parts.map(|p| (&p.trip_id, p.run_key.as_ref())),
                day,
                found,
            )
        }
        _ => found.clone(),
    })
}

/// The first identity of the parts (trip ID, path): a path, else a public key; else `found`.
fn first_key<'a>(
    index: &'a Index,
    mut parts: impl Iterator<Item = (&'a Id, Option<&'a Id>)>,
    day: Date,
    found: &JourneyKey,
) -> JourneyKey {
    parts
        .find_map(|(trip_id, path)| match path {
            Some(path) => Some((RUN_NAMESPACE, &**path)),
            None => index
                .journey_key(trip_id, day)
                .map(|(namespace, key)| (&**namespace, &**key)),
        })
        .map_or_else(
            || found.clone(),
            |(namespace, key)| JourneyKey {
                feed: index.feed,
                namespace: namespace.to_string(),
                key: key.to_string(),
                service_date: day,
            },
        )
}

/// One public journey per key over consecutive parts: a part's own key (its train number, else
/// its public key), else the run's (`journey`).
pub fn journey_spans(index: &Index, run: &Trip, journey: &JourneyKey) -> Vec<JourneySpan> {
    let day = journey.service_date;
    let mut spans: Vec<JourneySpan> = Vec::new();
    for part in &run.parts {
        let own = match &part.train_number {
            Some(number) => Some((TRAIN_NAMESPACE, &**number)),
            None => index
                .journey_key(&part.trip_id, day)
                .map(|(namespace, key)| (&**namespace, &**key)),
        };
        let part_journey = own.map_or_else(
            || journey.clone(),
            |(namespace, key)| JourneyKey {
                feed: journey.feed,
                namespace: namespace.to_owned(),
                key: key.to_owned(),
                service_date: day,
            },
        );
        match spans.last_mut() {
            Some(last) if last.journey == part_journey => last.last = part.last,
            _ => spans.push(JourneySpan {
                journey: part_journey,
                first: part.first,
                last: part.last,
            }),
        }
    }
    spans
}

/// Whether the run is the vehicle: a train (a run keyed by its path), one vehicle however many
/// units and sources report it, known by its own ID ([`run_vehicle_id`]). Any other journey's
/// vehicles are the ones its sources report, a bus run's the same over all its parts.
pub fn run_is_vehicle(instance: &Instance) -> bool {
    instance.journey.namespace == RUN_NAMESPACE
}

pub fn part_spans(run: &Trip) -> Vec<PartSpan> {
    run.parts
        .iter()
        .map(|part| PartSpan {
            trip_id: part.trip_id.to_string(),
            first: part.first,
            last: part.last,
        })
        .collect()
}

/// The feed trips an instance publishes over its calls: a run's parts, or a road trip as its
/// own single part.
pub fn published_parts(instance: &Instance) -> Vec<PartSpan> {
    if instance.parts.is_empty() {
        vec![PartSpan {
            trip_id: instance.trip_id.clone(),
            first: 0,
            last: instance.calls.len() - 1,
        }]
    } else {
        instance.parts.clone()
    }
}

/// The trip part the vehicle is on: the one holding the next call to reach.
pub fn current_part(instance: &Instance) -> String {
    if instance.parts.is_empty() {
        // The one published part is the trip itself.
        return instance.trip_id.clone();
    }
    part_holding(&instance.parts, instance.left_index()).to_owned()
}

/// `current_part` over the published parts and the instance's `left_index()`.
pub fn part_holding(parts: &[PartSpan], left_index: i64) -> &str {
    parts
        .iter()
        .find(|part| left_index < part.last as i64)
        .unwrap_or(&parts[parts.len() - 1])
        .trip_id
        .as_str()
}

/// The train number a run carries now: its public journey holding the next call to reach (at
/// the call where the number changes, the next one); None off a run or without a number.
pub fn current_train(instance: &Instance) -> Option<&str> {
    train_holding(&instance.journeys, instance.left_index())
}

/// `current_train` over the instance's journeys and its `left_index()`.
pub fn train_holding(journeys: &[JourneySpan], left_index: i64) -> Option<&str> {
    let last = journeys.last()?;
    let span = journeys
        .iter()
        .find(|s| left_index < s.last as i64)
        .unwrap_or(last);
    (span.journey.namespace == TRAIN_NAMESPACE).then_some(span.journey.key.as_str())
}

/// A rail run's vehicle ID, whichever unit or source reports it, in the API and GTFS-RT alike:
/// the train its current number names, else an opaque ID of the run's day.
pub fn run_vehicle_id(instance: &Instance) -> String {
    vehicle_id_of(&instance.journey, &instance.journeys, instance.left_index())
}

/// `run_vehicle_id` over the instance's journey, journeys and `left_index()`.
pub fn vehicle_id_of(journey: &JourneyKey, journeys: &[JourneySpan], left_index: i64) -> String {
    match train_holding(journeys, left_index) {
        Some(number) => format!("{TRAIN_PREFIX}{number}"),
        None => opaque(journey),
    }
}

/// `train-` and the first 16 hex digits of the SHA-256 of `feed|namespace|key|date`. Python
/// caches it (lru 8192); it is pure, so recomputing is the same.
pub fn opaque(journey: &JourneyKey) -> String {
    let identity = format!(
        "{}|{}|{}|{}",
        journey.feed.as_str(),
        journey.namespace,
        journey.key,
        journey.service_date.isoformat()
    );
    let digest = Sha256::digest(identity.as_bytes());
    let mut out = String::from("train-");
    for byte in &digest[..8] {
        out.push_str(&format!("{byte:02x}"));
    }
    out
}

/// The schedule snapshot of each public journey of an instance, and their links.
pub fn snapshots(
    journey: &JourneyKey,
    spans: &[JourneySpan],
    trip: &Trip,
    index: &Index,
    at: Instant,
) -> Result<Vec<Effect>, IndexMiss> {
    if spans.is_empty() {
        let last = trip.calls.len() - 1;
        let only = snapshot(journey, trip, 0, last, &trip.trip_id, index, at, None)?;
        return Ok(vec![Effect::SnapshotJourney(only)]);
    }
    let mut effects = Vec::with_capacity(2 * spans.len() - 1);
    for span in spans {
        // The journey's first part: the one starting at its first call (a junction is also the
        // end of the part before).
        let part = trip
            .parts
            .iter()
            .find(|p| p.first == span.first)
            .or_else(|| {
                trip.parts
                    .iter()
                    .find(|p| p.first <= span.first && span.first <= p.last)
            })
            .map_or((&trip.trip_id, &trip.run_key), |p| (&p.trip_id, &p.run_key));
        let (part, run_key) = (part.0, part.1.as_deref());
        let made = snapshot(
            &span.journey,
            trip,
            span.first,
            span.last,
            part,
            index,
            at,
            run_key,
        )?;
        effects.push(Effect::SnapshotJourney(made));
    }
    for pair in spans.windows(2) {
        effects.push(Effect::LinkJourneys(LinkJourneys {
            source: pair[0].journey.clone(),
            target: pair[1].journey.clone(),
            kind: JourneyLinkKind::ContinuesAs,
        }));
    }
    Ok(effects)
}

#[allow(clippy::too_many_arguments)]
fn snapshot(
    journey: &JourneyKey,
    trip: &Trip,
    first: usize,
    last: usize,
    trip_id: &str,
    index: &Index,
    at: Instant,
    run_key: Option<&str>,
) -> Result<SnapshotJourney, IndexMiss> {
    let span = &trip.calls[first..=last];
    let visits = visit_numbers(span.iter().map(|call| &*call.location_id));
    let mut calls = Vec::with_capacity(span.len());
    for (ordinal, (call, visit)) in span.iter().zip(visits).enumerate() {
        calls.push(ScheduledCall {
            ordinal: ordinal as i64 + 1,
            location_id: call.location_id.to_string(),
            visit_n: visit,
            passenger_service: call.passenger_service,
            scheduled_arrival: call.arrival,
            scheduled_departure: call.departure,
            name: index.location(&call.location_id)?.name.to_string(),
        });
    }
    Ok(SnapshotJourney {
        journey: journey.clone(),
        at,
        release_id: index.release_id.clone(),
        trip_id: trip_id.to_owned(),
        route_name: trip.route_name.to_string(),
        headsign: trip.headsign.as_deref().map(str::to_owned),
        calls: calls.into(),
        run_key: run_key.map(str::to_owned),
        route_id: Some(trip.route_id.to_string()),
        mode: Some(trip.mode.to_string()),
        agency_id: trip.agency_id.as_deref().map(str::to_owned),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Feed;

    #[test]
    fn opaque_is_sha256_of_the_journey() {
        // hashlib.sha256(b"czptt|czptt:pa|PA1|2026-10-08").hexdigest()[:16]
        let journey = JourneyKey {
            feed: Feed::Czptt,
            namespace: RUN_NAMESPACE.into(),
            key: "PA1".into(),
            service_date: Date::ymd(2026, 10, 8),
        };
        assert_eq!(opaque(&journey), "train-1b63fa0f86838ca3");
    }
}
