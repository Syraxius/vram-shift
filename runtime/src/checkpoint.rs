//! Optional CUDA 13.5 custom checkpoint storage, one visible GPU.
//! The controller owns the transfer buffers, never the client's CUDA context.
//! No custom checkpoint format can be passed to the ordinary restore path.
use crate::*;
use libloading::Library;
use std::{ffi::c_void, ptr::null_mut};

#[path = "checkpoint_file.rs"]
mod backing;
use backing::{FileStore, Tile};
type Ptr = *mut c_void;
const TILE: usize = 2 << 20;
const BANKS: usize = 2;
const CHECKPOINTING: i32 = 4;
const RESTORING: i32 = 5;

// CUDA 13.5 cuda.h, Linux x86-64. Checkpoint and Restore have different
// customStorageInfo_out offsets (0 and 16). Leave every reserved byte zero.
#[repr(C)]
struct DeviceData {
    address: u64,
    size: usize,
    stream: Ptr,
}
#[repr(C)]
struct Info {
    handle: Ptr,
    devices: *const DeviceData,
    count: u32,
}
#[repr(C)]
struct SaveArgs {
    info: *mut *mut Info,
    reserved: [u64; 7],
}
#[repr(C)]
struct RestoreArgs {
    pairs: Ptr,
    count: u32,
    padding: u32,
    info: *mut *mut Info,
    reserved: [u64; 5],
}
const _: () = {
    assert!(size_of::<SaveArgs>() == 64 && size_of::<RestoreArgs>() == 64);
    assert!(std::mem::offset_of!(RestoreArgs, info) == 16);
    assert!(size_of::<Info>() == 24 && size_of::<DeviceData>() == 24);
};

macro_rules! api {
    ($($field:ident : $name:literal ($($arg:ty),*)),* $(,)?) => {
        struct Api {
            $( $field: unsafe extern "C" fn($($arg),*) -> i32, )*
            _lib: Library,
        }
        impl Api {
            fn load() -> Result<Self> {
                // SAFETY: trusted NVIDIA driver already loaded by the guardian.
                // Keep the object alive for all function pointers, including Drop.
                unsafe {
                    let lib = Library::new("libcuda.so.1")?;
                    Ok(Self {
                        $( $field: *lib.get(concat!($name,"\0").as_bytes())
                            .context(concat!("CUDA custom storage requires ",$name))?, )*
                        _lib:lib,
                    })
                }
            }
        }
    }
}
api! {
    version:"cuDriverGetVersion"(*mut i32),
    count:"cuDeviceGetCount"(*mut i32),
    device:"cuDeviceGet"(*mut i32,i32),
    retain:"cuDevicePrimaryCtxRetain"(*mut Ptr,i32),
    release:"cuDevicePrimaryCtxRelease_v2"(i32),
    push:"cuCtxPushCurrent_v2"(Ptr),
    pop:"cuCtxPopCurrent_v2"(*mut Ptr),
    pin:"cuMemAllocHost_v2"(*mut Ptr,usize),
    free:"cuMemFreeHost"(Ptr),
    create:"cuEventCreate"(*mut Ptr,u32),
    destroy:"cuEventDestroy_v2"(Ptr),
    record:"cuEventRecord"(Ptr,Ptr),
    wait:"cuEventSynchronize"(Ptr),
    drain:"cuStreamSynchronize"(Ptr),
    download:"cuMemcpyDtoHAsync_v2"(Ptr,u64,usize,Ptr),
    upload:"cuMemcpyHtoDAsync_v2"(u64,Ptr,usize,Ptr),
    zero:"cuMemsetD8Async"(u64,u8,usize,Ptr),
    state:"cuCheckpointProcessGetState"(i32,*mut i32),
    checkpoint:"cuCheckpointProcessCheckpoint"(i32,*mut SaveArgs),
    restore:"cuCheckpointProcessRestore"(i32,*mut RestoreArgs),

}
fn check(rc: i32) -> Result<()> {
    ensure!(rc == 0, "CUDA custom storage failed ({rc}).");
    Ok(())
}

#[derive(Default)]
struct Slot {
    buffer: Ptr,
    event: Ptr,
    pending: Option<usize>,
}

