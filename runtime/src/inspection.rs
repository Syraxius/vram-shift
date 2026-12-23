//! Read local model directories only. Neither tensor contents nor names are returned.
use super::*;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::io::{self, BufReader, Take};

const MAX_HEADER: u64 = 64 << 20;
const MAX_TENSORS: u64 = 100_000;

#[derive(serde::Serialize)]
pub struct Report {
    format: &'static str,
    tensors: usize,
    // A naming pattern is a hint, never a prediction of execution order.
    longest_indexed_stack: usize,
    uniform_experts: Option<Experts>,
}

#[derive(serde::Serialize)]
struct Experts {
    layers: u32,
    per_layer: u32,
    active_per_token: u32,
    storage_bytes: u64,
}

impl Report {
    fn new(format: &'static str, names: impl Iterator<Item = String>) -> Self {
        let mut groups = HashMap::<String, HashSet<u32>>::new();
        let mut tensors = 0;
        for name in names {
            tensors += 1;
            let mut prefix = String::new();
            for part in name.split('.') {
                if let Ok(i) = part.parse::<u32>() {
                    groups.entry(prefix).or_default().insert(i);
                    break;
                }
                prefix.push_str(part);
                prefix.push('.');
            }
        }
        let longest_indexed_stack = groups
            .values()
            .filter(|ids| ids.len() > 1 && ids.iter().all(|&i| (i as usize) < ids.len()))
            .map(HashSet::len)
            .max()
            .unwrap_or(0);
        Self {
            format,
            tensors,
            longest_indexed_stack,
            uniform_experts: None,
        }
    }

    pub fn expert_units(&self) -> Result<(u64, u64)> {
        let e = self
            .uniform_experts
            .as_ref()
            .context("Expected a GGUF with uniform routed experts.")?;
        let count = u64::from(e.layers);
        ensure!(count > 0 && e.storage_bytes > 0, "Empty expert directory.");
        Ok((count, e.storage_bytes.div_ceil(count << 20)))
    }

    pub fn layers_for_fit(&self, mib: u64) -> Result<u64> {
        let experts = self
            .uniform_experts
            .as_ref()
            .context("Automatic placement requires a GGUF with uniform routed expert blocks.")?;
        ensure!(
            Some(experts.storage_bytes) == mib.checked_mul(1 << 20),
            "Expert storage differs from the fit log. Check the model and use an unmodified fit."
        );
        Ok(experts.layers.into())
    }
}

pub fn inspect(path: &Path) -> Result<Report> {
    ensure!(
        fs::metadata(path)?.is_file(),
        "Expected a regular model file."
    );
    let file = fs::File::open(path)?;
    let size = file.metadata()?.len();
    let mut r = BufReader::new(file).take(MAX_HEADER);
    let mut first = [0; 8];
    r.read_exact(&mut first)?;
    if first.starts_with(b"GGUF") {
        ensure!(
            first[4..] == 3u32.to_le_bytes(),
            "Expected little-endian GGUF v3."
        );
        gguf(r, size)
    } else {
        let n = u64::from_le_bytes(first);
        ensure!(
            (2..=16 << 20).contains(&n) && size >= 8 + n,
            "Invalid safetensors header length."
        );
        let mut header = vec![0; n as usize];
        r.read_exact(&mut header)?;
        safetensors(&header, size - 8 - n)
    }
}

