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
    File(u64),
}
type Image = Vec<Tile>;
pub(super) struct FileStore {
    file: Arc<File>,
    threshold: u64,
    job: Option<JoinHandle<()>>,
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
        match thread::Builder::new().spawn(move || {
            let mut image = image.lock().unwrap();
            let _ = match_file(&file, &mut image, &stop);
        }) {
            Ok(job) => self.job = Some(job),
            Err(_) => *chunks = std::mem::take(&mut *data),
        }
    }
    pub(super) fn join(&mut self, chunks: &mut Image) -> Result<()> {
        if let Some(job) = self.job.take() {
            self.stop.store(true, Ordering::Release);
            job.join()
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
            let file = self.file.clone();
            readers.inputs.push(rx);
            if requests.is_empty() {
                continue;
            }
            readers.jobs.push(thread::Builder::new().spawn(move || {
                for (i, pos) in requests {
                    let mut data = vec![0; TILE];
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

#[derive(Default)]
pub(super) struct Readers {
    inputs: Vec<mpsc::Receiver<std::io::Result<(usize, Vec<u8>)>>>,
    jobs: Vec<JoinHandle<()>>,
}
impl Readers {
    pub(super) fn read(&self, i: usize) -> Result<Vec<u8>> {
        let (j, data) = self.inputs[i % 2].recv()??;
        ensure!(i == j, "Out-of-order disk tile.");
        Ok(data)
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
fn match_file(file: &File, chunks: &mut [Tile], stop: &AtomicBool) -> Result<()> {
    let mut index = std::collections::HashMap::new();
    let mut window = vec![0; TILE];
    let size = file.metadata()?.len();
    for base in (0..=size - TILE as u64).step_by(TILE) {
        if stop.load(Ordering::Acquire) {
            return Ok(());
        }
        file.read_exact_at(&mut window, base)?;
        for j in (0..TILE).step_by(STRIDE) {
            index.entry(key(&window[j..])).or_insert(base + j as u64);
        }
    }
    let mut next = None;
    for chunk in chunks {
        if stop.load(Ordering::Acquire) {
            break;
        }
        let Tile::Ram(data) = chunk else { continue };
        if data.len() != TILE {
            continue;
        }
        let candidates = (0..STRIDE)
            .step_by(8)
            .filter_map(|j| index.get(&key(&data[j..]))?.checked_sub(j as u64));
        for offset in next.take().into_iter().chain(candidates).take(4) {
            if offset <= size - TILE as u64
                && file.read_exact_at(&mut window, offset).is_ok()
                && window == *data
            {
                *chunk = Tile::File(offset);
                next = Some(offset + TILE as u64);
                break;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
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
        match_file(file.as_file(), &mut chunks, &AtomicBool::new(true)).unwrap();
        assert!(matches!(chunks[0], Tile::Ram(_)));
        match_file(file.as_file(), &mut chunks, &AtomicBool::new(false)).unwrap();
        assert!(
            matches!(chunks[0], Tile::File(0))
                && matches!(chunks[1], Tile::File(_))
                && matches!(chunks[2], Tile::Ram(_))
        );
        let backing = FileStore {
            file: Arc::new(file.reopen().unwrap()),
            threshold: u64::MAX,
            job: None,
            parked: Default::default(),
            stop: Default::default(),
        };
        let readers = backing.readers(&chunks).unwrap();
        assert_eq!(readers.read(1).unwrap(), b);
        assert_eq!(readers.read(0).unwrap(), a);
        file.as_file().set_len(0).unwrap();
        assert!(backing.readers(&chunks).unwrap().read(0).is_err());
    }
}
