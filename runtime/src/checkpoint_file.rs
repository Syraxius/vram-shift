//! Optional background matching for single-device Linux checkpoints.
//! Use an already verity-protected inode. A normal read-only descriptor
//! or an advisory lock would still allow another process to change bytes.
use super::TILE;
use crate::*;
use std::{
    fs::File,
    os::{
        fd::AsRawFd,
        unix::fs::{FileExt, OpenOptionsExt},
    },
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc, Mutex,
    },
    thread::{self, JoinHandle},
};

pub(super) enum Tile {
    Zero,
    Ram(Vec<u8>),
    Sparse(u32, Vec<u8>),
    File(u64),
}
type Image = Vec<Tile>;
pub(super) struct FileStore {
    file: Arc<File>,
    threshold: u64,
    job: Option<JoinHandle<MatchIndex>>,
    index: MatchIndex,
    parked: Arc<Mutex<Image>>,
    stop: Arc<AtomicBool>,
}
impl FileStore {
    pub(super) fn open(path: &str, threshold: u64) -> Result<Self> {
        let file = fs::OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(path)?;
        let meta = file.metadata()?;
        ensure!(
            meta.is_file() && (TILE as u64..=64 << 30).contains(&meta.len()),
            "Expected a local model file between 2 MiB and 64 GiB."
        );
        // FS_IOC_GETFLAGS on x86-64 Linux. Do not enable verity or change attributes.
        let mut flags = 0i64;
        ensure!(
            unsafe { libc::ioctl(file.as_raw_fd(), 0x80086601, &mut flags) } == 0
                && flags & 0x00100000 != 0,
            "Linux backing requires an existing fs-verity file."
        );
        Ok(Self {
            file: Arc::new(file),
            index: MatchIndex::default(),
            threshold,
            job: None,
            parked: Default::default(),
            stop: Default::default(),
        })
    }

    pub(super) fn start(&mut self, chunks: &mut Image) {
        if self.job.is_some() || chunks.is_empty() || !host::ram().is_ok_and(|n| n < self.threshold)
        {
            return;
        }
        self.stop.store(false, Ordering::Release);
        let stop = self.stop.clone();
        let file = self.file.clone();
        let image = self.parked.clone();
        let mut data = self.parked.lock().unwrap();
        *data = std::mem::take(chunks);
        // Only the matcher owns the index until join. Losing hints on
        // thread-creation failure is harmless. The image stays recoverable.
        let mut index = std::mem::take(&mut self.index);
        match thread::Builder::new().spawn(move || {
            let mut image = image.lock().unwrap();
            let _ = match_file(&file, &mut image, &stop, &mut index);
            index
        }) {
            Ok(job) => self.job = Some(job),
            Err(_) => *chunks = std::mem::take(&mut *data),
        }
    }
    pub(super) fn join(&mut self, chunks: &mut Image) -> Result<()> {
        if let Some(job) = self.job.take() {
            self.stop.store(true, Ordering::Release);
            self.index = job
                .join()
                .map_err(|_| anyhow::anyhow!("File matcher failed."))?;
            *chunks = std::mem::take(
                &mut *self
                    .parked
                    .lock()
                    .map_err(|_| anyhow::anyhow!("Lost parked data."))?,
            );
        }
        Ok(())
    }

