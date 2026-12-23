namespace VRAMShift.Transfer

/-- Partition one mapped block into bounded chunks, including a partial tail. -/
def chunk (bytes width offset : Nat) := min width (bytes - offset)

theorem chunk_bounds {bytes width offset : Nat} (h : offset < bytes) (w : 0 < width) :
    0 < chunk bytes width offset ∧ chunk bytes width offset ≤ width ∧
    offset + chunk bytes width offset ≤ bytes ∧
    (offset + chunk bytes width offset < bytes → chunk bytes width offset = width) := by
  unfold chunk
  omega

/-- A completed chunk represents a synchronization followed by exact byte
    comparison. Submitted and checked offsets refer to consecutive prefixes.
    A failure has no transition that advances the checked prefix. -/
structure Progress where
  submitted : Nat
  checked : Nat
  deriving DecidableEq

def issue (bytes width : Nat) (s : Progress) : Progress :=
  {s with submitted := s.submitted + chunk bytes width s.submitted}

def verify (width : Nat) (s : Progress) (equal : Bool) : Option Progress := do
  guard (equal ∧ s.checked < s.submitted)
  return {s with checked := s.checked + chunk s.submitted width s.checked}

theorem issue_bounded {bytes width : Nat} {s : Progress}
    (h : s.submitted < bytes) (w : 0 < width) :
    s.checked = (issue bytes width s).checked ∧
    s.submitted < (issue bytes width s).submitted ∧ (issue bytes width s).submitted ≤ bytes := by
  have bounds := chunk_bounds h w
  simp [issue]
  omega

theorem verified_prefix {width : Nat} {s t : Progress} {equal : Bool}
    (w : 0 < width) (step : verify width s equal = some t) :
    equal = true ∧ s.checked < t.checked ∧ t.checked ≤ s.submitted ∧
    t.submitted = s.submitted := by
  by_cases h : equal = true ∧ s.checked < s.submitted
  · simp [verify, guard, h.1, h.2] at step
    subst t
    have bounds := chunk_bounds h.2 w
    simp [h.1]
    omega
  · simp [verify, guard, h] at step
    contradiction

/-- Slot i and its next use four issues later are identical. Slots for
    intervening transfers are all different, even across a wrap. -/
theorem ring_slots (i : Nat) :
    (i + 4) % 4 = i % 4 ∧
    ∀ j, i < j → j < i + 4 → j % 4 ≠ i % 4 := by
  constructor
  · omega
  · intro j hj h
    omega

theorem failed_compare (width : Nat) (s : Progress) : verify width s false = none := by
  simp [verify, guard]

/-- Every chunk has a unique worker. The workers may complete in any order. -/
theorem unique_lane (i : Nat) : ∃ lane : Fin 4, lane.val = i % 4 ∧
    ∀ other : Fin 4, other.val = i % 4 → other = lane := by
  refine ⟨⟨i % 4, by omega⟩, rfl, ?_⟩
  intro other h
  exact Fin.ext h

/-- If every worker has checked its own chunks, every submitted chunk has
    passed comparison. CUDA copy and synchronization are external assumptions. -/
theorem all_checked (count : Nat) (checked : Nat → Prop)
    (done : ∀ lane : Fin 4, ∀ i < count, i % 4 = lane.val → checked i) :
    ∀ i < count, checked i := by
  intro i hi
  obtain ⟨lane, hl, _⟩ := unique_lane i
  exact done lane i hi hl.symm

/-- Follow the actual step size, starting at an arbitrary global chunk number
    (the ring carries over from earlier blocks). If each lane compared every
    byte in its assigned slices, this covers every requested byte of the block.
    No alignment or multiple-of-four restriction applies to the last slice. -/
theorem block_checked (bytes width : Nat) (w : 0 < width)
    (snapshot restored : Nat → UInt8)
    (offset index : Nat)
    (done : ∀ (lane : Fin 4) i start, index ≤ i → offset ≤ start → start < bytes →
      (start - offset) = (i - index) * width → i % 4 = lane.val →
      ∀ j, start ≤ j → j < start + chunk bytes width start → snapshot j = restored j) :
    ∀ j, offset ≤ j → j < bytes → snapshot j = restored j := by
  intro j lo hi
  have h : offset < bytes := by omega
  obtain ⟨lane, hl, _⟩ := unique_lane index
  by_cases here : j < offset + chunk bytes width offset
  · exact done lane index offset (by omega) (by omega) h (by simp) hl.symm j lo here
  · have hw := (chunk_bounds h w).2.2.2 (by omega)
    apply block_checked bytes width w snapshot restored (offset + width) (index + 1) _ j (by omega) hi
    intro l i start left right bound diff slot
    apply done l i start (by omega) (by omega) bound _ slot
    rw [show i - index = i - (index + 1) + 1 by omega, Nat.add_mul, Nat.one_mul]
    omega
termination_by bytes - offset
decreasing_by omega

/-- The zero-tile experiment reduces all input bytes. The CUDA reduction
    and its synchronization must implement this observable predicate. -/
def nonzero (xs : List UInt8) : Bool := xs.any (· != 0)

theorem zero_fill_exact (xs : List UInt8) :
    nonzero xs = false ↔ List.replicate xs.length (0 : UInt8) = xs := by
  induction xs with
  | nil => simp [nonzero]
  | cons x xs ih =>
    simp only [nonzero] at *
    simp [List.replicate_succ, ih, eq_comm (a := (0 : UInt8))]

