//! The wire format is shared with the existing native CUDA gate.
use super::*;
#[derive(Default, Debug, Clone, Copy)]
pub struct Report {
    pub layout: (u64, u64, u64),
    pub idle: u64,
    pub tracked: u64,
    pub pinned: u64,
    pub moved: u64,
    pub compared: u64,
    pub unchanged: u64,
    pub zeros: u64,
    pub filled: u64,
    pub delta: u64,
    pub checked: u64,
    pub early: u64,
    pub remote: u64,
    pub host: u64,
    pub disk: u64,
    // Real free and total MiB from a quiescent worker, never its virtual budget.
    pub room: Option<(u64, u64)>,
}
impl Report {
    pub fn parse(s: &str, kind: &str, epoch: u64, cap: u64) -> Result<Self> {
        let mut fields = s.split_ascii_whitespace();
        ensure!(
            s.len() <= 256 && fields.next() == Some(kind),
            "Unexpected gate response."
        );
        let f = fields
            .map(|w| {
                ensure!(
                    w.len() <= 20 && w.bytes().all(|b| b.is_ascii_digit()),
                    "Invalid counter."
                );
                Ok(w.parse::<u64>()?)
            })
            .collect::<Result<Vec<_>>>()?;
        ensure!(
            (matches!(f.len(), 8 | 10 | 11)
                || matches!(
                    (kind, f.len()),
                    ("status", 13)
                        | ("drained", 13 | 15)
                        | ("copied", 16 | 17)
                        | ("restored", 14..=16)
                        | ("backed", 12)
                ))
                && f[0] == epoch,
            "Stale or incomplete gate response."
        );
        let (blocks, bytes, charge) = (f[1], f[2], f[3]);
        ensure!(
            blocks <= 4096
                && blocks <= bytes
                && bytes <= charge
                && charge <= cap
                && (blocks > 0 || charge == 0),
            "Invalid gate layout."
        );
        let (tracked, pinned) = if f.len() >= 10 {
            ensure!(
                charge <= f[8] && f[8] <= cap && f[9] <= f[8],
                "Invalid retained memory."
            );
            (f[8], f[9])
        } else {
            (0, 0)
        };
        let mut moved = bytes;
        if f.len() >= 11 {
            ensure!(
                f[10] <= bytes && (kind == "copied" || f[10] == 0),
                "Invalid transfer size."
            );
            if kind == "copied" {
                moved = f[10]
            }
        }
        let room = if kind == "drained" && f.len() >= 13 {
            ensure!(
                f[11] <= f[12] && f[12] <= u32::MAX as u64,
                "Invalid device sample."
            );
            Some((f[11], f[12]))
        } else {
            None
        };
        let mut r = Self {
            room,
            layout: (blocks, bytes, charge),
            idle: f[6],
            tracked,
            pinned,
            moved,
            ..Self::default()
        };
        if matches!(
            (kind, f.len()),
            ("backed", 12) | ("restored", 15) | ("copied", 17)
        ) {
            r.disk = *f.last().unwrap();
            ensure!(
                r.disk <= bytes && r.disk.is_multiple_of(2 << 20),
                "Invalid backing length."
            );
        }
        if matches!(
            (kind, f.len()),
            ("status", 13) | ("drained", 15) | ("restored", 16)
        ) {
            if kind == "restored" {
                r.remote = f[15];
                ensure!(
                    r.remote > 0 && f[11..15] == [0; 4],
                    "Ambiguous remote restore."
                );
            } else {
                r.remote = f[f.len() - 2];
                r.host = f[f.len() - 1];
                ensure!(r.host <= 16384 << 20, "Invalid host extension.");
            }
            ensure!(
                r.remote <= bytes.min(pinned).min(256 << 20) && r.remote.is_multiple_of(2 << 20),
                "Invalid remote backing."
            );
            if kind == "restored" {
                r.moved -= r.remote;
            }
        }
        if kind == "copied" && f.len() >= 16 {
            let (compared, same, zeros, filled, delta) = (f[11], f[12], f[13], f[14], f[15]);
            ensure!(
                same <= compared
                    && compared <= bytes
                    && zeros <= bytes
                    && filled <= zeros
                    && delta <= same
                    && filled + delta <= bytes - moved,
                "Invalid save accounting."
            );
            r.compared = compared;
            r.unchanged = same;
            r.zeros = zeros;
            r.filled = filled;
            r.delta = delta;
        } else if kind == "restored" && f.len() >= 14 {
            ensure!(
                f[11] <= bytes && f[12] <= bytes && f[13] <= bytes,
                "Invalid restore accounting."
            );
            r.checked = f[11];
            r.early = f[12];
            r.filled = f[13];
            r.moved -= r.filled;
        }
        Ok(r)
    }
}

