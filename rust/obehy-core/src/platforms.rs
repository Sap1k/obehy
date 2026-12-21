//! Platform assignments from station boards (docs/R2_SLICE.md section 6). Pure.
//!
//! A board row binds by train number and the date of its scheduled time like any keyed
//! observation, but carries no vehicle: it never creates or moves one. It attaches to the run's
//! call at the station (`sr70` key) whose scheduled time of that kind matches (exact instant
//! equality); a run without an instance gets one (`open_instance`). One row is one observation
//! with what the board shows: a platform, a track, or both. It sets the call's shown platform
//! and track together; a newer row replaces an older one when they differ. The stop it sends
//! passengers to is the package's boarding point keyed `sr70:board` with the same values.

use std::sync::Arc;

use crate::index::{Index, Trip, calls_at_station};
use crate::infer::keyed::Match;
use crate::model::{
    BindingMethod, Effect, EventKind, FeedState, Observation, ObservationResult, Platform,
    PlatformAssignment, PlatformLabel, Reason, RecordPlatform, ShownPlatform, StopKind, Unresolved,
    UnresolvedKind,
};
use crate::time::{Date, ServiceTime};

/// The `sr70:board` namespace: `<station>:<platform>:<track>`, `-` for a side not shown.
pub const BOARD_KEY: &str = "sr70:board";

fn call_of(trip: &Trip, day: Date, fact: &PlatformAssignment, index: &Index) -> Option<usize> {
    for i in calls_at_station(trip, index, &[fact.station.as_str()], 0, true) {
        let call = &trip.calls[i];
        let seconds = if fact.kind == StopKind::Arrival {
            call.arrival
        } else {
            call.departure
        };
        let Some(seconds) = seconds else {
            continue;
        };
        if ServiceTime::new(day, seconds).instant() == fact.scheduled {
            return Some(i);
        }
    }
    None
}

/// The platform or track a board value names, without its sector or direction mark: `1J`,
/// `2s`, `«10`, `2 / B-D` and `5 C-D / C-D` name `1`, `2`, `10`, `2` and `5`. The same folding
/// as the map's generator (jrunify-ext-geodata `rail_tracks.py`), so the keys agree.
pub fn fold(value: &str) -> String {
    split(value).0
}

/// A board value as the platform or track it names ([`fold`]) and the sector of it, if it says
/// one: `J` of `1J`, `S` of `2s`, `B-D` of `2 / B-D`, `C-D` of `5 C-D / C-D`.
fn split(value: &str) -> (String, Option<String>) {
    let marks: String = value.chars().filter(|c| !matches!(c, '«' | '»')).collect();
    let (head, after) = marks.split_once('/').unwrap_or((&marks, ""));
    let (head, range) = head.trim().split_once(' ').unwrap_or((head.trim(), after));
    let marked = |value: &str, letter: bool| -> bool {
        if !value.ends_with(['S', 'J', 'L', 'P', 's', 'j']) {
            return false;
        }
        let body = &value[..value.len() - 1];
        let digits = body.trim_end_matches(|c: char| c.is_ascii_alphabetic());
        let letters = body.len() - digits.len();
        !digits.is_empty()
            && digits.bytes().all(|b| b.is_ascii_digit())
            && (letters == 0 || (letter && letters == 1))
    };
    let mut named = head;
    for letter in [true, false] {
        if marked(named, letter) {
            named = &named[..named.len() - 1];
        }
    }
    let sector = match &head[named.len()..] {
        "" => Some(range.trim()).filter(|range| is_range(range)),
        mark => Some(mark),
    };
    (named.to_owned(), sector.map(str::to_uppercase))
}

/// A lettered sector or a range of them: `B`, `B-D`.
fn is_range(value: &str) -> bool {
    let letter = |part: &str| part.len() == 1 && part.bytes().all(|b| b.is_ascii_uppercase());
    match value.split_once('-') {
        Some((from, to)) => letter(from) && letter(to),
        None => letter(value),
    }
}

