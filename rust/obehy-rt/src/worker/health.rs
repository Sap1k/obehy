//! `rt.source_health`: each channel's polls by minute (polls, failed or undecodable ones, the
//! observations they gave, the slowest answer) and what became of the declarative decoders'
//! entities: how many, and how many dropped by the required value they lacked. A payload whose
//! format changed shows as a jump in its drops (`/debug/realtime/sources`).
//!
//! The pollers add to the open minutes; [`run_health`] writes each minute once it is over (and
//! whatever is open when the worker stops), adding to a row a restart left, and drops rows older
//! than [`KEEP_S`] once an hour.

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};

use obehy_core::time::{Instant, TimeDelta};
use obehy_sources::Tally;
use tokio_postgres::Client;

use crate::logs::Log;
use crate::scheduler::{HandlerError, Stop};
use crate::store::cells::{Jsonb, PgTime};

/// How long rows are kept.
pub const KEEP_S: i64 = 2 * 24 * 3600;
const MINUTE_US: i64 = 60_000_000;

/// One channel's minute.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Minute {
    pub polls: u64,
    pub errors: u64,
    pub rows: u64,
    pub lag_ms: Option<i64>,
    pub tally: Tally,
}

/// What one poll adds to its minute.
#[derive(Debug, Clone, Copy)]
pub struct Polled<'a> {
    pub lag: TimeDelta,
    pub failed: bool,
    pub rows: usize,
    pub tally: &'a Tally,
}

/// The minutes not yet written, by source, channel and the minute's start.
#[derive(Debug, Default)]
pub struct Health {
    open: Mutex<BTreeMap<(String, String, Instant), Minute>>,
}

/// The start of `at`'s minute.
pub fn minute_of(at: Instant) -> Instant {
    Instant::from_micros(at.micros().div_euclid(MINUTE_US) * MINUTE_US)
}

impl Health {
    /// One poll: whether it failed (no answer, an error status or an undecodable body), the
    /// observations it gave and its decode's tally.
    pub fn poll(&self, source: &str, channel: &str, received_at: Instant, poll: Polled<'_>) {
        let key = (
            source.to_owned(),
            channel.to_owned(),
            minute_of(received_at),
        );
        let mut open = self.open.lock().expect("health");
        let minute = open.entry(key).or_default();
        minute.polls += 1;
        minute.errors += u64::from(poll.failed);
        minute.rows += poll.rows as u64;
        let lag_ms = (poll.lag.total_seconds() * 1000.0).round() as i64;
        minute.lag_ms = Some(minute.lag_ms.map_or(lag_ms, |m| m.max(lag_ms)));
        minute.tally.add(poll.tally);
    }

    /// The minutes that began before `before` (all with None), taken out.
    pub fn take(&self, before: Option<Instant>) -> Vec<((String, String, Instant), Minute)> {
        let mut open = self.open.lock().expect("health");
        let Some(before) = before else {
            return std::mem::take(&mut *open).into_iter().collect();
        };
        let (done, kept): (Vec<_>, Vec<_>) = std::mem::take(&mut *open)
            .into_iter()
            .partition(|((_, _, m), _)| *m < before);
        *open = kept.into_iter().collect();
        done
    }
}

fn dropped_json(tally: &Tally) -> String {
    serde_json::to_string(&tally.dropped).expect("a map of counts")
}

fn int(n: u64) -> i32 {
    i32::try_from(n).unwrap_or(i32::MAX)
}