    // Two bounded read queues. The consumer uses checkpoint order, even
    // when the second pread finishes first. No shared file position.
    pub(super) fn readers(&self, chunks: &[Tile]) -> Result<Readers> {
        let mut readers = Readers::default();
        for lane in 0..2 {
            let requests: Vec<_> = chunks
                .iter()
                .enumerate()
                .skip(lane)
                .step_by(2)
                .filter_map(|(i, t)| {
                    if let Tile::File(pos) = t {
                        Some((i, *pos))
                    } else {
                        None
                    }
                })
                .collect();
            let (tx, rx) = mpsc::sync_channel(1);
            let (recycle, spare) = mpsc::sync_channel::<Vec<u8>>(1);
            readers.recycle.push(recycle);
            let file = self.file.clone();
            readers.inputs.push(rx);
            if requests.is_empty() {
                continue;
            }
            readers.jobs.push(thread::Builder::new().spawn(move || {
                for (i, pos) in requests {
                    // The reader fills every byte before publication. Never
                    // wait for a spare on cancellation or a slow consumer.
                    let mut data = spare.try_recv().unwrap_or_else(|_| vec![0; TILE]);
                    let result = file
                        .read_exact_at(&mut data, pos)
                        .or_else(|_| file.read_exact_at(&mut data, pos))
                        .map(|()| (i, data));
                    if tx.send(result).is_err() {
                        break;
                    }
                }
            })?);
        }
        Ok(readers)
    }
}
impl Drop for FileStore {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
        if let Some(job) = self.job.take() {
            let _ = job.join();
        }
    }
}

type ReadResult = std::io::Result<(usize, Vec<u8>)>;

#[derive(Default)]
pub(super) struct Readers {
    inputs: Vec<mpsc::Receiver<ReadResult>>,
    jobs: Vec<JoinHandle<()>>,
    recycle: Vec<mpsc::SyncSender<Vec<u8>>>,
}
impl Readers {
    pub(super) fn read(&self, i: usize, n: usize, consume: impl FnOnce(&[u8])) -> Result<()> {
        ensure!(n == TILE, "Invalid file tile length.");
        let (j, data) = self.inputs[i % 2].recv()??;
        ensure!(
            i == j && data.len() == n,
            "Invalid or out-of-order disk tile."
        );
        consume(&data);
        // CUDA owns the independent pinned destination from here on.
        let _ = self.recycle[i % 2].try_send(data);
        Ok(())
    }

    #[cfg(test)]
    fn read_into(&self, i: usize, dst: &mut [u8]) -> Result<()> {
        self.read(i, dst.len(), |data| dst.copy_from_slice(data))
    }
}
impl Drop for Readers {
    fn drop(&mut self) {
        self.inputs.clear();
        for job in self.jobs.drain(..) {
            let _ = job.join();
        }
    }
}

const STRIDE: usize = 128 << 10;
fn key(bytes: &[u8]) -> u64 {
    let word = |i: usize| u64::from_ne_bytes(bytes[i..i + 8].try_into().unwrap());
    word(0) ^ word(79).rotate_left(11) ^ word(341).rotate_left(21) ^ word(811).rotate_left(43)
}
// Per open verity-protected file. These offsets only suggest where to look.
// No device pointers or snapshot contents survive in the index.
#[derive(Default)]
struct MatchIndex {
    anchors: std::collections::HashMap<u64, u64>,
    indexed: u64,
    hints: Vec<Option<u64>>,
}