/-- A preceding all-zero prefix cannot hide a final nonzero byte. -/
theorem nonzero_tail (xs : List UInt8) (x : UInt8) (h : x ≠ 0) :
    nonzero (xs ++ [x]) = true := by
  simp [nonzero, h]

/-- Only a complete reduction can justify a fill. A fingerprint is an
    explicitly probabilistic hint and requires its own opt-in. -/
def tileAction (zero valid delta same : Bool) : Nat :=
  if zero then 1 else if valid && delta && same then 2 else 0

theorem strict_tile (z v s : Bool) :
    tileAction z v false s = if z then 1 else 0 := by simp [tileAction]

theorem reuse_requires_backup (z v d s : Bool) :
    tileAction z v d s = 2 ↔ z = false ∧ v = true ∧ d = true ∧ s = true := by
  cases z <;> cases v <;> cases d <;> cases s <;> decide

/-- Each nonempty scan writes immediately after its predecessors. Zero tags
    consume no space. Exhaustion closes the batch before launching a scan. -/
def appendTags (limit used count : Nat) : Option Nat :=
  if used ≤ limit ∧ count ≤ limit - used then some (used + count) else none

theorem appendTags_bounds {limit used count stop : Nat}
    (h : appendTags limit used count = some stop) :
    stop = used + count ∧ stop ≤ limit ∧
    ∀ i < count, used ≤ used + i ∧ used + i < stop := by
  unfold appendTags at h
  split at h <;> simp at h
  refine ⟨h.symm, by omega, ?_⟩
  intro i hi
  omega

/-- Adjacent equal-action tiles form one interval. Merging cannot skip or
    double-count a byte, including a short final tile. -/
theorem merged_interval (start firstLen suffix i : Nat) :
    (start ≤ i ∧ i < start + (firstLen + suffix)) ↔
    ((start ≤ i ∧ i < start + firstLen) ∨
     (start + firstLen ≤ i ∧ i < start + firstLen + suffix)) := by
  omega

/-- The native loop appends at most one tile at a time. It only crosses
    a boundary for a direct transfer, which has no staging slot size limit. -/
theorem extend_direct_run {left tile n : Nat}
    (hw : 0 < tile) (h : n < left) (room : n ≤ 7 * tile) :
    n < n + min tile (left - n) ∧ n + min tile (left - n) ≤ left ∧
    n + min tile (left - n) ≤ 8 * tile := by
  omega

/-- A candidate must improve total elapsed time by at least 5%, win a
    majority of paired trials and have no output or latency regressions
    flagged by the caller. Timing and digest measurements are inputs. -/
def preferProfile (base elapsed pairs wins mismatches slow : Nat) : Bool :=
  decide (0 < elapsed ∧ 3 ≤ pairs ∧ wins ≤ pairs ∧ pairs < 2 * wins ∧
          20 * elapsed ≤ 19 * base ∧ mismatches = 0 ∧ slow = 0)

theorem preferred_profile_guard {base elapsed pairs wins mismatches slow : Nat}
    (h : preferProfile base elapsed pairs wins mismatches slow = true) :
    elapsed < base ∧ 3 ≤ pairs ∧ pairs < 2 * wins ∧ mismatches = 0 ∧ slow = 0 := by
  simp [preferProfile] at h
  omega

/-- A faster total must not hide a phase regression above 10%. -/
def phaseGuard (base first elapsed token : Nat) : Bool :=
  decide (first ≤ base ∧ token ≤ elapsed ∧ 10 * token ≤ 11 * first ∧
          10 * (elapsed - token) ≤ 11 * (base - first))

theorem protected_phases {base first elapsed token : Nat}
    (h : phaseGuard base first elapsed token = true) :
    token ≤ first + first / 10 ∧
    elapsed - token ≤ base - first + (base - first) / 10 := by
  simp [phaseGuard] at h
  omega

/-- A preload is private to the waiting process, and cannot consume more
    device space than the outgoing worker has already unmapped. -/
def preload (released requested : Nat) := min released requested

theorem preload_bound (released requested capacity : Nat) (h : released ≤ capacity) :
    capacity - released + preload released requested ≤ capacity ∧
    preload released requested ≤ requested := by
  unfold preload
  omega

/-- Segmentation keeps the same logical allocation, including its tail. -/
theorem partition_step {n i w : Nat} (hi : i < n) (hw : 0 < w) :
    i + chunk n w i + (n - (i + chunk n w i)) = n ∧ i < i + chunk n w i := by
  have := chunk_bounds hi hw
  omega

end VRAMShift.Transfer

namespace VRAMShift.Transfer

def useSource (valid stable equal : Bool) := valid && stable && equal

theorem source_requires_exact (v s e : Bool) :
    useSource v s e = true ↔ v = true ∧ s = true ∧ e = true := by
  simp [useSource, and_assoc]

/-- Each selected source range was checked against the snapshot. Recovery
    uses the same retained file object with no intervening content change. -/
theorem source_roundtrip (snapshot fileAtSave fileAtRestore : List UInt8)
    (valid stable : Bool)
    (selected : useSource valid stable (decide (fileAtSave = snapshot)) = true)
    (locked : stable = true → fileAtRestore = fileAtSave) :
    fileAtRestore = snapshot := by
  obtain ⟨_, hs, he⟩ := (source_requires_exact ..).mp selected
  exact (locked hs).trans (of_decide_eq_true he)

end VRAMShift.Transfer