fn safetensors(header: &[u8], payload: u64) -> Result<Report> {
    ensure!(
        header.first() == Some(&b'{'),
        "Expected a safetensors directory."
    );
    use serde::de::{Deserializer, Error, IgnoredAny, MapAccess, Visitor};
    #[derive(serde::Deserialize)]
    struct Entry {
        dtype: String,
        shape: Vec<u64>,
        data_offsets: [u64; 2],
    }
    struct Directory;
    impl<'de> Visitor<'de> for Directory {
        type Value = (HashSet<String>, Vec<(u64, u64)>);
        fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
            f.write_str("a safetensors directory")
        }
        fn visit_map<M: MapAccess<'de>>(
            self,
            mut map: M,
        ) -> std::result::Result<Self::Value, M::Error> {
            let mut names = HashSet::new();
            let mut ranges = Vec::new();
            while let Some(name) = map.next_key::<String>()? {
                let metadata = name == "__metadata__";
                if name.is_empty() || name.len() > 1024 || !names.insert(name) {
                    return Err(M::Error::custom("Invalid or duplicate key."));
                }
                if metadata {
                    map.next_value::<IgnoredAny>()?;
                    continue;
                }
                let entry: Entry = map.next_value()?;
                let [start, end] = entry.data_offsets;
                if ranges.len() >= MAX_TENSORS as usize
                    || start > end
                    || entry.dtype.is_empty()
                    || entry.shape.len() > 64
                {
                    return Err(M::Error::custom("Invalid tensor directory."));
                }
                ranges.push((start, end));
            }
            names.remove("__metadata__");
            Ok((names, ranges))
        }
    }
    let mut de = serde_json::Deserializer::from_slice(header);
    let (names, mut ranges) = de
        .deserialize_map(Directory)
        .map_err(|_| anyhow::anyhow!("Invalid safetensors directory."))?;
    de.end()?;
    ensure!(!names.is_empty(), "Missing tensor directory.");
    ranges.sort_unstable();
    let mut cursor = 0;
    for (start, end) in ranges {
        ensure!(start == cursor, "Incomplete or overlapping tensor ranges.");
        cursor = end;
    }
    ensure!(cursor == payload, "Incomplete tensor payload.");
    Ok(Report::new("safetensors", names.into_iter()))
}

fn number<const N: usize>(r: &mut impl Read) -> Result<[u8; N]> {
    let mut bytes = [0; N];
    r.read_exact(&mut bytes)?;
    Ok(bytes)
}
fn word(r: &mut impl Read) -> Result<u32> {
    Ok(u32::from_le_bytes(number(r)?))
}
fn wide(r: &mut impl Read) -> Result<u64> {
    Ok(u64::from_le_bytes(number(r)?))
}
fn name(r: &mut impl Read) -> Result<String> {
    let n = wide(r)?;
    ensure!((1..=1024).contains(&n), "Invalid GGUF key length.");
    let mut bytes = vec![0; n as usize];
    r.read_exact(&mut bytes)?;
    Ok(String::from_utf8(bytes)?)
}
fn skip(r: &mut impl Read, n: u64) -> Result<()> {
    ensure!(
        n <= MAX_HEADER && io::copy(&mut r.take(n), &mut io::sink())? == n,
        "Truncated or excessive GGUF value."
    );
    Ok(())
}
fn skip_value(r: &mut impl Read, kind: u32) -> Result<()> {
    let (ty, count) = if kind == 9 {
        (word(r)?, wide(r)?)
    } else {
        (kind, 1)
    };
    if ty == 8 {
        ensure!(count <= 2_000_000, "Excessive string count.");
        for _ in 0..count {
            let n = wide(r)?;
            skip(r, n)?;
        }
        return Ok(());
    }
    let width = match ty {
        0 | 1 | 7 => 1,
        2 | 3 => 2,
        4..=6 => 4,
        10..=12 => 8,
        _ => bail!("Unsupported GGUF metadata type."),
    };
    skip(r, count.checked_mul(width).context("GGUF array overflow.")?)
}

#[derive(PartialEq, Eq)]
struct Tensor {
    shape: Vec<u64>,
    kind: u32,
    bytes: u64,
}
type Block = BTreeMap<String, Tensor>;