fn match_file(
    file: &File,
    chunks: &mut [Tile],
    stop: &AtomicBool,
    index: &mut MatchIndex,
) -> Result<()> {
    if stop.load(Ordering::Acquire)
        || !chunks
            .iter()
            .any(|c| matches!(c, Tile::Ram(b) if b.len() == TILE))
    {
        return Ok(());
    }
    let size = file.metadata()?.len();
    let last = size
        .checked_sub(TILE as u64)
        .context("Backing file too short.")?;
    let mut window = vec![0; TILE];
    // Resume at a complete tile after cancellation. A failed read neither
    // advances the cursor nor changes any authoritative storage.
    while index.indexed <= last {
        if stop.load(Ordering::Acquire) {
            return Ok(());
        }
        let base = index.indexed;
        file.read_exact_at(&mut window, base)?;
        index.anchors.try_reserve(TILE / STRIDE)?;
        for j in (0..TILE).step_by(STRIDE) {
            index
                .anchors
                .entry(key(&window[j..]))
                .or_insert(base + j as u64);
        }
        index.indexed += TILE as u64;
    }
    index
        .hints
        .try_reserve(chunks.len().saturating_sub(index.hints.len()))?;
    index.hints.resize(chunks.len(), None);
    let mut next = None;
    for (i, chunk) in chunks.iter_mut().enumerate() {
        if stop.load(Ordering::Acquire) {
            break;
        }
        let Tile::Ram(data) = chunk else {
            next = None;
            continue;
        };
        if data.len() != TILE {
            next = None;
            continue;
        }
        let candidates = (0..STRIDE)
            .step_by(8)
            .filter_map(|j| index.anchors.get(&key(&data[j..]))?.checked_sub(j as u64));
        let mut tried = [u64::MAX; 4];
        let mut used = 0;
        for offset in index.hints[i]
            .take()
            .into_iter()
            .chain(next.take())
            .chain(candidates)
        {
            if offset > last || tried[..used].contains(&offset) {
                continue;
            }
            if stop.load(Ordering::Acquire) {
                return Ok(());
            }
            tried[used] = offset;
            used += 1;
            if file.read_exact_at(&mut window, offset).is_ok() && window == *data {
                *chunk = Tile::File(offset);
                index.hints[i] = Some(offset);
                next = Some(offset + TILE as u64);
                break;
            }
            if used == tried.len() {
                break;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    // A bounded CPU-only comparison. Use --release --ignored --nocapture.
    #[test]
    #[ignore = "manual checkpoint storage benchmark"]
    fn storage_costs() {
        use std::hint::black_box;
        let mut file = tempfile::NamedTempFile::new().unwrap();
        for i in 1..=32 {
            file.write_all(&vec![i; TILE]).unwrap();
        }
        let stop = AtomicBool::new(false);
        let mut hot = MatchIndex::default();
        let zeros = vec![0u8; TILE];
        for round in 0..=10 {
            for variant in 0..2 {
                let cold = (round + variant) % 2 == 0;
                let mut fresh = MatchIndex::default();
                let mut chunks = vec![Tile::Ram(vec![20; TILE]), Tile::Ram(vec![21; TILE])];
                let index = if cold { &mut fresh } else { &mut hot };
                let start = Instant::now();
                match_file(file.as_file(), &mut chunks, &stop, index).unwrap();
                let elapsed = start.elapsed().as_micros();
                assert!(matches!(chunks[0], Tile::File(n) if n == (19*TILE) as u64));
                assert!(matches!(chunks[1], Tile::File(n) if n == (20*TILE) as u64));
                let start = Instant::now();
                for _ in 0..32 {
                    let bytes = black_box(zeros.as_slice());
                    let zero = if cold {
                        bytes.iter().all(|&v| v == 0)
                    } else {
                        super::super::all_zero(bytes)
                    };
                    assert!(black_box(zero));
                }
                if round > 0 {
                    println!(
                        "storage {round} {cold} {elapsed} {}",
                        start.elapsed().as_micros()
                    );
                }
            }
        }
    }

    #[test]
    fn warm_index_checks_moved_and_changed_tiles() {
        let mut file = tempfile::NamedTempFile::new().unwrap();
        let mut chunks = vec![Tile::Zero, Tile::Ram(vec![0; 11])];
        let mut index = MatchIndex::default();
        let stop = AtomicBool::new(false);
        let a = vec![0x13; TILE];
        let b = vec![0xac; TILE];
        file.write_all(&a).unwrap();
        file.write_all(&b).unwrap();
        match_file(file.as_file(), &mut chunks, &stop, &mut index).unwrap();
        assert_eq!(index.indexed, 0);
        chunks = vec![Tile::Ram(a.clone()), Tile::Ram(b.clone())];
        match_file(file.as_file(), &mut chunks, &stop, &mut index).unwrap();
        assert_eq!(index.hints, [Some(0), Some(TILE as u64)]);
        // Model a stale hint, duplicate anchor and a collision in the last byte.
        let mut dirty = b.clone();
        dirty[TILE - 1] ^= 1;
        chunks = vec![Tile::Ram(b), Tile::Ram(dirty), Tile::Ram(a)];
        match_file(file.as_file(), &mut chunks, &stop, &mut index).unwrap();
        assert_eq!(index.indexed, (2 * TILE) as u64);
        assert_eq!(index.hints, [Some(TILE as u64), None, Some(0)]);
        assert!(matches!(chunks[1], Tile::Ram(_)));
        // Simulate cancellation after indexing the first tile. Resume at the
        // second while preserving a previously acquired first-tile anchor.
        index.indexed = TILE as u64;
        index.anchors.retain(|_, pos| *pos < TILE as u64);
        index.hints.clear();
        chunks = vec![Tile::Ram(vec![0xac; TILE]), Tile::Ram(vec![0x13; TILE])];
        match_file(file.as_file(), &mut chunks, &stop, &mut index).unwrap();
        assert_eq!(index.hints, [Some(TILE as u64), Some(0)]);
    }

    #[test]
    fn zero_detection_includes_scalar_tails() {
        for n in [0, 1, 65535, 65536, 65537, TILE - 1, TILE] {
            let mut data = vec![0; n];
            assert!(super::super::all_zero(&data));
            if n > 0 {
                data[n - 1] = 1;
                assert!(!super::super::all_zero(&data));
            }
        }
    }

    #[test]
    fn file_matches_are_exact_and_bounded() {
        let mut file = tempfile::NamedTempFile::new().unwrap();
        let mut a = vec![7; TILE];
        let mut b = vec![8; TILE];
        a[0] = 1;
        b[0] = 2;
        file.write_all(&a).unwrap();
        file.write_all(&b).unwrap();
        assert!(FileStore::open(file.path().to_str().unwrap(), 8192).is_err());
        let mut changed = a.clone();
        changed[TILE - 1] = 5;
        let mut chunks = vec![
            Tile::Ram(a.clone()),
            Tile::Ram(b.clone()),
            Tile::Ram(changed),
        ];
        let mut index = MatchIndex::default();
        match_file(
            file.as_file(),
            &mut chunks,
            &AtomicBool::new(true),
            &mut index,
        )
        .unwrap();
        assert_eq!(index.indexed, 0);
        assert!(matches!(chunks[0], Tile::Ram(_)));
        match_file(
            file.as_file(),
            &mut chunks,
            &AtomicBool::new(false),
            &mut index,
        )
        .unwrap();
        assert!(
            matches!(chunks[0], Tile::File(0))
                && matches!(chunks[1], Tile::File(_))
                && matches!(chunks[2], Tile::Ram(_))
        );
        let backing = FileStore {
            file: Arc::new(file.reopen().unwrap()),
            index: MatchIndex::default(),
            threshold: u64::MAX,
            job: None,
            parked: Default::default(),
            stop: Default::default(),
        };
        let readers = backing.readers(&chunks).unwrap();
        let mut buf = vec![0; TILE];
        assert!(readers.read_into(1, &mut buf[..TILE - 1]).is_err());
        readers.read_into(1, &mut buf).unwrap();
        assert_eq!(buf, b);
        readers.read_into(0, &mut buf).unwrap();
        assert_eq!(buf, a);
        let many: Vec<_> = (0..20)
            .map(|i| Tile::File(if i % 3 == 0 { 0 } else { TILE as u64 }))
            .collect();
        let repeated = backing.readers(&many).unwrap();
        for i in 0..many.len() {
            repeated.read_into(i, &mut buf).unwrap();
            assert_eq!(&buf, if i % 3 == 0 { &a } else { &b });
        }
        // Drop with both producer queues full. Join cannot require a spare.
        drop(backing.readers(&many).unwrap());
        file.as_file().set_len(0).unwrap();
        assert!(backing
            .readers(&chunks)
            .unwrap()
            .read_into(0, &mut buf)
            .is_err());
    }
}
