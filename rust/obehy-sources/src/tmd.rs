//! TMD, the Ústí Region's dispatching system (docs/sources/duk.md): the alert decoder
//! `tmd-extraordinaries` (`GetExtraordinaries`) and the recorder filter `tmd`, which takes the
//! files attached to alerts out of it. Vehicles and cancellations are declarative.
//!
//! An alert informs as little as it can, since a line's alert shows on its every trip: the stops
//! it affects when it names any, else, for an unplanned event only, its lines (DUK-Q23). Each
//! counts only within its own validity.

use std::collections::{BTreeMap, HashMap};
use std::sync::OnceLock;

use obehy_core::alerts::{Alert, AlertEntity, Period, texts};
use obehy_core::time::{Instant, iso, wall_instant};
use regex::Regex;

use crate::arriva_express::Filtered;
use crate::error::PayloadError;
use crate::mapping::{CompileError, Files};
use crate::reader::json::Value;
use crate::reader::xml;

/// Public line number → CIS lines, and node → our location (under `src/obehy`).
pub const LINES: &str = "data/realtime/duk-lines.csv";
pub const STOPS: &str = "data/realtime/duk-stops.csv";
/// Our own location IDs, which `rt.alert_target` resolves as themselves.
pub const LOCATION: &str = "obehy:location";

/// Where `GetExtraordinaries` keeps each kind of alert.
const LISTS: [(&str, &str); 3] = [
    ("extraordinary", "ExtraordinaryList"),
    ("lockout", "LockoutList"),
    ("permanent", "PermanentList"),
];

/// The payload without its attached files' contents; `dropped` counts those.
pub fn recorded(body: &[u8]) -> Result<Filtered, PayloadError> {
    static FILE: OnceLock<Regex> = OnceLock::new();
    let file = FILE.get_or_init(|| {
        Regex::new(r"(<(?:\w+:)?FileBA(?:\s[^>]*[^>/])?>)[^<]+(</)").expect("a valid pattern")
    });
    let text =
        std::str::from_utf8(body).map_err(|e| PayloadError::new(format!("not UTF-8: {e}")))?;
    Ok(Filtered {
        body: file.replace_all(text, "$1$2").into_owned().into_bytes(),
        kept: 1,
        dropped: file.find_iter(text).count(),
    })
}

/// The alert decoder, with the tables that resolve TMD's line and stop numbers.
#[derive(Debug, Clone)]
pub struct Extraordinaries {
    source: String,
    channel: String,
    lines: HashMap<String, Vec<String>>,
    stops: HashMap<String, Vec<String>>,
}

/// A two-column table's non-empty pairs, read by its first two columns (neither is quoted).
fn table(text: &str) -> HashMap<String, Vec<String>> {
    let mut found: HashMap<String, Vec<String>> = HashMap::new();
    for line in text.lines().skip(1) {
        let mut cells = line.split(',').map(str::trim);
        if let (Some(from), Some(to)) = (cells.next(), cells.next())
            && !from.is_empty()
            && !to.is_empty()
        {
            found
                .entry(from.to_owned())
                .or_default()
                .push(to.to_owned());
        }
    }
    found
}

fn field<'v>(item: &'v Value, name: &str) -> Option<&'v str> {
    item.get(name)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|t| !t.is_empty())
}

/// The children of a list field; none when it is missing or nil.
fn list<'v>(item: &'v Value, name: &str) -> Vec<&'v Value> {
    item.get(name).and_then(xml::items).unwrap_or_default()
}

/// A text list's values, one after another.
fn joined(item: &Value, name: &str) -> Option<String> {
    let values: Vec<&str> = list(item, name)
        .into_iter()
        .filter_map(Value::as_str)
        .collect();
    (!values.is_empty()).then(|| values.join(", "))
}

/// A time of an alert: local when it has no offset (DUK-Q26); a year of no real date is none.
fn time(item: &Value, name: &str) -> Result<Option<Instant>, PayloadError> {
    let Some(text) = field(item, name) else {
        return Ok(None);
    };
    let parsed = iso::parse_datetime(text).map_err(|e| PayloadError::new(e.0))?;
    if !(1971..=2100).contains(&parsed.wall.date().year()) {
        return Ok(None);
    }
    match parsed.offset_us {
        None => Ok(Some(wall_instant(parsed.wall))),
        Some(_) => parsed
            .instant()
            .map(Some)
            .map_err(|e| PayloadError::new(e.0)),
    }
}

fn valid(item: &Value, at: Instant) -> Result<bool, PayloadError> {
    let (from, to) = (time(item, "ValidityBeginDT")?, time(item, "ValidityEndDT")?);
    Ok(from.is_none_or(|t| t <= at) && to.is_none_or(|t| at <= t))
}