fn uniform(
    meta: &HashMap<String, u32>,
    arch: &str,
    blocks: &BTreeMap<u32, Block>,
) -> Option<Experts> {
    let field = |suffix| meta.get(&format!("{arch}.{suffix}")).copied();
    let layers = field("block_count")?;
    let per_layer = field("expert_count")?;
    let active_per_token = field("expert_used_count")?;
    let first = blocks.get(&0)?;
    let split = [
        "ffn_gate_exps.weight",
        "ffn_up_exps.weight",
        "ffn_down_exps.weight",
    ];
    let fused = ["ffn_gate_up_exps.weight", "ffn_down_exps.weight"];
    let has =
        |keys: &[&str]| first.len() == keys.len() && keys.iter().all(|&k| first.contains_key(k));
    if !(1..=4096).contains(&layers)
        || layers as usize != blocks.len()
        || !(1..per_layer).contains(&active_per_token)
        || !(has(&split) || has(&fused))
        || first
            .values()
            .any(|t| t.shape.len() != 3 || t.shape[2] != u64::from(per_layer))
        || (1..layers).any(|i| blocks.get(&i) != Some(first))
    {
        return None;
    }
    let storage_bytes = first.values().map(|t| t.bytes).sum::<u64>() * u64::from(layers);
    Some(Experts {
        layers,
        per_layer,
        active_per_token,
        storage_bytes,
    })
}

