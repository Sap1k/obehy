//! TMD's answers of 2026-12-09 19:01 (100 vehicles, the cancellations, the alerts) and DCÚK's
//! vehicle list of the same minute (`tests/fixtures/tmd`), decoded by the shipped manifests.

use std::collections::BTreeSet;
use std::path::PathBuf;

use obehy_core::config::manifest::{self, RECORDER_FILTERS};
use obehy_core::model::{Fact, Feed, Observation};
use obehy_core::time::{Instant, TimeDelta};
use obehy_sources::tmd::Extraordinaries;
use obehy_sources::{Decoders, PayloadError};

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn package(name: &str) -> Result<String, String> {
    std::fs::read_to_string(repo().join("src/obehy").join(name)).map_err(|e| e.to_string())
}

fn fixture(name: &str) -> String {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/tmd");
    std::fs::read_to_string(path.join(name)).expect("fixture")
}

fn received() -> Instant {
    Instant::from_isoformat("2026-12-09T19:01:40+01:00").unwrap()
}

fn decode(source: &str, channel: &str, body: &str) -> Result<Vec<Observation>, PayloadError> {
    let sources = manifest::load_sources(
        &repo().join("src/obehy/data/realtime/sources"),
        &RECORDER_FILTERS,
    )
    .expect("manifests");
    let decoders = Decoders::new(&sources, &package).expect("decoders compile");
    let skew = TimeDelta::from_micros(90_000_000);
    decoders.decode(source, channel, body.as_bytes(), "", received(), skew, None)
}

fn vehicles(found: &[Observation]) -> BTreeSet<String> {
    let id = |f: &Fact| match f {
        Fact::VehicleKey(key) => Some(key.source_vehicle_id.clone()),
        _ => None,
    };
    found.iter().flat_map(|o| &o.facts).filter_map(id).collect()
}

fn trips(found: &[Observation]) -> Vec<(Feed, String, String)> {
    let key = |o: &Observation| {
        o.facts.iter().find_map(|f| match f {
            Fact::TripKey(k) => Some((o.feed, k.namespace.clone(), k.key.clone())),
            _ => None,
        })
    };
    found.iter().filter_map(key).collect()
}

#[test]
fn every_vehicle_is_placed_on_its_trip() {
    let found = decode("duk", "vehicles", &fixture("vehicles.xml")).unwrap();
    assert_eq!((found.len(), vehicles(&found).len()), (100, 100));
    let keys = trips(&found);
    assert_eq!(keys.len(), 100);
    let trains = keys.iter().filter(|k| k.0 == Feed::Czptt);
    assert_eq!(trains.clone().count(), 30);
    assert!(trains.clone().all(|k| k.1 == "czptt:train_number"));
    let line = |k: &&(Feed, String, String)| k.2.split(':').next().unwrap().len();
    assert!(
        keys.iter()
            .filter(|k| k.0 == Feed::Jdf)
            .all(|k| line(&k) == 6)
    );
    // DUK-Q22: the delay is in minutes, whatever the documentation says.
    let late = |f: &Fact| matches!(f, Fact::Delay(d) if d.seconds != 0);
    assert!(found.iter().flat_map(|o| &o.facts).any(late));
    let whole = |f: &Fact| !matches!(f, Fact::Delay(d) if d.seconds % 60 != 0);
    assert!(found.iter().flat_map(|o| &o.facts).all(whole));
}

#[test]
fn a_cancellation_names_only_its_trip() {
    let found = decode("duk", "cancellations", &fixture("cancellations.xml")).unwrap();
    let key = |trip: &str| {
        (
            Feed::Jdf,
            "cis:line_trip".to_owned(),
            format!("512439:{trip}"),
        )
    };
    assert_eq!(trips(&found), [key("116"), key("115")]);
    let cancelled = |o: &Observation| o.facts.iter().any(|f| matches!(f, Fact::TripCancelled(_)));
    assert!(found.iter().all(cancelled) && vehicles(&found).is_empty());
}

#[test]
fn an_answer_that_failed_is_not_an_empty_list() {
    let answer = |list: &str, result: &str| {
        format!(
            "<E><Body><GetCanceledRoutesResponse><GetCanceledRoutesResult>{list}\
             <Result>{result}</Result></GetCanceledRoutesResult></GetCanceledRoutesResponse>\
             </Body></E>"
        )
    };
    let cancelled = |body: &str| decode("duk", "cancellations", body);
    assert_eq!(
        cancelled(&answer("<ItemList/>", "Success")).unwrap().len(),
        0
    );
    assert!(cancelled(&answer("<ItemList/>", "Error")).is_err());
    assert!(cancelled(&answer("", "Success")).is_err());
    assert!(cancelled("<E><Body><Fault><faultcode>x</faultcode></Fault></Body></E>").is_err());
    assert!(cancelled("<html>").is_err());
}

#[test]
fn duk_q7_the_city_buses_are_named_by_city() {
    let found = decode("dcuk", "vehicles", &fixture("portabo.json")).unwrap();
    let ids = vehicles(&found);
    assert_eq!(found.len(), ids.len());
    let (usti, teplice): (Vec<&String>, Vec<&String>) =
        ids.iter().partition(|id| id.starts_with("UL"));
    assert_eq!((usti.len(), teplice.len()), (63, 26));
    assert!(teplice.iter().all(|id| id.starts_with("TP")));
    assert!(ids.iter().all(|id| id.len() >= 5));
}

#[test]
fn duk_q23_a_planned_closure_of_a_line_is_attached_to_nothing() {
    let decoder = Extraordinaries::new("duk", "alerts", &package).unwrap();
    let body = fixture("extraordinaries.xml");
    let found = decoder.decode(body.as_bytes(), received()).unwrap();
    assert_eq!(found.len(), 1);
    let closure = &found[0];
    assert_eq!(closure.alert_id, "lockout-212");
    assert_eq!(
        closure.cause_detail,
        [("cs".to_owned(), "Oprava komunikace".to_owned())]
    );
    assert_eq!(closure.severity, "INFO");
    assert!(closure.entities.is_empty());
    // The same as an incident would be its line's, under the CIS number.
    let incident = body
        .replace("a:LockoutList", "a:ExtraordinaryList")
        .replace("<a:ExtraordinaryList/>", "");
    let found = decoder.decode(incident.as_bytes(), received()).unwrap();
    let informs = |e: &obehy_core::alerts::AlertEntity| (e.namespace.clone(), e.identifier.clone());
    let entities: Vec<_> = found[0].entities.iter().map(informs).collect();
    assert_eq!(entities, [("cis:line".to_owned(), "572525".to_owned())]);
}
