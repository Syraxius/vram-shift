import VRAMShift.Residency

namespace VRAMShift.Desktop

/-- All quantities are in MiB. Reclaimable VRAM excludes foreign allocations.
    Staging is included in both the commit and page-lock requests. -/
def shortfall (device commit pins need backing locked : Nat) : Nat :=
  max (need - device) (max (backing - commit) (locked - pins))

theorem fits_iff (d c p n b l : Nat) :
    shortfall d c p n b l = 0 ↔ n ≤ d ∧ b ≤ c ∧ l ≤ p := by
  unfold shortfall
  omega

/-- One entry per outstanding demand, oldest first. Zero means hold.
    A saturated age always beats a fresh interactive arrival. -/
structure Request where
  slot : Nat
  rank : Nat
  age : Nat

def score (owner slice idle : Nat) (r : Request) : Nat :=
  if owner > 0 ∧ idle < 250 ∧ slice < 2000 ∧
      (slice < 250 ∨ r.rank != 3 ∨ owner ≥ r.rank) then 0
  else if r.age ≥ 60000 then 4
  else if idle ≥ 250 ∨ owner < r.rank ∨ (owner = r.rank ∧ r.age ≥ 15000)
    then min 3 r.rank else 0

theorem interactive_ready (o s i a : Nat) (lower : o < 3) (ready : s ≥ 250) :
    3 ≤ score o s i ⟨1, 3, a⟩ := by
  simp [score, Nat.not_lt_of_ge ready, lower, Nat.not_le_of_lt lower]
  split <;> omega

def select (value : Request → Nat) : List Request → Option Request
  | [] => none
  | x :: xs =>
    let best := select value xs
    if value x > 0 ∧ (best.map value).getD 0 ≤ value x then some x else best

theorem selected_member {f : Request → Nat} {q : List Request} {r : Request}
    (h : select f q = some r) : r ∈ q := by
  induction q with
  | nil => simp [select] at h
  | cons a q ih =>
    simp only [select] at h
    split at h
    · cases h; exact List.mem_cons_self
    · exact List.mem_cons_of_mem _ (ih h)

theorem overdue_first (o s i : Nat) (r : Request) (q : List Request)
    (ready : s ≥ 2000 ∨ i ≥ 250 ∨ o = 0) (old : r.age ≥ 60000) :
    select (score o s i) (r :: q) = some r := by
  have top : score o s i r = 4 := by unfold score; repeat' first | omega | split
  have bound : ((select (score o s i) q).map (score o s i)).getD 0 ≤ 4 := by
    cases select (score o s i) q with
    | none => exact Nat.zero_le _
    | some y =>
      change score o s i y ≤ 4
      unfold score
      repeat' first | omega | split
  simp [select, top, bound]

/-- After saturation, each safe opportunity removes the FIFO head. New
    arrivals join at the tail. The caller supplies ordered, monotone ages
    and successful handoffs. The bound counts opportunities, not seconds. -/
def turns (o s i : Nat) (suffix : Nat → List Request) : Nat → List Request → List Nat
  | 0, _ => []
  | n+1, q =>
    match select (score o s i) q with
    | none => []
    | some r => r.slot :: turns o s i suffix n (q.tail ++ suffix n)

theorem finite_wait (o s i : Nat) (suffix : Nat → List Request)
    (ready : s ≥ 2000 ∨ i ≥ 250 ∨ o = 0) (r : Request) (old : r.age ≥ 60000)
    (ahead behind : List Request) (fifo : ∀ x ∈ ahead, x.age ≥ r.age) :
    r.slot ∈ turns o s i suffix (ahead.length + 1) (ahead ++ r :: behind) := by
  induction ahead generalizing behind with
  | nil => simp [turns, overdue_first o s i r behind ready old]
  | cons a rest ih =>
    have aged := Nat.le_trans old (fifo a (by simp))
    have tail := ih (behind ++ suffix (rest.length + 1)) (fun x h => fifo x (by simp [h]))
    simp only [List.length_cons, List.cons_append, turns, overdue_first o s i a _ ready aged,
      List.tail_cons, List.append_assoc]
    exact List.mem_cons_of_mem _ tail

/-- Release a pending request only after checking the same live grant and
    the observed state of its driver. The host supplies the two observations. -/
def admit (s : Residency.Session) (job : Job) (epoch : Nat)
    (running observed : Bool) : Bool :=
  running && observed && s.epoch == epoch &&
    s.lease == some ⟨job, .running⟩