impl Extraordinaries {
    pub fn new(
        source: &str,
        channel: &str,
        files: Files<'_>,
    ) -> Result<Extraordinaries, CompileError> {
        let read = |name: &str| {
            files(name)
                .map(|text| table(&text))
                .map_err(|e| CompileError(format!("{name}: {e}")))
        };
        Ok(Extraordinaries {
            source: source.to_owned(),
            channel: channel.to_owned(),
            lines: read(LINES)?,
            stops: read(STOPS)?,
        })
    }

    /// The current alerts; one that informs nothing is kept (it is listed, attached nowhere).
    pub fn decode(&self, body: &[u8], received_at: Instant) -> Result<Vec<Alert>, PayloadError> {
        let document = xml::parse(body, "not XML")?;
        let result = document
            .pointer("/Body/GetExtraordinariesResponse/GetExtraordinariesResult")
            .filter(|r| field(r, "Result") == Some("Success"))
            .ok_or_else(|| PayloadError::new("no successful GetExtraordinariesResult"))?;
        let mut alerts: BTreeMap<String, Alert> = BTreeMap::new();
        for (kind, name) in LISTS {
            for item in list(result, name) {
                let Some(header) = field(item, "Name") else {
                    continue;
                };
                let mut alert_id = format!("{kind}-{}", field(item, "Mark").unwrap_or(header));
                while alerts.contains_key(&alert_id) {
                    alert_id.push('+'); // a mark used twice
                }
                let description = [field(item, "Note"), field(item, "Precaution")]
                    .into_iter()
                    .flatten()
                    .collect::<Vec<_>>()
                    .join("\n");
                let alert = Alert {
                    source: self.source.clone(),
                    channel: self.channel.clone(),
                    alert_id: alert_id.clone(),
                    cause: "UNKNOWN_CAUSE".into(),
                    effect: "UNKNOWN_EFFECT".into(),
                    severity: if kind == "extraordinary" {
                        "WARNING"
                    } else {
                        "INFO"
                    }
                    .into(),
                    periods: vec![Period {
                        start: time(item, "BeginDT")?,
                        end: time(item, "EndDT")?,
                    }],
                    header: texts(&[("cs", Some(header))]),
                    description: texts(&[("cs", Some(&description))]),
                    url: texts(&[("cs", field(item, "Url"))]),
                    cause_detail: texts(&[("cs", joined(item, "ReasonA").as_deref())]),
                    effect_detail: texts(&[("cs", joined(item, "EventKindA").as_deref())]),
                    entities: self.entities(kind, item, received_at)?,
                    details: vec![("kind".into(), kind.into())],
                };
                alerts.insert(alert_id, alert);
            }
        }
        Ok(alerts.into_values().collect())
    }