/// What a board shows, written as the package writes a stop's public code: `<platform>/<track>`,
/// or the one it shows, without sectors.
pub fn code(shown: &ShownPlatform) -> String {
    let sides = [&shown.platform, &shown.track];
    let sides: Vec<String> = sides.into_iter().flatten().map(|v| fold(v)).collect();
    sides.join("/")
}

/// The sector a board sends passengers to: the track's, else the platform's.
pub fn sector(shown: &ShownPlatform) -> Option<String> {
    let sides = [&shown.track, &shown.platform];
    sides.into_iter().flatten().find_map(|v| split(v).1)
}

/// The `sr70:board` identifier of what a board shows at `station`.
pub fn board_key(station: &str, platform: Option<&str>, track: Option<&str>) -> String {
    let side = |value: Option<&str>| value.map_or_else(|| "-".to_owned(), fold);
    format!("{station}:{}:{}", side(platform), side(track))
}

/// The stop a board sends passengers to, when the package has exactly one.
fn boarding_point(station: &str, shown: &ShownPlatform, index: &Index) -> Option<String> {
    let key = board_key(station, shown.platform.as_deref(), shown.track.as_deref());
    match index.keyed_locations(BOARD_KEY, &key) {
        [one] => Some(one.to_string()),
        _ => None,
    }
}

/// The shown platform of a call kept onto another release: its stop is looked up again, since
/// stop IDs belong to the release.
pub fn rebased(shown: &ShownPlatform, location_id: &str, index: &Index) -> ShownPlatform {
    ShownPlatform {
        boarding_point_id: index
            .location_key(location_id, "sr70")
            .and_then(|station| boarding_point(station, shown, index)),
        ..shown.clone()
    }
}

fn event_kind(kind: StopKind) -> EventKind {
    match kind {
        StopKind::Arrival => EventKind::Arrival,
        StopKind::Departure => EventKind::Departure,
    }
}

fn result(
    observation: &Arc<Observation>,
    journey: Option<crate::model::JourneyKey>,
    reason: Option<Reason>,
    public: Vec<crate::model::JourneyKey>,
) -> Effect {
    Effect::ObservationResult(ObservationResult {
        observation: observation.clone(),
        journey,
        reason,
        public,
        state_since: None,
        method: BindingMethod::Keyed,
    })
}

