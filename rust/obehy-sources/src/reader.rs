//! Format readers, bytes to values: JSON ([`json`]), XML ([`xml`], as the same values) and
//! GTFS-RT ([`gtfs_rt`], protobuf).

pub mod gtfs_rt;
pub mod json;
pub mod xml;