/// A rolling reply echoes both the worker epoch and the cumulative MiB
/// watermark. An old ack may never advance a different window.
pub fn window_reply(line: &str, kind: &str, epoch: u64, mib: u64) -> Result<u64> {
    ensure!((1..=20480).contains(&mib), "Invalid transfer window.");
    let bytes = line
        .trim_end()
        .strip_prefix(&format!("{kind} {epoch} {mib} "))
        .context("Unexpected transfer window.")?;
    ensure!(
        bytes.bytes().all(|b| b.is_ascii_digit()),
        "Malformed window."
    );
    let n = bytes.parse::<u64>()?;
    ensure!(n <= mib << 20, "Transfer exceeds window.");
    Ok(n)
}

pub fn prefix_reply(line: &str, kind: &str, epoch: u64, limit: u64) -> Result<u64> {
    let parts = line.split_ascii_whitespace().collect::<Vec<_>>();
    ensure!(
        parts.len() == 3
            && parts[0] == kind
            && parts[1] == epoch.to_string()
            && parts[2].bytes().all(|c| c.is_ascii_digit()),
        "Invalid prefix report."
    );
    let span = parts[2].parse::<u64>()?;
    ensure!(span <= limit, "Unbacked prefix.");
    Ok(span)
}

/// Reserve the entire incoming cap, one context and an extra pressure
/// margin. A missing sample, small fixture or unsupported configuration
/// follows the original full-copy path.
pub fn retention_plan(report: Report, cap_mib: u64) -> Option<(u64, u64, u64)> {
    let (free, total) = report.room?;
    let movable = report.layout.2.checked_sub(report.remote)? >> 20;
    if movable < 64 || total < movable || !(256..=20480).contains(&cap_mib) {
        return None;
    }
    let need = cap_mib + 1024 + (total / 32).max(512);
    let free = free.min(total - movable);
    (free + movable > need).then_some((free, movable, need))
}