/// Apply a board row (an observation with a `PlatformAssignment` and no vehicle) to `state`.
///
/// `bind` binds it as `core._bind` does (it may build run trips in the index);
/// `open_instance` opens the matched journey's instance in `state` if it has none
/// (`core._open`) and returns its effects. Panics on an observation without a platform
/// assignment, or when `open_instance` leaves no instance.
pub fn apply_platform(
    state: &mut FeedState,
    observation: &Arc<Observation>,
    index: &mut Index,
    bind: impl FnOnce(&mut Index, &Observation) -> Result<Match, Reason>,
    open_instance: impl FnOnce(&mut FeedState, &mut Index, &Match) -> Vec<Effect>,
) -> Vec<Effect> {
    let facts: Vec<&PlatformAssignment> = observation.all::<PlatformAssignment>().collect();
    let fact = *facts.first().expect("a platform assignment");
    let found = match bind(index, observation) {
        Ok(found) => found,
        Err(reason) => return vec![result(observation, None, Some(reason), Vec::new())],
    };
    let mut effects = open_instance(state, index, &found);
    let journey = found.journey.clone();
    let instance = state
        .instances
        .get(&journey)
        .expect("the matched journey's instance");
    let Some(i) = call_of(&found.trip, journey.service_date, fact, index) else {
        let name = format!(
            "{} {} {}",
            fact.station,
            fact.kind,
            fact.scheduled.isoformat()
        );
        let public = instance.public();
        effects.push(Effect::Unresolved(Unresolved {
            observation: observation.clone(),
            kind: UnresolvedKind::Platform,
            name,
        }));
        effects.push(result(observation, Some(journey), None, public));
        return effects;
    };
    let side = |label: PlatformLabel| {
        facts
            .iter()
            .find(|f| f.label == label)
            .map(|f| f.value.clone())
    };
    let mut shown = ShownPlatform {
        platform: side(PlatformLabel::Platform),
        track: side(PlatformLabel::Track),
        boarding_point_id: None,
        assigned_at: observation.received_at,
        source: observation.source.clone(),
    };
    shown.boarding_point_id = boarding_point(&fact.station, &shown, index);
    let current = instance.calls[i].platform.as_ref();
    // The same row again keeps the first assignment, at the stop found now.
    if let Some(c) = current
        && (&c.platform, &c.track) == (&shown.platform, &shown.track)
    {
        shown.assigned_at = c.assigned_at;
        shown.source.clone_from(&c.source);
    }
    let (public_journey, visit_n) = instance.public_call(i, event_kind(fact.kind));
    let public = instance.public();
    let mut updated = instance.clone();
    let mut calls = updated.calls.to_vec();
    calls[i].platform = Some(shown.clone());
    let location_id = calls[i].location_id.clone();
    updated.calls = calls.into();
    updated.freshness.heard_at = observation.received_at;
    state.instances.insert(journey.clone(), updated);
    state.dirty.insert(journey.clone());
    for fact in &facts {
        effects.push(Effect::RecordPlatform(RecordPlatform {
            journey: public_journey.clone(),
            location_id: location_id.clone(),
            visit_n,
            kind: fact.kind,
            platform: Platform {
                value: fact.value.clone(),
                label: fact.label,
                boarding_point_id: shown.boarding_point_id.clone(),
                assigned_at: observation.received_at,
                source: observation.source.clone(),
            },
        }));
    }
    effects.push(result(observation, Some(journey), None, public));
    effects
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fold_matches_the_map_generator() {
        for (value, folded) in [
            ("1J", "1"),
            ("1S", "1"),
            ("2s", "2"),
            ("4P", "4"),
            ("10L", "10"),
            ("1aJ", "1a"),
            ("1a", "1a"),
            ("«10", "10"),
            ("»12", "12"),
            ("2 / B-D", "2"),
            ("5 C-D / C-D", "5"),
            ("1JS", "1"),
            ("J#4", "J#4"),
            ("1Š", "1Š"),
            ("S", "S"),
            ("", ""),
        ] {
            assert_eq!(fold(value), folded, "{value}");
        }
        for (value, sector) in [
            ("1J", Some("J")),
            ("2s", Some("S")),
            ("1aS", Some("S")),
            ("1JS", Some("JS")),
            ("2 / B-D", Some("B-D")),
            ("5 C-D / C-D", Some("C-D")),
            ("5 C-D", Some("C-D")),
            ("«10", None),
            ("1a", None),
            ("2 / 3", None),
            ("J#4", None),
            ("1Š", None),
            ("S", None),
            ("", None),
        ] {
            assert_eq!(split(value).1.as_deref(), sector, "{value}");
        }
        let shown = |platform: Option<&str>, track: Option<&str>| ShownPlatform {
            platform: platform.map(str::to_owned),
            track: track.map(str::to_owned),
            boarding_point_id: None,
            assigned_at: ServiceTime::new(Date::new(2026, 12, 21).unwrap(), 0).instant(),
            source: String::new(),
        };
        for (platform, track, written, of) in [
            (Some("2"), Some("3J"), "2/3", Some("J")),
            (Some("2 B-D"), Some("3"), "2/3", Some("B-D")),
            (None, Some("«10"), "10", None),
        ] {
            let shown = shown(platform, track);
            assert_eq!(
                (code(&shown).as_str(), sector(&shown).as_deref()),
                (written, of)
            );
        }
        assert_eq!(board_key("53289", Some("2"), Some("3J")), "53289:2:3");
        assert_eq!(board_key("33295", None, Some("2")), "33295:-:2");
    }
}
