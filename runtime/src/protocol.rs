//! The wire format is shared with the existing native CUDA gate.
use super::*;
#[derive(Default, Debug, Clone, Copy)]
pub struct Report {
    pub layout: (u64, u64, u64),
    pub idle: u64,
    pub tracked: u64,
    pub pinned: u64,
    pub moved: u64,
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
            matches!(f.len(), 8 | 10 | 11) && f[0] == epoch,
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
        if f.len() == 11 {
            ensure!(
                f[10] <= bytes && (kind == "copied" || f[10] == 0),
                "Invalid transfer size."
            );
            if kind == "copied" {
                moved = f[10]
            }
        }
        Ok(Self {
            layout: (blocks, bytes, charge),
            idle: f[6],
            tracked,
            pinned,
            moved,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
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