theorem admit_iff (s : Residency.Session) (job : Job) (epoch : Nat)
    (running observed : Bool) :
    admit s job epoch running observed = true ↔
      running = true ∧ observed = true ∧ s.epoch = epoch ∧
        s.lease = some ⟨job, .running⟩ := by
  simp [admit, and_assoc]

/-- The host checks the two server types and the owner's explicit opt-in.
    Even an aged request cannot interrupt an equal or higher priority owner. -/
def interrupt (s : Residency.Session) (owner : Job) (epoch : Nat)
    (request : Job) (enabled : Bool) : Bool :=
  admit s owner epoch true enabled && decide (priority owner < priority request)

theorem interrupt_iff (s : Residency.Session) (owner request : Job) (epoch : Nat)
    (enabled : Bool) :
    interrupt s owner epoch request enabled = true ↔
      enabled = true ∧ s.epoch = epoch ∧ s.lease = some ⟨owner, .running⟩ ∧
        priority owner < priority request := by
  simp [interrupt, admit_iff, and_assoc]

theorem interrupt_stale (s : Residency.Session) (owner request : Job) (epoch : Nat)
    (enabled : Bool) (stale : s.epoch ≠ epoch) :
    interrupt s owner epoch request enabled = false := by
  simp [interrupt, admit, stale]

theorem no_stale_admission (s : Residency.Session) (j : Job) (e : Nat)
    (running observed : Bool) (stale : s.epoch ≠ e) :
    admit s j e running observed = false := by
  simp [admit, stale]

end VRAMShift.Desktop

namespace VRAMShift.Desktop

/-- Snapshot eligibility at a drained gate. A native allocation is already
    mapped locally and its private handle was released by the allocator.
    Client-owned VMM mappings require validated read or read/write access
    on the same device. Restore reestablishes the original permissions. -/
def eligible (direct mapped released accessible : Bool) : Bool :=
  mapped && (!direct || (released && accessible))

theorem eligible_direct (mapped released accessible : Bool) :
    eligible true mapped released accessible = true ↔
      mapped = true ∧ released = true ∧ accessible = true := by
  simp [eligible]

/-- Fully mapped memory with an application-held handle stays backed. Only
    the snapshot group contributes to the broker's reclaimable budget. -/
def disposition (d m r w : Bool) : Nat :=
  if eligible d m r w then 1 else if d && m && !r && w then 2 else 0

theorem snapshot_iff (d m r w : Bool) :
    disposition d m r w = 1 ↔ eligible d m r w = true := by
  cases d <;> cases m <;> cases r <;> cases w <;> decide

theorem stays_backed (d m r w : Bool) :
    disposition d m r w = 2 ↔ d = true ∧ m = true ∧ r = false ∧ w = true := by
  cases d <;> cases m <;> cases r <;> cases w <;> decide

def eligibilityTable : List Nat :=
  (List.range 16).map fun i =>
    disposition (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3)

theorem native_index (d m r w : Bool) :
    eligibilityTable[d.toNat + 2*m.toNat + 4*r.toNat + 8*w.toNat]? =
      some (disposition d m r w) := by
  cases d <;> cases m <;> cases r <;> cases w <;> decide

structure Mapping where
  direct : Bool
  mapped : Bool
  released : Bool
  accessible : Bool

def moves (b : Mapping) := disposition b.direct b.mapped b.released b.accessible == 1

theorem partition_bound (blocks : List Mapping) (cost : Mapping → Nat) :
    ((blocks.filter moves).map cost).sum ≤ (blocks.map cost).sum := by
  induction blocks with
  | nil => simp
  | cons b rest ih =>
    cases h : moves b <;> simp [h] <;> omega

def canPark (unsafePath activeCall capture : Bool) (blocks : List Mapping) : Bool :=
  !unsafePath && !activeCall && !capture &&
    blocks.all (fun b => eligible b.direct b.mapped b.released b.accessible)