pub(super) struct Storage {
    api: Api,
    complete: Option<unsafe extern "C" fn(Ptr) -> i32>,
    device: i32,
    context: Ptr,
    slots: [Slot; BANKS],
    // Only host snapshots cross operations. Never reuse a driver's
    // ephemeral mapping or infer an allocation identity from its offset.
    chunks: Vec<Tile>,
    backing: Option<FileStore>,
    length: usize,
    poisoned: bool,
    repaired: bool,
    #[cfg(test)]
    dense_control: bool,
}

// Ask the slice comparator to check contiguous runs. Include the partial
// tail and avoid materializing an entire spare checkpoint tile.
fn all_zero(bytes: &[u8]) -> bool {
    static ZERO: [u8; 64 << 10] = [0; 64 << 10];
    bytes
        .chunks(ZERO.len())
        .all(|run| run == &ZERO[..run.len()])
}

// Keep the DMA and readback size unchanged. Omit complete zero runs only
// when a tile saves at least a quarter of its payload. A dense tile needs
// only the prefix tests until the threshold becomes unreachable.
const PAGE: usize = TILE / u32::BITS as usize;

fn snapshot(bytes: &[u8], sparse: bool) -> Result<Tile> {
    ensure!(
        (1..=TILE).contains(&bytes.len()),
        "Invalid checkpoint tile."
    );
    let mut keep = 0u32;
    let mut payload = 0;
    let limit = if sparse { 3 * bytes.len() / 4 } else { 0 };
    for (i, page) in bytes.chunks(PAGE).enumerate() {
        if !all_zero(page) {
            keep |= 1 << i;
            payload += page.len();
            if payload > limit {
                let mut chunk = Vec::new();
                chunk.try_reserve_exact(bytes.len())?;
                chunk.extend_from_slice(bytes);
                return Ok(Tile::Ram(chunk));
            }
        }
    }
    if keep == 0 {
        return Ok(Tile::Zero);
    }
    let mut chunk = Vec::new();
    chunk.try_reserve_exact(payload)?;
    for (i, page) in bytes.chunks(PAGE).enumerate() {
        if keep & (1 << i) != 0 {
            chunk.extend_from_slice(page);
        }
    }
    Ok(Tile::Sparse(keep, chunk))
}

// Check both the payload length and unused bits, including partial tails.
fn pages(
    mask: u32,
    mut data: &[u8],
    n: usize,
    mut visit: impl FnMut(usize, usize, Option<&[u8]>) -> bool,
) -> bool {
    if n == 0 || n > TILE || (u64::from(mask) >> n.div_ceil(PAGE)) != 0 {
        return false;
    }
    for (i, start) in (0..n).step_by(PAGE).enumerate() {
        let len = PAGE.min(n - start);
        let src = if mask & (1 << i) == 0 {
            None
        } else {
            let Some((head, tail)) = data.split_at_checked(len) else {
                return false;
            };
            data = tail;
            Some(head)
        };
        if !visit(start, len, src) {
            return false;
        }
    }
    data.is_empty()
}

fn expand(mask: u32, data: &[u8], dst: &mut [u8]) -> Result<()> {
    ensure!(
        pages(mask, data, dst.len(), |offset, n, src| {
            let target = &mut dst[offset..offset + n];
            if let Some(data) = src {
                target.copy_from_slice(data);
            } else {
                target.fill(0);
            }
            true
        }),
        "Invalid sparse checkpoint."
    );
    Ok(())
}

// Keep a bounded scatter plan on the stack. Validate the complete mask,
// including a partial last page, before enqueueing even the initial fill.
// Each extra submission must avoid at least two full pages of PCIe traffic.
#[derive(Default, Clone, Copy, Debug, PartialEq, Eq)]
struct Run {
    offset: usize,
    length: usize,
}