/// Write `minutes`, adding to the rows already there.
pub async fn write(
    client: &Client,
    minutes: &[((String, String, Instant), Minute)],
) -> Result<(), tokio_postgres::Error> {
    if minutes.is_empty() {
        return Ok(());
    }
    let statement = client
        .prepare(
            "INSERT INTO rt.source_health AS h \
                 (source, channel, minute, polls, errors, rows, lag_ms, entities, dropped) \
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) \
             ON CONFLICT (source, channel, minute) DO UPDATE SET \
                 polls = h.polls + excluded.polls, \
                 errors = h.errors + excluded.errors, \
                 rows = h.rows + excluded.rows, \
                 lag_ms = greatest(h.lag_ms, excluded.lag_ms), \
                 entities = h.entities + excluded.entities, \
                 dropped = (SELECT coalesce(jsonb_object_agg(key, total), '{}'::jsonb) \
                            FROM (SELECT key, sum(value::bigint) AS total \
                                  FROM (SELECT * FROM jsonb_each_text(h.dropped) \
                                        UNION ALL \
                                        SELECT * FROM jsonb_each_text(excluded.dropped)) d \
                                  GROUP BY key) s)",
        )
        .await?;
    for ((source, channel, at), m) in minutes {
        let lag_ms = m.lag_ms.map(|l| i32::try_from(l).unwrap_or(i32::MAX));
        client
            .execute(
                &statement,
                &[
                    source,
                    channel,
                    &PgTime(*at),
                    &int(m.polls),
                    &int(m.errors),
                    &int(m.rows),
                    &lag_ms,
                    &int(m.tally.entities),
                    &Jsonb(dropped_json(&m.tally)),
                ],
            )
            .await?;
    }
    Ok(())
}

/// Every minute: write the minutes that are over; once an hour, drop the rows older than
/// [`KEEP_S`]. When the worker stops, write the rest.
pub async fn run_health(
    client: Client,
    health: Arc<Health>,
    clock: crate::fetch::Clock,
    stop: Stop,
    log: Log,
) -> Result<(), HandlerError> {
    let mut last_prune: Option<Instant> = None;
    loop {
        stop.sleep(60.0).await;
        let now = clock();
        let stopping = stop.is_set();
        let done = health.take((!stopping).then(|| minute_of(now)));
        if let Err(error) = write(&client, &done).await {
            log(&format!("source health: {error}"));
        }
        if stopping {
            return Ok(());
        }
        if last_prune.is_none_or(|p| (now - p).total_seconds() >= 3600.0) {
            last_prune = Some(now);
            let cutoff = PgTime(Instant::from_micros(now.micros() - KEEP_S * 1_000_000));
            if let Err(error) = client
                .execute("DELETE FROM rt.source_health WHERE minute < $1", &[&cutoff])
                .await
            {
                log(&format!("source health: {error}"));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(s: i64) -> Instant {
        Instant::from_unix_seconds(1_765_000_000 / 60 * 60 + s)
    }

    #[test]
    fn polls_add_up_by_channel_and_minute() {
        let health = Health::default();
        let mut tally = Tally {
            entities: 5,
            ..Tally::default()
        };
        tally.dropped.insert("kind".into(), 3);
        let ok = Polled {
            lag: TimeDelta::from_micros(120_000),
            failed: false,
            rows: 2,
            tally: &tally,
        };
        let failed = Polled {
            lag: TimeDelta::from_micros(80_000),
            failed: true,
            rows: 0,
            tally: &tally,
        };
        health.poll("mpvnet", "idol", at(1), ok);
        health.poll("mpvnet", "idol", at(31), failed);
        health.poll("mpvnet", "idol", at(61), ok);
        let done = health.take(Some(minute_of(at(61))));
        assert_eq!(done.len(), 1);
        let ((source, channel, minute), m) = &done[0];
        assert_eq!(
            (source.as_str(), channel.as_str(), *minute),
            ("mpvnet", "idol", at(0))
        );
        assert_eq!((m.polls, m.errors, m.rows, m.lag_ms), (2, 1, 2, Some(120)));
        assert_eq!(m.tally.entities, 10);
        assert_eq!(dropped_json(&m.tally), r#"{"kind":6}"#);
        assert_eq!(health.take(None).len(), 1, "the open minute stays");
        assert!(health.take(None).is_empty());
    }
}
