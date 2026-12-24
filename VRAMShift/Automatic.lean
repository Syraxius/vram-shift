/- OS locks supply mutual exclusion. Both workers use the tables emitted from
   this module. The driver must attest to parking and restoration. -/
namespace VRAMShift.Automatic

def quantum (rank : Nat) : Nat :=
  if rank == 0 then 1000 else if rank == 2 then 4000 else 2000

def yieldDue (waiting elapsed idle : Bool) := waiting && (elapsed || idle)
def releaseOK (owned parked : Bool) := owned && parked
def openOK (owned ready : Bool) := owned && ready

/-- The Linux call boundary is protected by the same mutex as the
    counters. A live capture spans multiple host calls. -/
def canClose (due ready quiescent outside safe : Bool) : Bool :=
  due && ready && quiescent && outside && safe

def closeTable : List Nat :=
  (List.range 32).map fun i =>
    (canClose (i.testBit 0) (i.testBit 1) (i.testBit 2)
      (i.testBit 3) (i.testBit 4)).toNat

theorem close_iff (d r s : Bool) (calls captures : Nat) :
    canClose d r (calls == 0) (captures == 0) s = true ↔
    d = true ∧ r = true ∧ calls = 0 ∧ captures = 0 ∧ s = true := by
  simp [canClose, and_assoc]

theorem close_encoding (d r q c s : Bool) :
    closeTable[d.toNat + 2 * r.toNat + 4 * q.toNat + 8 * c.toNat + 16 * s.toNat]? =
    some (canClose d r q c s).toNat := by
  cases d <;> cases r <;> cases q <;> cases c <;> cases s <;> decide

/-- An automatic snapshot is expendable only with a live, restored device.
    Keep the host buffers across bursts to amortize page commitment. -/
def cacheMs : Nat := 5000

def trimShadow (live waiting expired : Bool) : Bool :=
  live && !waiting && expired

def trimTable : List Nat :=
  (List.range 8).map fun i =>
    (trimShadow (i.testBit 0) (!(i.testBit 1)) (i.testBit 2)).toNat

theorem trim_encoding (l w e : Bool) :
    trimTable[l.toNat + 2 * (!w).toNat + 4 * e.toNat]? =
    some (trimShadow l w e).toNat := by
  cases l <;> cases w <;> cases e <;> decide

theorem trim_preserves_authority (live waiting : Bool) (age : Nat)
    (h : trimShadow live waiting (age ≥ cacheMs) = true) :
    live = true ∧ waiting = false ∧ age ≥ 5000 := by
  simpa [trimShadow, cacheMs, and_assoc] using h

/-- A reservation attempt describes whether each block already has space,
    or the allocator grants its request. A partial prefix cannot authorize
    even the first unmap. Driver copies must finish before releasing. -/
def prepared : List (Bool × Bool) → Bool
  | [] => true
  | (cached, granted) :: rest => (cached || granted) && prepared rest

theorem prepared_iff (xs : List (Bool × Bool)) :
    prepared xs = true ↔ ∀ x ∈ xs, x.1 = true ∨ x.2 = true := by
  induction xs with
  | nil => simp [prepared]
  | cons x xs ih =>
    rcases x with ⟨c, a⟩
    simp [prepared, ih]

theorem no_release_on_shortfall (xs : List (Bool × Bool)) (owner finished : Bool)
    (short : (false, false) ∈ xs) :
    releaseOK owner (prepared xs && finished) = false := by
  have missing : prepared xs ≠ true := by
    intro h
    have h' := (prepared_iff xs).mp h (false, false) short
    simp at h'
  simp [releaseOK, Bool.eq_false_iff.mpr missing]

/-- Only a client that rested while parked earns the short idle probe.
    A request already pending at release keeps the original quiet window.
    These thresholds schedule a probe, never a grant or a checkpoint. -/
def quietMs : Nat := 32

def idleMs (linux rested : Bool) : Nat :=
  if rested then quietMs else if linux then 180 else 150

def idleTable : List Nat :=
  (List.range 4).map fun i => idleMs (i.testBit 0) (i.testBit 1)

theorem idle_encoding (l r : Bool) :
    idleTable[l.toNat + 2 * r.toNat]? = some (idleMs l r) := by
  cases l <;> cases r <;> decide