fn scatter(mask: u32, data: &[u8], n: usize) -> Result<Option<[Run; 4]>> {
    let mut runs = [Run::default(); 4];
    let mut count = 0;
    ensure!(
        pages(mask, data, n, |offset, length, src| {
            if src.is_some() && count <= runs.len() {
                if count > 0 && runs[count - 1].offset + runs[count - 1].length == offset {
                    runs[count - 1].length += length;
                } else {
                    if let Some(run) = runs.get_mut(count) {
                        *run = Run { offset, length };
                    }
                    count += 1;
                }
            }
            true
        }),
        "Invalid sparse checkpoint."
    );
    Ok((count > 0 && count <= runs.len() && data.len() + count * 2 * PAGE <= n).then_some(runs))
}

fn matches_pages(mask: u32, data: &[u8], actual: &[u8]) -> bool {
    pages(mask, data, actual.len(), |offset, n, src| {
        let bytes = &actual[offset..offset + n];
        src.map_or_else(|| all_zero(bytes), |expected| expected == bytes)
    })
}

impl Storage {
    pub(super) fn reclaim(&mut self) {
        if let Some(disk) = &mut self.backing {
            disk.start(&mut self.chunks);
        }
    }
    pub(super) fn new(settings: &catalog::App) -> Result<Self> {
        let backing = settings
            .get("VRAMSHIFT_BACKING_FILE")
            .map(|s| {
                let threshold = settings
                    .get("VRAMSHIFT_BACKING_FREE_MIB")
                    .map_or(Ok(8192), |s| s.parse())?;
                FileStore::open(s, threshold)
            })
            .transpose()?;
        let api = Api::load()?;
        let mut version = 0;
        // Require the complete process-checkpoint API before taking any action.
        let complete = unsafe {
            check((api.version)(&mut version))?;
            ensure!(
                version >= 13050,
                "Custom storage requires CUDA 13.5 and one visible GPU."
            );
            *api._lib
                .get(b"cuCheckpointOperationComplete\0")
                .context("Missing CUDA custom storage support.")?
        };
        Self::buffers(api, backing, Some(complete))
    }

    // The transfer pipeline also works on a private test allocation. It
    // cannot enter the process checkpoint path without the driver's API.
    fn buffers(
        api: Api,
        backing: Option<FileStore>,
        complete: Option<unsafe extern "C" fn(Ptr) -> i32>,
    ) -> Result<Self> {
        let (mut devices, mut device) = (0, 0);
        let mut context = null_mut();
        // SAFETY: driver out-parameters are initialized only on success.
        unsafe {
            check((api.count)(&mut devices))?;
            ensure!(
                devices == 1,
                "Custom storage requires CUDA 13.5 and one visible GPU."
            );
            check((api.device)(&mut device, 0))?;
            check((api.retain)(&mut context, device))?;
        }
        let mut storage = Self {
            api,
            complete,
            device,
            context,
            slots: Default::default(),
            chunks: vec![],
            backing,
            length: 0,
            poisoned: false,
            repaired: false,
            #[cfg(test)]
            dense_control: false,
        };
        storage.with_context(|s| {
            for slot in &mut s.slots {
                let mut buffer = null_mut();
                let mut event = null_mut();
                // SAFETY: two disjoint pinned banks per slot, retained until drain.
                unsafe {
                    check((s.api.pin)(&mut buffer, TILE * 2))?;
                    slot.buffer = buffer;
                    check((s.api.create)(&mut event, 2))?; // CU_EVENT_DISABLE_TIMING
                    slot.event = event;
                }
            }
            Ok(())
        })?;
        Ok(storage)
    }
    fn with_context<T>(&mut self, f: impl FnOnce(&mut Self) -> Result<T>) -> Result<T> {
        // SAFETY: this thread has a retained primary context throughout the call.
        unsafe {
            check((self.api.push)(self.context))?;
        }
        let result = f(self);
        let mut popped = null_mut();
        unsafe {
            check((self.api.pop)(&mut popped))?;
        }
        ensure!(
            popped == self.context,
            "Unexpected controller CUDA context."
        );
        result
    }