    /// What the alert informs now: DUK-Q23.
    fn entities(
        &self,
        kind: &str,
        item: &Value,
        at: Instant,
    ) -> Result<Vec<AlertEntity>, PayloadError> {
        let stops = list(item, "AffectedStopList");
        let (affected, number, target) = match kind {
            "permanent" => return Ok(Vec::new()),
            _ if !stops.is_empty() => (stops, "StationNode", "stop"),
            "extraordinary" => (list(item, "AffectedLineList"), "LineID", "route"),
            _ => return Ok(Vec::new()),
        };
        // An unknown number stays, unresolved, under TMD's own namespace.
        let (known, ours, theirs) = match target {
            "stop" => (&self.stops, LOCATION, "duk:node"),
            _ => (&self.lines, "cis:line", "duk:line"),
        };
        let mut found = Vec::new();
        for affected in affected {
            let Some(number) = field(affected, number).filter(|n| *n != "0") else {
                continue;
            };
            if !valid(affected, at)? {
                continue;
            }
            let unknown = [number.to_owned()];
            let (namespace, identifiers) = match known.get(number) {
                Some(ids) => (ours, ids.as_slice()),
                None => (theirs, unknown.as_slice()),
            };
            found.extend(identifiers.iter().map(|id| AlertEntity {
                kind: target.into(),
                namespace: namespace.into(),
                identifier: id.clone(),
                service_date: None,
            }));
        }
        found.sort();
        found.dedup();
        Ok(found)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn file(name: &str) -> Result<String, String> {
        match name {
            LINES => Ok("line,cis_line\n525,572525\n650,552650\n650,553650\n".into()),
            STOPS => Ok("node,location_id,how,name\n414,jdf:stop:7,name,\"A,b\"\n9,,,X\n".into()),
            other => Err(format!("no {other}")),
        }
    }

    fn decode(lists: &str) -> Result<Vec<Alert>, PayloadError> {
        let body = format!(
            "<s:Envelope xmlns:s=\"s\" xmlns:a=\"a\"><s:Body><GetExtraordinariesResponse>\
             <GetExtraordinariesResult>{lists}<a:Result>Success</a:Result>\
             </GetExtraordinariesResult></GetExtraordinariesResponse></s:Body></s:Envelope>"
        );
        Extraordinaries::new("duk", "alerts", &file)
            .unwrap()
            .decode(
                body.as_bytes(),
                Instant::from_isoformat("2026-12-09T19:00:00+01:00").unwrap(),
            )
    }

    fn line(id: &str, from: &str) -> String {
        format!("<L><LineID>{id}</LineID><ValidityBeginDT>{from}</ValidityBeginDT></L>")
    }

    fn alert(list: &str, lines: &str, stops: &str) -> Vec<(String, String)> {
        let body = format!(
            "<{list}><M><Name>N</Name><Mark>1</Mark><AffectedLineList>{lines}</AffectedLineList>\
             <AffectedStopList>{stops}</AffectedStopList></M></{list}>"
        );
        let alerts = decode(&body).unwrap();
        assert_eq!(alerts.len(), 1);
        let entities = alerts[0].entities.iter();
        entities
            .map(|e| (e.namespace.clone(), e.identifier.clone()))
            .collect()
    }

    fn pairs(expected: &[(&str, &str)]) -> Vec<(String, String)> {
        let pair = |(a, b): &(&str, &str)| ((*a).to_owned(), (*b).to_owned());
        expected.iter().map(pair).collect()
    }

    #[test]
    fn duk_q23_an_alert_informs_as_little_as_it_can() {
        let lines = line("525", "2026-07-16T14:54:26.65+02:00");
        let stop = "<S><StationNode>414</StationNode></S>";
        let (here, on_line) = (
            pairs(&[(LOCATION, "jdf:stop:7")]),
            pairs(&[("cis:line", "572525")]),
        );
        assert_eq!(alert("ExtraordinaryList", &lines, ""), on_line);
        assert_eq!(alert("ExtraordinaryList", &lines, stop), here);
        assert_eq!(alert("LockoutList", &lines, ""), []);
        assert_eq!(alert("LockoutList", &lines, stop), here);
        assert_eq!(alert("PermanentList", &lines, stop), []);
    }

    #[test]
    fn duk_q24_a_line_number_is_every_cis_line_it_names() {
        let now = "2026-01-01T00:00:00";
        assert_eq!(
            alert("ExtraordinaryList", &line("650", now), ""),
            pairs(&[("cis:line", "552650"), ("cis:line", "553650")])
        );
        assert_eq!(
            alert("ExtraordinaryList", &line("999", now), ""),
            pairs(&[("duk:line", "999")])
        );
        assert_eq!(
            alert("ExtraordinaryList", &line("525", "2027-01-01T00:00:00"), ""),
            []
        );
    }

    #[test]
    fn duk_q26_a_time_without_an_offset_is_local() {
        let body = "<LockoutList><M><Name>N</Name><Mark>212</Mark>\
                    <BeginDT>2026-07-17T00:00:26.65</BeginDT><EndDT>0001-01-01T00:00:00</EndDT>\
                    </M></LockoutList>";
        let alerts = decode(body).unwrap();
        assert_eq!(alerts[0].alert_id, "lockout-212");
        let start = Instant::from_isoformat("2026-07-17T00:00:26.65+02:00").unwrap();
        assert_eq!(
            alerts[0].periods,
            [Period {
                start: Some(start),
                end: None
            }]
        );
    }

    #[test]
    fn a_failed_result_is_no_empty_set() {
        assert_eq!(decode("<LockoutList/>").unwrap(), []);
        let failed = b"<E><Body><GetExtraordinariesResponse><GetExtraordinariesResult>\
            <Result>Error</Result></GetExtraordinariesResult></GetExtraordinariesResponse></Body></E>";
        let decoder = Extraordinaries::new("duk", "alerts", &file).unwrap();
        let at = Instant::from_isoformat("2026-12-09T19:00:00Z").unwrap();
        assert!(decoder.decode(failed, at).is_err());
    }

    #[test]
    fn attached_files_are_not_recorded() {
        let body = b"<a:F><a:FileBA>QUJD</a:FileBA><a:Name>x.pdf</a:Name><a:FileBA/></a:F>";
        let kept = recorded(body).unwrap();
        assert_eq!(kept.dropped, 1);
        assert_eq!(
            kept.body,
            b"<a:F><a:FileBA></a:FileBA><a:Name>x.pdf</a:Name><a:FileBA/></a:F>"
        );
    }
}
