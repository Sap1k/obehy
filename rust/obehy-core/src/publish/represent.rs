//! Which vehicles stand for their journey (BASE_PLAN.md section 30). One marker per journey on the
//! map, as GTFS-RT publishes one vehicle per journey.
//!
//! One rule for every journey ([`standing`]): a journey reported by several sources (DÚK and a
//! city's own feed) stands as the vehicles of one, the source shown (`shown_source`: kept while
//! its fixes are fresh). A train is one vehicle however many units report it
//! ([`run_is_vehicle`]): of them, the shown source's leading one stands for it. The vehicle
//! standing is drawn where the tracker reads the journey from every source's fixes
//! (`Instance.published`, [`shown`]). A vehicle bound to no journey, or to one
//! without an instance, stands for itself.

use std::collections::BTreeSet;

use indexmap::IndexMap;

use crate::config::policy::LifecyclePolicy;
use crate::model::{
    CallStatus, FeedState, Instance, JourneyKey, Lifecycle, Published, VehicleId, VehicleState,
};
use crate::runs::run_is_vehicle;
use crate::time::{Instant, TimeDelta};

/// The lifecycles of a journey being driven (`LIVE`).
pub fn is_live(lifecycle: Lifecycle) -> bool {
    matches!(lifecycle, Lifecycle::PreTrip | Lifecycle::Running)
}

/// Calls with an observed or inferred crossing (`MADE`).
pub fn is_made(status: CallStatus) -> bool {
    matches!(status, CallStatus::Actual | CallStatus::Inferred)
}

/// Whether and how a journey is published (`Publication`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Publication {
    Live,
    Lost,
    Finished,
    Cancelled,
}

impl Publication {
    pub const fn as_str(self) -> &'static str {
        match self {
            Publication::Live => "live",
            Publication::Lost => "lost",
            Publication::Finished => "finished",
            Publication::Cancelled => "cancelled",
        }
    }
}

/// Whether and how a journey is published at `now`, in GTFS-RT and the state tables alike:
/// live (or lost: no news for long), cancelled, or finished for `publish_finished_s` after its
/// last observed call; None: not (yet, or any more).
pub fn publication(
    instance: &Instance,
    now: Instant,
    policy: &LifecyclePolicy,
) -> Option<Publication> {
    if is_live(instance.lifecycle) {
        return Some(if instance.freshness.lost {
            Publication::Lost
        } else {
            Publication::Live
        });
    }
    match instance.lifecycle {
        Lifecycle::Cancelled => return Some(Publication::Cancelled),
        Lifecycle::Finished => {}
        _ => return None,
    }
    let end = instance
        .calls
        .iter()
        .filter(|c| is_made(c.status))
        .flat_map(|c| [c.estimated_arrival, c.estimated_departure])
        .flatten()
        .max()
        .unwrap_or(instance.freshness.updated_at);
    let keep = TimeDelta::from_secs_f64(policy.publish_finished_s.get(&instance.mode));
    (now - end <= keep).then_some(Publication::Finished)
}

fn shown_source(instance: &Instance) -> Option<&str> {
    instance
        .shown_source
        .as_deref()
        .or(instance.track_source.as_deref())
}

/// Where `vehicle`, standing for its journey, is drawn: the journey's published reading when
/// it is the shown source's lead (or that source's only say) and the journey is not stale;
/// None: at its own fix.
pub fn shown<'a>(instance: Option<&'a Instance>, vehicle: &VehicleId) -> Option<&'a Published> {
    let instance = instance?;
    let published = instance.published.as_ref()?;
    if instance.freshness.stale || Some(vehicle.source.as_str()) != shown_source(instance) {
        return None;
    }
    match instance.lead_for(&vehicle.source) {
        Some(lead) if lead.vehicle != *vehicle => None,
        _ => Some(published),
    }
}

/// The vehicles that stand for a journey, of its bound `vehicles` (in vehicle order): those of
/// one source ([`one_source`]); several of one source stay (DUK-Q11), but a train is one
/// vehicle ([`run_is_vehicle`]): of them, the shown source's lead, else the first placed one,
/// and none while none has a position.
pub fn standing<'a>(
    instance: &Instance,
    vehicles: &[&'a VehicleId],
    state: &FeedState,
) -> Vec<&'a VehicleId> {
    let chosen = one_source(instance, vehicles, state);
    if !run_is_vehicle(instance) {
        return chosen;
    }
    let placed = |v: &&VehicleId| state.vehicles[*v].position.is_some();
    let source = shown_source(instance);
    let lead = source
        .filter(|s| chosen.first().is_some_and(|v| v.source == *s))
        .and_then(|s| instance.lead_for(s))
        .and_then(|lead| chosen.iter().find(|v| ***v == lead.vehicle && placed(v)));
    lead.or_else(|| chosen.iter().find(|v| placed(v)))
        .map_or_else(Vec::new, |v| vec![*v])
}

/// The vehicles of one source of a journey's: the shown source is chosen (`shown_source`) if
/// one of its vehicles has a position, else the first source with a position, else the least
/// source.
pub fn one_source<'a>(
    instance: &Instance,
    vehicles: &[&'a VehicleId],
    state: &FeedState,
) -> Vec<&'a VehicleId> {
    let sources: BTreeSet<&str> = vehicles.iter().map(|v| v.source.as_str()).collect();
    if sources.len() <= 1 {
        return vehicles.to_vec();
    }
    let placed: BTreeSet<&str> = vehicles
        .iter()
        .filter(|v| state.vehicles[**v].position.is_some())
        .map(|v| v.source.as_str())
        .collect();
    let source = match shown_source(instance) {
        Some(chosen) if placed.contains(chosen) => chosen,
        _ => placed
            .first()
            .or(sources.first())
            .copied()
            .expect("at least two sources"),
    };
    vehicles
        .iter()
        .copied()
        .filter(|v| v.source == source)
        .collect()
}

/// The bound vehicles of each journey, in vehicle order; journeys in the order of their first
/// vehicle (GTFS-RT's vehicle positions follow it).
pub fn vehicles_by_journey(state: &FeedState) -> IndexMap<&JourneyKey, Vec<&VehicleId>> {
    let mut sorted: Vec<(&VehicleId, &VehicleState)> = state.vehicles.iter().collect();
    sorted.sort_by(|a, b| a.0.cmp(b.0));
    let mut out: IndexMap<&JourneyKey, Vec<&VehicleId>> = IndexMap::new();
    for (vehicle, current) in sorted {
        if let Some(binding) = &current.binding {
            out.entry(&binding.journey).or_default().push(vehicle);
        }
    }
    out
}

/// The feed's vehicles that stand for their journey, and those bound to none.
pub fn representing(state: &FeedState) -> BTreeSet<&VehicleId> {
    let mut chosen: BTreeSet<&VehicleId> = state
        .vehicles
        .iter()
        .filter(|(_, current)| current.binding.is_none())
        .map(|(vehicle, _)| vehicle)
        .collect();
    for (journey, vehicles) in vehicles_by_journey(state) {
        let standing = match state.instances.get(journey) {
            Some(instance) => standing(instance, &vehicles, state),
            None => Vec::new(),
        };
        // None placed (or no instance): each stands for itself.
        chosen.extend(if standing.is_empty() {
            vehicles
        } else {
            standing
        });
    }
    chosen
}