pub fn retained_span(before: Report, after: Report, limit_mib: u64) -> Result<u64> {
    let (a, b, c) = before.layout;
    let (x, y, z) = after.layout;
    ensure!(
        before.tracked == after.tracked
            && before.pinned == after.pinned
            && x <= a
            && y <= b
            && z <= c
            && c - z <= limit_mib << 20
            && b - y <= c - z
            && a - x <= b - y
            && ((x == a) == (z == c)),
        "Retained layout mismatch."
    );
    Ok(c - z)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn windows_are_absolute_and_ordered() {
        assert_eq!(
            window_reply("loaded 3 512 536870912", "loaded", 3, 512).unwrap(),
            512 << 20
        );
        for line in [
            "loaded 2 512 0",
            "loaded 3 256 1",
            "loaded 3 512 536870913",
            "windowed 3 512 0",
            "loaded 3 512 1 2",
        ] {
            assert!(window_reply(line, "loaded", 3, 512).is_err());
        }
    }
    #[test]
    fn retention_limits_and_stale_layouts() {
        let line = "drained 3 2 134217728 134217728 1 1 0 0 134217728 0 0 1984 8192";
        let mut r = Report::parse(line, "drained", 3, 256 << 20).unwrap();
        assert_eq!(retention_plan(r, 512), Some((1984, 128, 2048)));
        assert_eq!(retention_plan(r, 576), None);
        assert!(Report::parse(&line.replace("drained", "status"), "status", 3, 256 << 20).is_err());
        assert!(Report::parse(&line.replace("1984", "9000"), "drained", 3, 256 << 20).is_err());
        let mut reduced = r;
        reduced.layout = (1, 64 << 20, 64 << 20);
        assert_eq!(retained_span(r, reduced, 64).unwrap(), 64 << 20);
        assert!(retained_span(r, reduced, 63).is_err());
        assert!(retained_span(reduced, r, 128).is_err());
        r.room = None;
        assert!(retention_plan(r, 512).is_none());
    }
    #[test]
    fn prefix_is_bound_to_peer_epoch_and_released_span() {
        for kind in ["preloaded", "spilled"] {
            let parse = |s: &str| prefix_reply(s, kind, 7, 640);
            assert_eq!(parse(&format!("{kind} 7 640")).unwrap(), 640);
            for tail in ["6 0", "7 641", "7 +1", "7 0 x", "7 -1"] {
                assert!(parse(&format!("{kind} {tail}")).is_err());
            }
        }
    }

    #[test]
    fn tile_counters_cannot_exceed_payload_or_double_count_savings() {
        let save = |s: &str| {
            Report::parse(
                &format!("copied 4 3 100 120 0 1 0 0 120 0 20 {s}"),
                "copied",
                4,
                256,
            )
        };
        let r = save("80 60 40 30 50").unwrap();
        assert_eq!((r.unchanged, r.filled, r.delta), (60, 30, 50));
        for bad in [
            "101 20 0 0 0",
            "30 40 20 20 0",
            "80 60 40 30 51",
            "80 50 10 11 10",
            "80 30 0 0 31",
        ] {
            assert!(save(bad).is_err());
        }
        let load = |s: &str| {
            Report::parse(
                &format!("restored 5 3 100 120 0 1 0 0 120 0 0 {s}"),
                "restored",
                5,
                256,
            )
        };
        let r = load("80 30 20").unwrap();
        assert_eq!((r.checked, r.early, r.moved), (80, 30, 80));
        assert_eq!(load("0 0 0 0").unwrap().disk, 0);
        for bad in ["101 0 0", "0 101 0", "0 0 101", "0 0 0 0 0", "0 0 0 1"] {
            assert!(load(bad).is_err());
        }
    }

    #[test]
    fn remote_bytes_never_inflate_reclaimable_vram() {
        let cap = 256 << 20;
        let base = "7 2 134217728 134217728 0 0 0 0 134217728 67108864 0";
        let restored = |s: &str| Report::parse(&format!("restored {base} {s}"), "restored", 7, cap);
        let r = restored("0 0 0 0 67108864").unwrap();
        assert_eq!((r.remote, r.moved, r.disk), (64 << 20, 64 << 20, 0));
        for bad in [
            "0 0 0 0 1",
            "0 0 0 0 69206016",
            "1 0 0 0 67108864",
            "0 0 0 1 0",
        ] {
            assert!(restored(bad).is_err());
        }
        let d = Report::parse(
            &format!("drained {base} 4096 8192 67108864 134217728"),
            "drained",
            7,
            cap,
        )
        .unwrap();
        assert_eq!(retention_plan(d, 1024).unwrap().1, 64);
        assert_eq!(d.host, 128 << 20);
        let status = |end: &str| Report::parse(&format!("status {base} {end}"), "status", 7, cap);
        assert_eq!(status("0 134217728").unwrap().host, 128 << 20);
        assert!(status("0 17179869185").is_err());
        assert!(status("134217728 0").is_err());
    }
    #[test]
    fn deferred_file_reports_are_epoch_and_tile_bound() {
        let report = |suffix: &str| {
            Report::parse(
                &format!("backed 9 1 2097153 4194304 0 0 0 0 4194304 0 0 {suffix}"),
                "backed",
                9,
                4194304,
            )
        };
        assert_eq!(report("2097152").unwrap().disk, 2 << 20);
        for value in ["2097153", "4194304", "2097152 0"] {
            assert!(report(value).is_err());
        }
    }

    #[test]
    fn reports() {
        let valid = "copied 12 2 32 64 0 0 45 0 96 64 24";
        let r = Report::parse(valid, "copied", 12, 100).unwrap();
        assert_eq!(
            (r.layout, r.idle, r.tracked, r.pinned, r.moved),
            ((2, 32, 64), 45, 96, 64, 24)
        );
        for (from, to) in [
            ("12", "11"),
            ("12", "+12"),
            ("32", "65"),
            ("24", "33"),
            ("96", "63"),
            ("96", "101"),
            (" 2 ", " 0 "),
            (" 2 ", " 4097 "),
            (" 45 ", " -1 "),
            (" 45 ", " 18446744073709551616 "),
            (" 24", " 24 0"),
        ] {
            assert!(Report::parse(&valid.replace(from, to), "copied", 12, 100).is_err());
        }
        assert!(Report::parse(&valid.replace("copied", "restored"), "restored", 12, 100).is_err());
    }
}