    fn finish_slot(&mut self, index: usize, restore: bool, d: &DeviceData) -> Result<()> {
        let slot = &mut self.slots[index];
        let Some(i) = slot.pending else { return Ok(()) };
        let n = TILE.min(self.length - i * TILE);
        // SAFETY: the event follows every transfer that accesses this bank.
        unsafe {
            check((self.api.wait)(slot.event))?;
            let bytes = std::slice::from_raw_parts(slot.buffer.cast::<u8>().add(TILE), n);
            if restore {
                let ok = match &self.chunks[i] {
                    Tile::Ram(expected) => expected.as_slice() == bytes,
                    Tile::Sparse(mask, data) => matches_pages(*mask, data, bytes),
                    Tile::Zero => all_zero(bytes),
                    Tile::File(_) => {
                        std::slice::from_raw_parts(slot.buffer.cast::<u8>(), n) == bytes
                    }
                };
                if !ok {
                    // Only an equality mismatch after a successful event wait
                    // can be retried. Never reissue a failed driver operation.
                    match &self.chunks[i] {
                        Tile::Ram(expected) => {
                            std::ptr::copy_nonoverlapping(expected.as_ptr(), slot.buffer.cast(), n)
                        }
                        Tile::Zero => slot.buffer.write_bytes(0, n),
                        Tile::Sparse(mask, data) => {
                            // A scatter upload may have staged just the compact prefix.
                            slot.buffer.write_bytes(0, n);
                            expand(
                                *mask,
                                data,
                                std::slice::from_raw_parts_mut(slot.buffer.cast(), n),
                            )?;
                        }
                        // This bank still holds the immutable file tile.
                        Tile::File(_) => {}
                    }
                    let dst = d.address + (i * TILE) as u64;
                    check((self.api.upload)(dst, slot.buffer, n, d.stream))?;
                    check((self.api.download)(slot.buffer.add(TILE), dst, n, d.stream))?;
                    check((self.api.record)(slot.event, d.stream))?;
                    check((self.api.wait)(slot.event))?;
                    ensure!(
                        std::slice::from_raw_parts(slot.buffer.cast::<u8>(), n)
                            == std::slice::from_raw_parts(slot.buffer.cast::<u8>().add(TILE), n),
                        "CUDA custom restore disagreed with snapshot."
                    );
                    self.repaired = true;
                }
            } else {
                // Keep full candidates available to the optional file matcher.
                self.chunks[i] = snapshot(bytes, self.backing.is_none())?;
            }
        }
        slot.pending = None;
        Ok(())
    }

    fn transfer(&mut self, d: &DeviceData, restore: bool) -> Result<()> {
        ensure!(
            d.address != 0
                && d.size > 0
                && d.address.checked_add(d.size as u64).is_some()
                && !d.stream.is_null(),
            "Invalid CUDA storage mapping."
        );
        if restore {
            ensure!(self.length == d.size, "Restore mapping size changed.");
        } else {
            ensure!(self.length == 0, "Outstanding CUDA snapshot.");
            self.chunks.try_reserve_exact(d.size.div_ceil(TILE))?;
            self.chunks
                .resize_with(d.size.div_ceil(TILE), || Tile::Zero);
            self.length = d.size;
        }
        let readers = if restore {
            self.backing
                .as_ref()
                .map(|f| f.readers(&self.chunks))
                .transpose()?
        } else {
            None
        };
        for i in 0..self.chunks.len() {
            let bank = i % BANKS;
            self.finish_slot(bank, restore, d)?;
            let slot = &mut self.slots[bank];
            let n = TILE.min(d.size - i * TILE);
            let dst = d.address + (i * TILE) as u64;
            // SAFETY: offsets partition the driver's one mapping. The provided
            // stream orders upload, full readback and completion event.
            unsafe {
                if restore {
                    let stage = |src: &[u8]| {
                        std::ptr::copy_nonoverlapping(src.as_ptr(), slot.buffer.cast(), n);
                    };
                    match &self.chunks[i] {
                        Tile::Zero => check((self.api.zero)(dst, 0, n, d.stream))?,
                        Tile::Sparse(mask, data) => {
                            let runs = scatter(*mask, data, n)?;
                            #[cfg(test)]
                            let runs = runs.filter(|_| !self.dense_control);
                            if let Some(runs) = runs {
                                std::ptr::copy_nonoverlapping(
                                    data.as_ptr(),
                                    slot.buffer.cast(),
                                    data.len(),
                                );
                                check((self.api.zero)(dst, 0, n, d.stream))?;
                                let mut cursor = 0;
                                for run in runs.into_iter().take_while(|r| r.length > 0) {
                                    check((self.api.upload)(
                                        dst + run.offset as u64,
                                        slot.buffer.add(cursor),
                                        run.length,
                                        d.stream,
                                    ))?;
                                    cursor += run.length;
                                }
                            } else {
                                // Fragmented layouts use a single dense upload.
                                slot.buffer.write_bytes(0, n);
                                expand(
                                    *mask,
                                    data,
                                    std::slice::from_raw_parts_mut(slot.buffer.cast(), n),
                                )?;
                                check((self.api.upload)(dst, slot.buffer, n, d.stream))?;
                            }
                        }
                        Tile::Ram(data) => {
                            ensure!(data.len() == n, "Invalid snapshot chunk.");
                            stage(data);
                            check((self.api.upload)(dst, slot.buffer, n, d.stream))?;
                        }
                        Tile::File(_) => {
                            readers
                                .as_ref()
                                .context("No file reader")?
                                .read(i, n, stage)?;
                            check((self.api.upload)(dst, slot.buffer, n, d.stream))?;
                        }
                    }
                }
                check((self.api.download)(slot.buffer.add(TILE), dst, n, d.stream))?;
                check((self.api.record)(slot.event, d.stream))?;
            }
            slot.pending = Some(i);
        }
        for bank in 0..BANKS {
            self.finish_slot(bank, restore, d)?;
        }
        Ok(())
    }

