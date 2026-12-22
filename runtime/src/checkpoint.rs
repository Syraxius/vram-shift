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
    complete:"cuCheckpointOperationComplete"(Ptr),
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
        let (mut version, mut devices, mut device) = (0, 0, 0);
        let mut context = null_mut();
        // SAFETY: driver out-parameters are initialized only on success.
        unsafe {
            check((api.version)(&mut version))?;
            check((api.count)(&mut devices))?;
            ensure!(
                version >= 13050 && devices == 1,
                "Custom storage requires CUDA 13.5 and one visible GPU."
            );
            check((api.device)(&mut device, 0))?;
            check((api.retain)(&mut context, device))?;
        }
        let mut storage = Self {
            api,
            device,
            context,
            slots: Default::default(),
            chunks: vec![],
            backing,
            length: 0,
            poisoned: false,
            repaired: false,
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
                    Tile::Zero => bytes.iter().all(|&b| b == 0),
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
                self.chunks[i] = if bytes.iter().all(|&b| b == 0) {
                    Tile::Zero
                } else {
                    let mut chunk = Vec::new();
                    chunk.try_reserve_exact(n)?;
                    chunk.extend_from_slice(bytes);
                    Tile::Ram(chunk)
                };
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
                    let from_file;
                    let data = match &self.chunks[i] {
                        Tile::Ram(data) => Some(data),
                        Tile::Zero => None,
                        Tile::File(_) => {
                            from_file = readers.as_ref().context("No file reader")?.read(i)?;
                            Some(&from_file)
                        }
                    };
                    if let Some(data) = data {
                        ensure!(data.len() == n, "Invalid snapshot chunk.");
                        std::ptr::copy_nonoverlapping(data.as_ptr(), slot.buffer.cast(), n);
                        check((self.api.upload)(dst, slot.buffer, n, d.stream))?;
                    } else {
                        check((self.api.zero)(dst, 0, n, d.stream))?;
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
                check((s.api.complete)(info.handle))?;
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

/// Exercise the real data path independently of process checkpoint support.
/// Only allocates a small private device buffer in this test process.
#[test]
#[ignore = "requires an idle GPU and a CUDA 13.5 driver"]
fn device_round_trip() -> Result<()> {
    let driver = super::Driver::new()?;
    let mut storage = Storage::new(&catalog::App::new())?;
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
            s.transfer(&d, false)?;
            for (i, chunk) in s.chunks.iter().enumerate() {
                match chunk {
                    Tile::Zero => assert_eq!(i % 2, 1),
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