theorem earlier_probe_needs_rest (l w elapsed : Bool) (rest idle : Nat)
    (fast : yieldDue w elapsed (idle ≥ idleMs l (rest ≥ quietMs)) = true)
    (old : yieldDue w elapsed (idle ≥ idleMs l false) = false) :
    w = true ∧ elapsed = false ∧ rest ≥ quietMs ∧ idle ≥ quietMs := by
  cases w <;> cases elapsed <;> simp [yieldDue] at fast old ⊢
  by_cases h : rest ≥ quietMs
  · exact ⟨h, by simpa [h, idleMs] using fast⟩
  · simp [h] at fast
    omega

/-- Count time spent asleep in the existing fairness delay. Saturating
    subtraction does not make an eager client eligible any earlier. -/
def remainingDelay (grace parked : Nat) := grace - parked

theorem grace_elapsed (grace parked : Nat) :
    parked + remainingDelay grace parked = max grace parked ∧
    remainingDelay grace parked ≤ grace := by
  unfold remainingDelay
  omega

/-- A pair of warm restores shares the OS reader lock and each reader
    holds an additional, distinct one-of-two slot. Exclusive users still
    require the writer lock. Byte bounds are conditional on the observed
    working sets remaining valid, never on future unseen allocations. -/
def pairMargin : Nat := 1024 * 1024 * 1024
def sampleDrift : Nat := 32 * 1024 * 1024
def pairOK (stable fits nonzero : Bool) := stable && fits && nonzero
def pairTable : List Nat :=
  (List.range 8).map fun i =>
    (pairOK (i.testBit 0) (i.testBit 1) (i.testBit 2)).toNat

theorem pair_encoding (s f n : Bool) :
    pairTable[s.toNat + 2*f.toNat + 4*n.toNat]? = some (pairOK s f n).toNat := by
  cases s <;> cases f <;> cases n <;> decide

def room (total peak : Nat) : Bool :=
  decide (pairMargin ≤ total ∧ peak ≤ (total - pairMargin) / 2)

theorem pair_room (t a b x y : Nat) (sa sb na nb : Bool)
    (pa : pairOK sa (room t a) na) (pb : pairOK sb (room t b) nb)
    (xa : x ≤ a) (yb : y ≤ b) :
    sa = true ∧ sb = true ∧ x + y + pairMargin ≤ t := by
  simp [pairOK, room] at pa pb
  exact ⟨pa.1.1, pb.1.1, by omega⟩

theorem two_slots (slot : Bool → Option Nat) (a b c : Nat)
    (ha : ∃ i, slot i = some a) (hb : ∃ j, slot j = some b)
    (hc : ∃ k, slot k = some c) : a = b ∨ a = c ∨ b = c := by
  obtain ⟨i, hi⟩ := ha
  obtain ⟨j, hj⟩ := hb
  obtain ⟨k, hk⟩ := hc
  cases i <;> cases j <;> cases k <;> simp_all

/-- Model the existing OS writer lock or a set of bounded readers.
    A growth call by a reader requires both slots until full parking. -/
inductive Admission where
  | writer (pid : Nat)
  | readers (slots : Bool → Option Nat)

def Admission.admitted (state : Admission) (pid : Nat) : Prop :=
  match state with
  | .writer p => p = pid
  | .readers slots => ∃ i, slots i = some pid

def Admission.mayGrow (state : Admission) (pid : Nat) : Prop :=
  match state with
  | .writer p => p = pid
  | .readers slots => ∀ i, slots i = some pid

theorem growth_is_exclusive (state : Admission) (a b : Nat)
    (growth : state.mayGrow a) (live : state.admitted b) : a = b := by
  cases state with
  | writer p => exact Eq.trans (Eq.symm growth) live
  | readers slots =>
    obtain ⟨i, hi⟩ := live
    exact Option.some.inj ((growth i).symm.trans hi)

theorem capture_exclusion (owner : Option Nat) (a b : Nat)
    (ha : owner = some a) (hb : owner = some b) : a = b :=
  Option.some.inj (ha.symm.trans hb)