    pub(super) fn incomplete(&self) -> bool {
        self.poisoned
    }
    pub(super) fn confirmed(&mut self) -> bool {
        self.chunks.clear();
        self.length = 0;
        std::mem::take(&mut self.repaired)
    }
    pub(super) fn operate(&mut self, pid: i32, restore: bool) -> Result<()> {
        ensure!(
            !self.poisoned,
            "An incomplete CUDA operation needs recovery."
        );
        if restore {
            if let Some(disk) = &mut self.backing {
                disk.join(&mut self.chunks)?;
            }
        }
        let complete = self
            .complete
            .context("CUDA process checkpoint unavailable.")?;
        self.with_context(|s| {
            let mut info = null_mut();
            // SAFETY: the driver owns info and the device list up to completion.
            // Never dereference either after cuCheckpointOperationComplete.
            unsafe {
                if restore {
                    let mut args = RestoreArgs {
                        pairs: null_mut(),
                        count: 0,
                        padding: 0,
                        info: &mut info,
                        reserved: [0; 5],
                    };
                    check((s.api.restore)(pid, &mut args))?;
                } else {
                    let mut args = SaveArgs {
                        info: &mut info,
                        reserved: [0; 7],
                    };
                    check((s.api.checkpoint)(pid, &mut args))?;
                }
                s.poisoned = true;
                let mut state = -1;
                check((s.api.state)(pid, &mut state))?;
                ensure!(
                    state == if restore { RESTORING } else { CHECKPOINTING },
                    "Unexpected transition."
                );
                let info = info.as_ref().context("Missing checkpoint mapping.")?;
                ensure!(
                    info.count == 1 && !info.handle.is_null(),
                    "Expected one device mapping."
                );
                let mapping = info.devices.as_ref().context("Missing checkpoint data.")?;
                if let Err(e) = s.transfer(mapping, restore) {
                    // A failed drain leaves the pinned buffers quarantined.
                    let _ = (s.api.drain)(mapping.stream);
                    return Err(e);
                }
                check(complete(info.handle))?;
                s.poisoned = false;
            }
            Ok(())
        })?;
        if !restore {
            self.reclaim();
        }
        Ok(())
    }
}

impl Drop for Storage {
    fn drop(&mut self) {
        if self.poisoned {
            return;
        }
        // SAFETY: successful operations drained every bank. On uncertain
        // completion we leave the resources to driver teardown at exit.
        unsafe {
            if (self.api.push)(self.context) == 0 {
                for s in &self.slots {
                    if !s.event.is_null() {
                        (self.api.destroy)(s.event);
                    }
                    if !s.buffer.is_null() {
                        (self.api.free)(s.buffer);
                    }
                }
                (self.api.pop)(&mut null_mut());
            }
            (self.api.release)(self.device);
        }
    }
}