theorem park_safe {u a c : Bool} {blocks : List Mapping}
    (allowed : canPark u a c blocks = true) (b : Mapping) (member : b ∈ blocks) :
    u = false ∧ a = false ∧ c = false ∧ b.mapped = true ∧
      (b.direct = true → b.released = true ∧ b.accessible = true) := by
  simp only [canPark, Bool.and_eq_true, Bool.not_eq_true', List.all_eq_true] at allowed
  obtain ⟨⟨⟨hu, ha⟩, hc⟩, all⟩ := allowed
  have ok := all b member
  simp only [eligible, Bool.and_eq_true, Bool.or_eq_true, Bool.not_eq_true'] at ok
  refine ⟨hu, ha, hc, ok.1, fun hd => ?_⟩
  simpa [hd] using ok.2

end VRAMShift.Desktop

namespace VRAMShift.Desktop

/-- Headroom for other allocations includes context and pressure margins. -/
def retain (free movable need : Nat) := min movable (free + movable - need)

theorem retain_bounded (free movable need : Nat) : retain free movable need ≤ movable ∧
    (need ≤ free + movable → need + retain free movable need ≤ free + movable) ∧
    (free + movable ≤ need → retain free movable need = 0) := by
  unfold retain
  omega

/-- Reuse requires either an unchanged mutation generation or protection
    throughout the generation. Changing permissions invalidates the copy. -/
def reuse (valid protectedBlock unchanged : Bool) : Bool :=
  valid && (protectedBlock || unchanged)

theorem reuse_sound {α : Type} {gpu host : α} {valid ro same : Bool}
    (immutable : valid = true → ro = true → gpu = host)
    (unchanged : valid = true → same = true → gpu = host)
    (h : reuse valid ro same = true) : gpu = host := by
  simp [reuse] at h
  rcases h with ⟨v, p | s⟩
  · exact immutable v p
  · exact unchanged v s

theorem write_forces_save (valid : Bool) : reuse valid false false = false := by
  simp [reuse]

end VRAMShift.Desktop

namespace VRAMShift.Desktop

/-- After an open-gate probe, check the result under the admission lock.
    The two snapshots must be in the same single-context lifetime. -/
def canSeal (completed stable clear : Bool) : Bool := completed && stable && clear

def sealTable : List Nat :=
  (List.range 8).map fun i =>
    if canSeal (i.testBit 0) (i.testBit 1) (i.testBit 2) then 1 else 0

theorem seal_native_index (ready stable clear : Bool) :
    sealTable[ready.toNat + 2*stable.toNat + 4*clear.toNat]? = some 1 ↔
    canSeal ready stable clear = true := by
  cases ready <;> cases stable <;> cases clear <;> decide

/-- A context event covers only its recorded prefix. The host increments the
    admission counter on entry, including reads, and refuses counter wrap.
    No later admitted work can escape the completed prefix at commit. -/
theorem sealed_prefix {start now : Nat} {done : Nat → Prop} {ready clean : Bool}
    (event : ready = true → ∀ i < start, done i)
    (commit : canSeal ready (decide (now = start)) clean = true) :
    clean = true ∧ now = start ∧ ∀ i < now, done i := by
  simp [canSeal] at commit
  obtain ⟨⟨ok, eq⟩, clear⟩ := commit
  exact ⟨clear, eq, eq.symm ▸ event ok⟩

theorem intervening_call_retries (start extra : Nat) (ready clean : Bool) :
    canSeal ready (decide (start + extra + 1 = start)) clean = false := by
  have h : start + extra + 1 ≠ start := by omega
  simp [canSeal, h]

/-- A parked worker may shed optional mappings only between leases.
    The controller additionally binds the epoch to the process pipe. -/
def canTrim (s : Residency.Session) (id : Nat) : Bool :=
  decide (s.lease = none ∧ 0 < id ∧ id ≤ s.epoch)

theorem trim_idle {s : Residency.Session} {id : Nat} (h : canTrim s id = true) :
    s.lease = none ∧ 0 < id ∧ id ≤ s.epoch := by simpa [canTrim] using h

/-- Only the opt-in layer API can admit work during a restore. -/
def layerAllowed (restoring declared ready : Bool) := restoring && declared && ready

def layerTable : List Nat :=
  (List.range 8).map fun i =>
    if layerAllowed (i.testBit 0) (i.testBit 1) (i.testBit 2) then 1 else 0

theorem layer_index (r d v : Bool) :
    layerTable[r.toNat + 2*d.toNat + 4*v.toNat]? = some 1 ↔
    r = true ∧ d = true ∧ v = true := by
  cases r <;> cases d <;> cases v <;> decide

/-- The adapter promises complete dependencies. The worker publishes a
    block only after verification or if the mapping has stayed resident. -/
theorem layer_safe {touches ready : Nat → Prop} {deps : List Nat}
    {restoring declared checked : Bool}
    (complete : declared = true → ∀ b, touches b → b ∈ deps)
    (verified : checked = true → ∀ b ∈ deps, ready b)
    (admit : layerAllowed restoring declared checked = true) :
    restoring = true ∧ ∀ b, touches b → ready b := by
  simp [layerAllowed] at admit
  exact ⟨admit.1.1, fun b h => verified admit.2 b (complete admit.1.2 b h)⟩

end VRAMShift.Desktop