/-- Windows checks again with the original context pushed. Linux can
    consult its monitor only outside of CUDA's locked state. -/
theorem fresh_room (available peak : Nat)
    (enough : available ≥ pairMargin / 2)
    (check : peak ≤ available - pairMargin / 2) :
    peak + pairMargin / 2 ≤ available := by omega

/-- Every successful release commits at most one observation. Failed
    drain, reservation and lock attempts leave the previous history intact. -/
def commitSample {α : Type} (prior next : α) (released : Bool) : α :=
  if released then next else prior

theorem retries_preserve_sample {α : Type} (prior : α) (xs : List α) :
    xs.foldl (fun s x => commitSample s x false) prior = prior := by
  induction xs with
  | nil => rfl
  | cons x xs ih => exact ih

/-- Eight independent upload and readback pairs replace four pairs
    at twice the chunk size. Slot selection preserves the lane even
    when workers finish in a different order. -/
def poolBytes : Nat := 2 * 8 * (2 * 1024 * 1024)

theorem staging_budget : poolBytes = 2 * 4 * (4 * 1024 * 1024) ∧
    poolBytes = 33554432 := by decide

theorem staging_lanes (i : Nat) :
    i % 8 % 4 = i % 4 ∧ (i + 8) % 8 = i % 8 ∧
    ∀ j, i < j → j < i + 8 → j % 8 ≠ i % 8 := by
  refine ⟨by omega, by omega, ?_⟩
  intro j hj h
  omega

def gate (f : Bool → Bool → Bool) : List Nat :=
  (List.range 4).map fun i => (f (i.testBit 0) (i.testBit 1)).toNat

def dueTable : List Nat :=
  (List.range 8).map fun i =>
    (yieldDue (i.testBit 0) (i.testBit 1) (i.testBit 2)).toNat

theorem bounded (r : Nat) : 1000 ≤ quantum r ∧ quantum r ≤ 4000 := by
  unfold quantum
  split <;> first | decide | split <;> decide

theorem no_contention (expired idle : Bool) :
    yieldDue false expired idle = false := by simp [yieldDue]

theorem no_early_release (o p : Bool) (h : releaseOK o p = true) :
    o = true ∧ p = true := by simpa [releaseOK] using h

theorem no_early_resume (o r : Bool) (h : openOK o r = true) :
    o = true ∧ r = true := by simpa [openOK] using h

/-- If the lock has a unique holder, two different workers cannot admit
    submissions, including while the old owner is restoring. -/
theorem unique_admission (holder : Option Nat) (a b : Nat) (ra rb : Bool)
    (ha : openOK (holder == some a) ra = true)
    (hb : openOK (holder == some b) rb = true) : a = b := by
  have ea : holder = some a := by simpa using (no_early_resume _ _ ha).1
  have eb : holder = some b := by simpa using (no_early_resume _ _ hb).1
  exact Option.some.inj (ea.symm.trans eb)

theorem due_encoding (w e i : Bool) :
    dueTable[w.toNat + 2 * e.toNat + 4 * i.toNat]? = some (yieldDue w e i).toNat := by
  cases w <;> cases e <;> cases i <;> decide

theorem gate_encoding (a b : Bool) :
    (gate releaseOK)[a.toNat + 2 * b.toNat]? = some (releaseOK a b).toNat ∧
    (gate openOK)[a.toNat + 2 * b.toNat]? = some (openOK a b).toNat := by
  cases a <;> cases b <;> decide

/-- The first desktop can enroll a user only with a matching receipt and
    no previous choice. A matching receipt identifies this kit and GPU. -/
def defaultOn (current failed saved : Bool) (steps bytes turns : Nat) : Bool :=
  current && !failed && !saved && steps == 5 && bytes == 75497472 && 9 ≤ turns

theorem defaultOn_iff (c f s : Bool) (n b t : Nat) :
    defaultOn c f s n b t = true ↔
    c = true ∧ f = false ∧ s = false ∧ n = 5 ∧ b = 75497472 ∧ 9 ≤ t := by
  simp [defaultOn, and_assoc]

theorem opt_out_wins (c f : Bool) (n b t : Nat) :
    defaultOn c f true n b t = false := by simp [defaultOn]

end VRAMShift.Automatic