#[test]
fn sparse_roundtrip() -> Result<()> {
    for n in [PAGE + 1, PAGE * 4 - 1, TILE] {
        for pos in [0, n / 2, n - 1] {
            let mut source = vec![0; n];
            source[pos] = 1;
            let tile = snapshot(&source, true)?;
            if let Tile::Sparse(mask, data) = tile {
                let mut copy = vec![0x55; n];
                expand(mask, &data, &mut copy)?;
                assert_eq!(source, copy);
                assert!(matches_pages(mask, &data, &copy));
                copy[(pos + 1) % n] ^= 0xff;
                assert!(!matches_pages(mask, &data, &copy));
                assert!(expand(mask, &data[1..], &mut copy).is_err());
                assert!(matches!(snapshot(&source, false)?, Tile::Ram(_)));
            } else {
                assert_eq!(n, PAGE + 1);
                assert!(pos < PAGE);
            }
        }
    }
    assert!(expand(2, &[], &mut [0; 1]).is_err());
    assert!(expand(0, &[1], &mut [0; 1]).is_err());
    assert!(matches!(snapshot(&vec![1; TILE], true)?, Tile::Ram(_)));
    assert!(matches!(snapshot(&vec![0; TILE], true)?, Tile::Zero));
    Ok(())
}

/// Exercise the real data path independently of process checkpoint support.
/// Only allocates a small private device buffer in this test process.
#[test]
#[ignore = "requires one idle GPU with the CUDA process checkpoint API"]
fn device_round_trip() -> Result<()> {
    let driver = super::Driver::new()?;
    let mut storage = Storage::buffers(Api::load()?, None, None)?;
    assert!(storage.operate(-1, false).is_err());
    storage.with_context(|s| unsafe {
        let alloc = driver
            .0
            .get::<unsafe extern "C" fn(*mut u64, usize) -> i32>(b"cuMemAlloc_v2\0")?;
        let free = driver
            .0
            .get::<unsafe extern "C" fn(u64) -> i32>(b"cuMemFree_v2\0")?;
        let create = driver
            .0
            .get::<unsafe extern "C" fn(*mut Ptr, u32) -> i32>(b"cuStreamCreate\0")?;
        let destroy = driver
            .0
            .get::<unsafe extern "C" fn(Ptr) -> i32>(b"cuStreamDestroy_v2\0")?;
        let mut d = DeviceData {
            address: 0,
            size: 8 * TILE + 17,
            stream: null_mut(),
        };
        check(alloc(&mut d.address, d.size))?;
        check(create(&mut d.stream, 1))?;
        let result = (|| -> Result<()> {
            check((s.api.zero)(d.address, 0, d.size, d.stream))?;
            for i in (0..d.size).step_by(2 * TILE) {
                check((s.api.zero)(
                    d.address + i as u64,
                    (i / TILE + 1) as u8,
                    TILE.min(d.size - i),
                    d.stream,
                ))?;
            }
            check((s.api.zero)(
                d.address + TILE as u64 + 73,
                0x80,
                91,
                d.stream,
            ))?;
            s.transfer(&d, false)?;
            for (i, chunk) in s.chunks.iter().enumerate() {
                match chunk {
                    Tile::Zero => assert!(i % 2 == 1 && i != 1),
                    Tile::Sparse(mask, data) => {
                        assert_eq!((i, *mask, data.len()), (1, 1, PAGE));
                        assert!(data[73..164].iter().all(|&b| b == 0x80));
                    }
                    Tile::Ram(v) => {
                        assert_eq!(i % 2, 0);
                        assert_eq!(v.len(), if i == 8 { 17 } else { TILE });
                        assert!(v.iter().all(|&b| b == (i + 1) as u8));
                    }
                    Tile::File(_) => panic!("File backing disabled"),
                }
            }
            check((s.api.zero)(d.address, 0xff, d.size, d.stream))?;
            s.transfer(&d, true)
        })();
        check((s.api.drain)(d.stream))?;
        check(destroy(d.stream))?;
        check(free(d.address))?;
        result
    })
}