fn gguf(mut r: Take<impl Read>, size: u64) -> Result<Report> {
    let count = wide(&mut r)?;
    let fields = wide(&mut r)?;
    ensure!(
        (1..=MAX_TENSORS).contains(&count) && fields <= 8192,
        "Invalid GGUF counts."
    );
    let mut seen = HashSet::new();
    let mut meta = HashMap::new();
    let mut arch = String::new();
    for _ in 0..fields {
        let key = name(&mut r)?;
        ensure!(seen.insert(key.clone()), "Duplicate GGUF key.");
        let kind = word(&mut r)?;
        match key.as_str() {
            "general.architecture" if kind == 8 => arch = name(&mut r)?,
            "split.count" => {
                let parts = match kind {
                    2 => u32::from(u16::from_le_bytes(number(&mut r)?)),
                    4 => word(&mut r)?,
                    _ => bail!("Invalid GGUF split count."),
                };
                ensure!(parts == 1, "Use an unsplit GGUF.");
            }
            "general.alignment" if kind != 4 => bail!("Invalid GGUF alignment."),
            _ if kind == 4 => {
                meta.insert(key, word(&mut r)?);
            }
            _ => skip_value(&mut r, kind)?,
        }
    }
    let align = u64::from(*meta.get("general.alignment").unwrap_or(&32));
    ensure!(
        align.is_power_of_two() && align >= 8,
        "Invalid GGUF alignment."
    );
    let mut directory = BTreeMap::new();
    let mut names = HashSet::new();
    for _ in 0..count {
        let key = name(&mut r)?;
        ensure!(names.insert(key.clone()), "Duplicate tensor.");
        let dims = word(&mut r)?;
        ensure!((1..=4).contains(&dims), "Invalid GGUF rank.");
        let shape = (0..dims)
            .map(|_| wide(&mut r))
            .collect::<Result<Vec<_>>>()?;
        ensure!(!shape.contains(&0), "Empty GGUF dimension.");
        let kind = word(&mut r)?;
        let offset = wide(&mut r)?;
        ensure!(
            offset.is_multiple_of(align) && directory.insert(offset, (key, shape, kind)).is_none(),
            "Invalid tensor offset."
        );
    }
    let data = (MAX_HEADER - r.limit()).next_multiple_of(align);
    let mut end = size.checked_sub(data).context("Missing tensor payload.")?;
    let mut blocks = BTreeMap::<u32, Block>::new();
    let mut complete = true;
    for (start, (key, shape, kind)) in directory.into_iter().rev() {
        ensure!(start < end, "Out-of-bounds tensor.");
        let bytes = end - start;
        end = start;
        if !key.ends_with("_exps.weight") {
            continue;
        }
        let Some((index, role)) = key.strip_prefix("blk.").and_then(|s| s.split_once('.')) else {
            complete = false;
            continue;
        };
        let Ok(i) = index.parse::<u32>() else {
            complete = false;
            continue;
        };
        complete &= blocks
            .entry(i)
            .or_default()
            .insert(role.to_owned(), Tensor { shape, kind, bytes })
            .is_none();
    }
    ensure!(end == 0, "Missing first tensor.");
    let mut report = Report::new("gguf", names.into_iter());
    if complete && !arch.is_empty() {
        report.uniform_experts = uniform(&meta, &arch, &blocks);
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn read(bytes: &[u8]) -> Result<Report> {
        let mut file = tempfile::NamedTempFile::new()?;
        file.write_all(bytes)?;
        inspect(file.path())
    }
    fn key(v: &mut Vec<u8>, text: &str) {
        v.extend((text.len() as u64).to_le_bytes());
        v.extend(text.as_bytes());
    }
    fn model(mixed: bool) -> Vec<u8> {
        let mut v = b"GGUF\x03\0\0\0".to_vec();
        v.extend(4u64.to_le_bytes());
        v.extend(5u64.to_le_bytes());
        key(&mut v, "general.architecture");
        v.extend(8u32.to_le_bytes());
        key(&mut v, "unknown");
        key(&mut v, "vocab");
        v.extend(9u32.to_le_bytes());
        v.extend(8u32.to_le_bytes());
        v.extend(1u64.to_le_bytes());
        key(&mut v, "ignored");
        for (name, n) in [
            ("block_count", 2u32),
            ("expert_count", 4),
            ("expert_used_count", 1),
        ] {
            key(&mut v, &format!("unknown.{name}"));
            v.extend(4u32.to_le_bytes());
            v.extend(n.to_le_bytes());
        }
        for i in 0..4u64 {
            let op = if i % 2 == 0 { "gate_up" } else { "down" };
            key(&mut v, &format!("blk.{}.ffn_{op}_exps.weight", i / 2));
            v.extend(3u32.to_le_bytes());
            for dim in [128u64, 128, 4] {
                v.extend(dim.to_le_bytes());
            }
            v.extend(u32::from(mixed && i == 2).to_le_bytes());
            v.extend((i << 18).to_le_bytes());
        }
        v.resize(v.len().next_multiple_of(32) + (1 << 20), 0);
        v
    }
    #[test]
    fn only_uniform_layers_and_matching_fit() -> Result<()> {
        let bytes = model(false);
        let report = read(&bytes)?;
        assert_eq!(report.longest_indexed_stack, 2);
        assert_eq!(report.layers_for_fit(1)?, 2);
        assert!(report.layers_for_fit(2).is_err());
        assert!(read(&model(true))?.uniform_experts.is_none());
        for n in [0, 8, 23, 80, 180, 300, 500] {
            assert!(read(&bytes[..n]).is_err());
        }
        let mut bad = bytes;
        bad[8..16].fill(255);
        assert!(read(&bad).is_err());
        Ok(())
    }
    #[test]
    fn tensor_directory_has_no_placement_or_identifiers() -> Result<()> {
        let s = r#"{"private.0.a":{"dtype":"U8","shape":[2],"data_offsets":[0,2]},"private.1.a":{"dtype":"U8","shape":[2],"data_offsets":[2,4]}}"#;
        let mut bytes = (s.len() as u64).to_le_bytes().to_vec();
        bytes.extend(s.as_bytes());
        bytes.extend([0; 4]);
        let report = read(&bytes)?;
        assert_eq!(report.longest_indexed_stack, 2);
        assert!(report.layers_for_fit(1).is_err());
        assert!(!serde_json::to_string(&report)?.contains("private"));
        assert!(read(&bytes[..bytes.len() - 1]).is_err());
        assert!(safetensors(s.replace("[2,4]", "[1,4]").as_bytes(), 4).is_err());
        assert!(read(&[255; 8]).is_err());
        assert!(safetensors(s.replace("private.1", "private.0").as_bytes(), 4).is_err());
        Ok(())
    }
}