#[test]
fn sparse_upload_validates_then_coalesces() -> Result<()> {
    let n = TILE - 123;
    for mask in [1, 3, 0b101, 0x8000_0001, 0x8000_001b, 0x5555_5555u32] {
        let count = mask.count_ones() as usize * PAGE - if mask >> 31 != 0 { 123 } else { 0 };
        let data = (0..count).map(|i| 1 + (i % 239) as u8).collect::<Vec<_>>();
        assert!(scatter(mask, &data[..count - 1], n).is_err());
        assert!(scatter(mask, &data[..count - 1], n - PAGE).is_err() || mask >> 31 == 0);
        let Some(runs) = scatter(mask, &data, n)? else {
            assert_eq!(mask, 0x5555_5555);
            continue;
        };
        let mut image = vec![0; n];
        let mut pos = 0;
        let mut last = None;
        for r in runs.into_iter().take_while(|r| r.length > 0) {
            assert!(last.is_none_or(|end| end < r.offset));
            last = Some(r.offset + r.length);
            image[r.offset..r.offset + r.length].copy_from_slice(&data[pos..pos + r.length]);
            pos += r.length;
        }
        assert_eq!(pos, data.len());
        assert!(matches_pages(mask, &data, &image));
    }
    assert!(scatter(1, &[42], 1)?.is_none());
    assert!(scatter(2, &[42], 1).is_err());
    Ok(())
}

/// Same bytes, stream, full readback and comparison in both paths. A
/// dedicated test process allocates its own buffer on an idle GPU.
#[test]
#[ignore = "requires one idle CUDA GPU"]
fn sparse_device_comparison() -> Result<()> {
    let driver = super::Driver::new()?;
    let mut storage = Storage::buffers(Api::load()?, None, None)?;
    storage.with_context(|s| unsafe {
        let alloc = driver
            .0
            .get::<unsafe extern "C" fn(*mut u64, usize) -> i32>(b"cuMemAlloc_v2\0")?;
        let free = driver
            .0
            .get::<unsafe extern "C" fn(u64) -> i32>(b"cuMemFree_v2\0")?;
        let create = driver
            .0
            .get::<unsafe extern "C" fn(*mut Ptr, u32) -> i32>(b"cuStreamCreate\0")?;
        let destroy = driver
            .0
            .get::<unsafe extern "C" fn(Ptr) -> i32>(b"cuStreamDestroy_v2\0")?;
        let mut d = DeviceData {
            address: 0,
            size: 64 * TILE,
            stream: null_mut(),
        };
        check(alloc(&mut d.address, d.size))?;
        check(create(&mut d.stream, 1))?;
        let result = (|| -> Result<()> {
            for mask in [1u32, 0x8000_0007, 0x5555_5555] {
                check((s.api.zero)(d.address, 0, d.size, d.stream))?;
                for page in 0..d.size / PAGE {
                    if mask & (1 << (page % 32)) != 0 {
                        check((s.api.zero)(
                            d.address + (page * PAGE) as u64,
                            (1 + page % 251) as u8,
                            PAGE,
                            d.stream,
                        ))?;
                    }
                }
                s.transfer(&d, false)?;
                ensure!(
                    s.chunks
                        .iter()
                        .all(|t| matches!(t,Tile::Sparse(m,_) if *m==mask)),
                    "Bad fixture."
                );
                for round in 0..9 {
                    for pass in 0..2 {
                        let dense = (pass + round) % 2 == 0;
                        check((s.api.zero)(d.address, 0xff, d.size, d.stream))?;
                        check((s.api.drain)(d.stream))?;
                        s.dense_control = dense;
                        let start = Instant::now();
                        s.transfer(&d, true)?;
                        let elapsed = start.elapsed().as_micros();
                        ensure!(!s.repaired, "Unexpected repair.");
                        println!("CHECKPOINT {mask} {round} {dense} {elapsed}");
                    }
                }
                s.chunks.clear();
                s.length = 0;
            }
            Ok(())
        })();
        check((s.api.drain)(d.stream))?;
        check(destroy(d.stream))?;
        check(free(d.address))?;
        result
    })
}
