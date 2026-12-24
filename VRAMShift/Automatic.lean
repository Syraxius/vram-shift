import VRAMShift.Pacing

/- OS locks supply mutual exclusion. Both workers use the tables emitted from
   this module. The driver must attest to parking and restoration. -/
namespace VRAMShift.Automatic

def quantum (rank : Nat) : Nat :=
  if rank == 0 then 1000 else if rank == 2 then 4000 else 2000

def yieldDue (waiting elapsed idle : Bool) := waiting && (elapsed || idle)
def releaseOK (owned parked : Bool) := owned && parked
def openOK (owned ready : Bool) := owned && ready

/-- At closure all ordinary reader stripes are fenced, and the slow
    path is protected by the gate mutex. Captures span host calls. -/
def canClose (due ready quiescent outside safe : Bool) : Bool :=
  due && ready && quiescent && outside && safe

/-- Model one atomic word per Linux admission stripe. The low 30 bits
    count calls. The high two bits record activity and a closed fence. -/
def readerLimit : Nat := 1073741824
def stripeCount : Nat := 16

structure Readers where
  count : Nat
  touched : Bool
  fenced : Bool

def Readers.word (s : Readers) : Nat :=
  s.count + s.touched.toNat * readerLimit + s.fenced.toNat * (2 * readerLimit)

def Readers.enter (s : Readers) : Option Readers :=
  if s.fenced || s.count + 1 ≥ readerLimit then none
  else some {s with count := s.count + 1, touched := true}

def Readers.fence (s : Readers) : Readers := {s with fenced := true}

theorem reader_word (s : Readers) (bound : s.count < readerLimit) :
    s.word < 4294967296 ∧ s.word % readerLimit = s.count := by
  rcases s with ⟨n,t,f⟩
  cases t <;> cases f <;> simp [Readers.word, readerLimit] at * <;> omega

theorem reader_enter (s t : Readers) (ok : s.enter = some t) :
    s.fenced = false ∧ t.count = s.count + 1 ∧ t.count < readerLimit ∧
    t.touched = true ∧ t.fenced = false := by
  unfold Readers.enter at ok
  split at ok
  · contradiction
  · rename_i can
    simp at can ok
    subst t
    simp [can.1, can.2]

theorem reader_leave (s : Readers) (busy : 0 < s.count) :
    ({s with count := s.count - 1} : Readers).word = s.word - 1 := by
  simp only [Readers.word]
  omega

/-- A successful admission racing with a fence is either reflected in
    the nonempty count, or it cannot enter under that fence. -/
theorem admission_or_fence (s : Readers) :
    s.fence.enter = none ∧ (∀ t, s.enter = some t → 0 < t.fence.count) := by
  refine ⟨by simp [Readers.fence, Readers.enter], ?_⟩
  intro t h
  change 0 < t.count
  rw [(reader_enter s t h).2.1]
  omega

def drained (slow : Nat) (stripes : List Readers) : Bool :=
  slow == 0 && stripes.all (fun s => s.count == 0)

theorem striped_close (slow : Nat) (stripes : List Readers) (d r c p : Bool)
    (closed : canClose d r (drained slow stripes) c p = true) :
    slow = 0 ∧ ∀ s ∈ stripes.map Readers.fence, s.count = 0 ∧ s.enter = none := by
  simp [canClose, drained, and_assoc] at closed
  refine ⟨closed.2.2.1, ?_⟩
  intro s h
  obtain ⟨x, member, rfl⟩ := List.mem_map.mp h
  exact ⟨closed.2.2.2.1 x member, (admission_or_fence x).1⟩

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

/-- Reserve only unused room in one half. Each reader gets one nonrenewable
    allowance on the initial pairing, even if the allocator subsequently frees. -/
def scratchCap : Nat := 64 * 1024 * 1024
def scratchQuantum : Nat := 2 * 1024 * 1024
def allowance (total peak : Nat) : Nat :=
  min scratchCap ((total - pairMargin) / 2 - peak)

def chargedBytes (n q : Nat) : Nat :=
  if n % q = 0 then n else n + (q - n % q)

def debit (left n q : Nat) : Option Nat :=
  if 0 < n ∧ 0 < q ∧ q ≤ left ∧ chargedBytes n q ≤ left then
    some (left - chargedBytes n q)
  else none

theorem debit_bounded (left n q rest : Nat) (cap : left ≤ scratchCap)
    (ok : debit left n q = some rest) :
    0 < n ∧ n ≤ chargedBytes n q ∧ rest + chargedBytes n q = left ∧
    rest < left ∧ n + q < 2^64 := by
  simp only [debit] at ok
  split at ok
  · have := Option.some.inj ok
    unfold scratchCap at cap
    have h : n ≤ chargedBytes n q := by unfold chargedBytes; split <;> omega
    omega
  · contradiction

/-- A history of successful debits in one grant, in gate order. Free and
    failure never refund a debit. A rejected request requires exclusivity. -/
inductive ScratchHistory : Nat → Nat → Nat → Prop
  | empty (initial : Nat) : ScratchHistory initial initial 0
  | spend {initial left total n q rest : Nat}
      (prior : ScratchHistory initial left total) (ok : debit left n q = some rest) :
      ScratchHistory initial rest (total + n)

theorem cumulative_bound {initial left total : Nat} (cap : initial ≤ scratchCap)
    (history : ScratchHistory initial left total) : left + total ≤ initial := by
  induction history with
  | empty => omega
  | spend prior ok ih =>
    have h := debit_bounded _ _ _ _ (by omega) ok
    omega

theorem debit_rounds_up (n q : Nat) (pos : 0 < q) :
    chargedBytes n q = ((n + q - 1) / q) * q := by
  have small := Nat.mod_lt n pos
  have eq := Nat.mod_add_div n q
  unfold chargedBytes
  split
  · have div : (n + q - 1) / q = n / q := by
      apply Nat.div_eq_of_lt_le
      · rw [Nat.mul_comm]; omega
      · rw [Nat.mul_comm, Nat.mul_add, Nat.mul_one]; omega
    rw [div, Nat.mul_comm]; omega
  · have div : (n + q - 1) / q = n / q + 1 := by
      apply Nat.div_eq_of_lt_le
      · rw [Nat.mul_comm, Nat.mul_add, Nat.mul_one]; omega
      · rw [Nat.mul_comm, Nat.mul_add, Nat.mul_one, Nat.mul_add, Nat.mul_one]; omega
    rw [div, Nat.mul_comm, Nat.mul_add, Nat.mul_one]; omega

theorem reserve_survives_scratch (t a b x y : Nat) (ha : room t a) (hb : room t b)
    (xa : x ≤ allowance t a) (yb : y ≤ allowance t b) :
    (a + x) + (b + y) + pairMargin ≤ t := by
  simp [room] at ha hb
  unfold allowance at xa yb
  omega

/-- A physical driver reservation occupies space once across the pair.
    Both readers have to qualify against usable device capacity. -/
theorem reserve_on_device (t r a b x y : Nat) (hr : r ≤ t)
    (ha : room (t-r) a) (hb : room (t-r) b)
    (xa : x ≤ allowance (t-r) a) (yb : y ≤ allowance (t-r) b) :
    r + (a+x) + (b+y) + pairMargin ≤ t := by
  have := reserve_survives_scratch (t-r) a b x y ha hb xa yb
  omega

theorem concurrent_histories {t r a b x y l₁ l₂ s₁ s₂ : Nat}
    (hr : r ≤ t) (ha : room (t-r) a) (hb : room (t-r) b)
    (ia : s₁ ≤ allowance (t-r) a) (ib : s₂ ≤ allowance (t-r) b)
    (xa : ScratchHistory s₁ l₁ x) (yb : ScratchHistory s₂ l₂ y) :
    r + (a+x) + (b+y) + pairMargin ≤ t := by
  have h₁ := cumulative_bound (Nat.le_trans ia (Nat.min_le_left _ _)) xa
  have h₂ := cumulative_bound (Nat.le_trans ib (Nat.min_le_left _ _)) yb
  exact reserve_on_device t r a b x y hr ha hb (by omega) (by omega)

theorem scratch_monotone (free base reserved granted : Nat) (ok : base + reserved ≤ free) :
    min granted (free - base - reserved) ≤ granted ∧
    base + min granted (free - base - reserved) + reserved ≤ free := by omega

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
    Growth beyond reserved bytes requires both slots until full parking. -/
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

/-- One optional idle observation per first grant. The controller reopens
    admission between observations, revokes the first one on activity, and
    consumes it even if the next checkpoint fails. -/
def initialProbe (initial unused quiet bounded : Bool) : Bool :=
  initial && unused && quiet && bounded

def idlePrior (initial valid unchanged spaced : Bool) : Bool :=
  initial && valid && unchanged && spaced

def fourFlags (f : Bool → Bool → Bool → Bool → Bool) : List Nat :=
  (List.range 16).map fun i =>
    (f (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3)).toNat

theorem four_encoding (f : Bool → Bool → Bool → Bool → Bool) (a b c d : Bool) :
    (fourFlags f)[a.toNat + 2*b.toNat + 4*c.toNat + 8*d.toNat]? =
      some (f a b c d).toNat := by
  cases a <;> cases b <;> cases c <;> cases d <;> rfl

theorem initial_probe_requires_idle (i u q b : Bool)
    (ok : initialProbe i u q b) : i = true ∧ u = true ∧ q = true ∧ b = true := by
  simpa [initialProbe, and_assoc] using ok

def idleUsable (valid initial : Bool) (before after start finish : Nat) : Bool :=
  idlePrior initial valid (before == after) (decide (start ≤ finish ∧ quietMs ≤ finish - start))

theorem idle_window (v i : Bool) (a b t u : Nat)
    (ok : idleUsable v i a b t u) :
    v = true ∧ i = true ∧ a = b ∧ t + quietMs ≤ u := by
  simp [idleUsable, idlePrior, and_assoc] at ok
  exact ⟨ok.2.1, ok.1, ok.2.2.1, by omega⟩

theorem idle_once (i : Bool) (a b t u : Nat) :
    idleUsable false i a b t u = false ∧ initialProbe i false true true = false := by
  simp [idleUsable, idlePrior, initialProbe]

/-- Even on a fast return the ordinary footprint and drift checks apply.
    A higher second measurement cannot be hidden by the first. -/
theorem idle_capacity (t t' a b : Nat)
    (ok : pairOK (decide (t = t' ∧ max a b - min a b ≤ sampleDrift))
      (room t' (max a b)) (decide (a > 0 ∧ b > 0))) :
    t = t' ∧ a > 0 ∧ b > 0 ∧ a ≤ b + sampleDrift ∧ b ≤ a + sampleDrift ∧
    2 * a + pairMargin ≤ t ∧ 2 * b + pairMargin ≤ t := by
  simp [pairOK, room] at ok
  omega

/-- A cold owner behind an active writer can reserve both resident
    slots on the shared lease. Only a confirmed safe point with a bounded
    footprint can return one of those slots to a waiting reader. -/
def shareHere (both stable joining clear : Bool) : Bool :=
  both && stable && joining && clear

theorem share_here_requires_all (a b c d : Bool)
    (ok : shareHere a b c d) : a = true ∧ b = true ∧ c = true ∧ d = true := by
  simpa [shareHere, and_assoc] using ok

def bothSlots (owner : Nat) : Admission := .readers (fun _ => some owner)
def giveSecond (owner : Nat) (joining : Option Nat) : Admission :=
  .readers fun i => if i then joining else some owner

theorem both_slots_exclusive (o p : Nat) (live : (bothSlots o).admitted p) :
    o = p ∧ (bothSlots o).mayGrow o := by
  simp [bothSlots, Admission.admitted] at live
  exact ⟨live, fun _ => rfl⟩

theorem give_second_keeps_owner (o : Nat) (p : Option Nat) :
    (giveSecond o p).admitted o := by
  exact ⟨false, rfl⟩

theorem give_second_no_growth (o p : Nat) (distinct : o ≠ p) :
    (giveSecond o (some p)).admitted p ∧
    ∀ q, ¬ (giveSecond o (some p)).mayGrow q := by
  refine ⟨⟨true, rfl⟩, ?_⟩
  intro q grow
  have a : o = q := Option.some.inj (grow false)
  have b : p = q := Option.some.inj (grow true)
  exact distinct (a.trans b.symm)

theorem give_second_safe (o p t a b x y : Nat) (clear stable joining : Bool)
    (ok : shareHere true stable joining clear)
    (ours : pairOK stable (room t a) true)
    (theirs : pairOK joining (room t b) true)
    (xa : x ≤ a) (yb : y ≤ b) :
    (giveSecond o (some p)).admitted o ∧ (giveSecond o (some p)).admitted p ∧
    clear = true ∧ x + y + pairMargin ≤ t := by
  exact ⟨give_second_keeps_owner o _, ⟨true, rfl⟩, (share_here_requires_all _ _ _ _ ok).2.2.2,
    (pair_room t a b x y stable joining true true ours theirs xa yb).2.2⟩

/-- A parked peer may advertise readiness before its next request. Such
    interest alone cannot consume a running quantum or request a save. -/
def demandDue (regular interest elapsed idle : Bool) : Bool :=
  yieldDue regular elapsed idle || (interest && idle)

theorem standby_only_idle (hint expired idle : Bool) :
    demandDue false hint expired idle = (hint && idle) := by
  simp [demandDue, yieldDue]

theorem queue_keeps_deadline (hint expired idle : Bool) :
    demandDue true hint expired idle = yieldDue true expired idle := by
  cases hint <;> cases expired <;> cases idle <;> decide

/-- A second signal lasts only during actual demand from a qualified
    reader. During a busy interval it can initiate a measurement but can
    never queue a save. An ordinary waiter retains priority. -/
def activeRequest (regular dual joining live : Bool) : Bool :=
  !regular && dual && joining && live

theorem active_requires_peer (r d j l : Bool) (ok : activeRequest r d j l) :
    r = false ∧ d = true ∧ j = true ∧ l = true := by
  simpa [activeRequest, and_assoc] using ok

/-- At a closed gate, either decline (0), start or restart one pair of
    observations (1), or validate the second (2). Invalid telemetry or a
    lost request always declines. Never mix samples across growth. -/
def activeStep (ok sampled grew restarted : Bool) : Nat :=
  if !ok then 0 else if !sampled then 1 else if !grew then 2
  else if restarted then 0 else 1

def activeTable : List Nat :=
  (List.range 16).map fun i => activeStep (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3)

theorem active_encoding (a b c d : Bool) :
    activeTable[a.toNat + 2*b.toNat + 4*c.toNat + 8*d.toNat]? = some (activeStep a b c d) := by
  cases a <;> cases b <;> cases c <;> cases d <;> rfl

theorem active_second (a b c d : Bool) :
    (activeStep a b c d = 2 ↔ a = true ∧ b = true ∧ c = false) ∧
    activeStep a true true true = 0 ∧ activeStep false b c d = 0 := by
  cases a <;> cases b <;> cases c <;> cases d <;> decide

def activeAccept (second spaced proven live : Bool) : Bool :=
  second && spaced && proven && live

theorem active_stable_window (r d j l a b c e proof : Bool) (t u : Nat)
    (ok : activeAccept (activeStep a b c e == 2)
      (decide (t ≤ u ∧ quietMs ≤ u - t)) proof (activeRequest r d j l)) :
    r = false ∧ d = true ∧ j = true ∧ l = true ∧ b = true ∧ c = false ∧
    proof = true ∧ t + quietMs ≤ u := by
  simp [activeAccept, and_assoc] at ok
  obtain ⟨step, time, gap, good, live⟩ := ok
  obtain ⟨_, sampled, unchanged⟩ := (active_second a b c e).1.mp step
  obtain ⟨clear, dual, hint, actual⟩ := active_requires_peer r d j l live
  exact ⟨clear, dual, hint, actual, sampled, unchanged, good, by omega⟩

/-- A latch survives an arbitrary number of intervening submissions. -/
theorem growth_latch (xs : List Bool) :
    xs.foldl (· || ·) false = false ↔ true ∉ xs := by
  have keep (ys : List Bool) : ys.foldl (· || ·) true = true := by
    induction ys with
    | nil => rfl
    | cons y ys ih => simpa using ih
  induction xs with
  | nil => simp
  | cons x xs ih => cases x <;> simp [ih, keep]

/-- Tie active qualification to the cumulative allocation proof. The
    samples must cover the clients' footprints. Reserved device memory
    and all scratch charges are counted even across multiple debits. -/
theorem active_pair_bound {total reserved a b x y sx sy lx ly t u : Nat}
    (r d j l sampled restarted stable live : Bool) (growth : List Bool)
    (hr : reserved ≤ total)
    (ok : activeAccept
      (activeStep (room (total - reserved) a) sampled (growth.foldl (· || ·) false)
        restarted == 2)
      (decide (t ≤ u ∧ quietMs ≤ u - t)) (pairOK stable (room (total - reserved) a) live)
      (activeRequest r d j l))
    (hb : room (total - reserved) b)
    (ia : sx ≤ allowance (total - reserved) a) (ib : sy ≤ allowance (total - reserved) b)
    (xa : ScratchHistory sx lx x) (yb : ScratchHistory sy ly y) :
    r = false ∧ d = true ∧ j = true ∧ l = true ∧ true ∉ growth ∧ t + quietMs ≤ u ∧
    reserved + (a + x) + (b + y) + pairMargin ≤ total := by
  obtain ⟨queue, dual, hint, actual, _, clear, verified, gap⟩ :=
    active_stable_window _ _ _ _ _ _ _ _ _ _ _ ok
  have ha := (Bool.and_eq_true_iff.mp (Bool.and_eq_true_iff.mp verified).1).2
  exact ⟨queue, dual, hint, actual, (growth_latch growth).mp clear, gap,
    concurrent_histories hr ha hb ia ib xa yb⟩

/-- Only a drain previously requested for the ordinary queue can be
    carried across an activity update. A cancelled probe has no credit. -/
def carryDrain (closed ordinary regular : Bool) : Bool :=
  closed && ordinary && regular

theorem drain_priority (closed ordinary regular : Bool) :
    carryDrain closed ordinary regular = true ↔
    closed = true ∧ ordinary = true ∧ regular = true := by
  simp [carryDrain, and_assoc]

def standbyAction (regular dual eligible : Bool) : Nat :=
  if regular then 2 else if dual && eligible then 1 else 0

def standbyTable : List Nat :=
  (List.range 8).map fun i => standbyAction (i.testBit 0) (i.testBit 1) (i.testBit 2)

theorem standby_encoding (r d e : Bool) :
    standbyTable[r.toNat + 2*d.toNat + 4*e.toNat]? = some (standbyAction r d e) := by
  cases r <;> cases d <;> cases e <;> rfl

theorem standby_action_safe (r d e : Bool) :
    (standbyAction r d e = 2 ↔ r = true) ∧
    (standbyAction r d e = 1 ↔ r = false ∧ d = true ∧ e = true) := by
  cases r <;> cases d <;> cases e <;> decide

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

/-- Startup has to allocate. A client returning from a shared growth
    event must demonstrate stability on turns without new allocations.
    Invalid observations retire the previous sample as well. -/
def maySample (writer probation grew : Bool) : Bool :=
  writer && !(probation && grew)

def sampleTable : List Nat :=
  (List.range 8).map fun i =>
    (maySample (i.testBit 0) (i.testBit 1) (i.testBit 2)).toNat

theorem sample_encoding (w p g : Bool) :
    sampleTable[w.toNat + 2*p.toNat + 4*g.toNat]? = some (maySample w p g).toNat := by
  cases w <;> cases p <;> cases g <;> decide

def stableAfterGrowth (writer grew valid : Bool) : Bool :=
  maySample writer true grew && valid

theorem reentry_needs_two_fresh_samples (w g v w' g' v' : Bool) :
    (stableAfterGrowth w g v && stableAfterGrowth w' g' v') = true ↔
    w = true ∧ g = false ∧ v = true ∧ w' = true ∧ g' = false ∧ v' = true := by
  simp [stableAfterGrowth, maySample, and_assoc]

theorem continued_growth_exclusive (w v : Bool) :
    stableAfterGrowth w true v = false := by simp [stableAfterGrowth, maySample]

def gate (f : Bool → Bool → Bool) : List Nat :=
  (List.range 4).map fun i => (f (i.testBit 0) (i.testBit 1)).toNat

/-- Outcomes are 0 for an acquired and released lock, 1 for a conflicting
    lock and 2 for any other error. The second probe is shared, the others
    exclusive. A non-lock error takes the ordinary conservative path. -/
def pollPending (first shared retry : Nat) : Bool :=
  if first == 0 then false else if first != 1 then true
  else if shared == 1 then false else if shared != 0 then true
  else retry != 0

def pollTable : List Nat :=
  (List.range 27).map fun n =>
    (pollPending (n % 3) (n / 3 % 3) (n / 9)).toNat

theorem poll_lookup (a b c : Fin 3) :
    pollTable[a.val + 3*b.val + 9*c.val]? =
      some (pollPending a.val b.val c.val).toNat := by
  revert a b c
  decide

/-- In an error-free observation, a real queue holder has a shared lock.
    A peer looking for the queue holds an exclusive lock. The two cannot
    occupy the signal byte (or Linux file lock) at the same instant. -/
inductive Signal where
  | free | observer | waiter
  deriving DecidableEq

def Signal.conflict (s : Signal) (exclusive : Bool) : Nat :=
  match s with
  | .free => 0
  | .observer => 1
  | .waiter => exclusive.toNat

def observed (a b c : Signal) : Bool :=
  pollPending (a.conflict true) (b.conflict false) (c.conflict true)

theorem persistent_waiter : observed .waiter .waiter .waiter = true := by decide

theorem peer_poll (a c : Signal) : observed a .observer c = false := by
  cases a <;> cases c <;> decide

theorem empty_again (a b : Signal) : observed a b .free = false := by
  cases a <;> cases b <;> decide

theorem pending_requires_conflicts (a b c : Signal) :
    observed a b c = true ↔ a ≠ .free ∧ b ≠ .observer ∧ c ≠ .free := by
  cases a <;> cases b <;> cases c <;> decide

theorem probe_errors (b c : Nat) :
    pollPending 2 b c = true ∧ pollPending 1 2 c = true ∧
    pollPending 1 0 2 = true := by simp [pollPending]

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

/-- The Windows fixed-input experiment relies on an owner promising the
    same immutable mapping through a successful release. An admitted byte
    extent is the full rounded mapping, never a budget-sized prefix. -/
def fileExtent (n : Nat) : Nat := (n + 4095) / 4096 * 4096

def fixedInput (n extent start base address len physical commit : Nat) : Prop :=
  0 < n ∧ n ≤ 34359738368 ∧ 0 < base ∧ start = base ∧
  extent = fileExtent n ∧ base + extent < 2^64 ∧
  0 < len ∧ base ≤ address ∧ len ≤ n ∧ address - base ≤ n - len ∧
  extent ≤ physical / 3 ∧ extent ≤ commit / 3

theorem file_extent_bounds (n : Nat) :
    n ≤ fileExtent n ∧ fileExtent n < n + 4096 := by
  unfold fileExtent
  omega

theorem whole_input {n e s b a l p c : Nat} (ok : fixedInput n e s b a l p c) :
    a + l ≤ b + n ∧ b + n ≤ b + e ∧ b + e < 2^64 ∧ 3*e ≤ min p c := by
  have := file_extent_bounds n
  unfold fixedInput at ok
  omega

/-- Every valid later slice of the owner's file remains strictly within
    the registration boundaries, including the final partial page. -/
theorem all_slices_registered {n e s b a l p c x k : Nat}
    (ok : fixedInput n e s b a l p c)
    (start : b ≤ x) (finish : x+k ≤ b+n) :
    b ≤ x ∧ x+k ≤ b+e := by
  have := whole_input ok
  omega

theorem no_partial_registration {n e s b a l p c : Nat}
    (short : e < fileExtent n ∨ p < 3*fileExtent n ∨ c < 3*fileExtent n) :
    ¬ fixedInput n e s b a l p c := by
  unfold fixedInput
  omega

/-- The fixture issues a release receipt only after the caller stopped
    submitting work, the context drained and the driver accepted release. -/
def releaseInput (ownerDone noCapture drained unregistered popped : Bool) (active : Nat) : Bool :=
  ownerDone && noCapture && drained && unregistered && popped && active == 0

theorem release_input_iff (d c s u p : Bool) (calls : Nat) :
    releaseInput d c s u p calls = true ↔
    d = true ∧ c = true ∧ s = true ∧ u = true ∧ p = true ∧ calls = 0 := by
  simp [releaseInput, and_assoc]

/-- Sample dense startup activity and one transfer per subsequent block.
    Delaying a probe cannot waive any of the full registration checks. -/
def inspectInput (i : Nat) : Bool :=
  decide (0 < i ∧ (i ≤ 64 ∨ (i - 64) % 128 = 0))

def inputQueries (n : Nat) : Nat :=
  if n ≤ 64 then n else 64 + (n - 64) / 128

theorem input_query_step (n : Nat) :
    inputQueries (n+1) = inputQueries n + (inspectInput (n+1)).toNat := by
  by_cases h : inspectInput (n+1) = true
  · rw [h]
    simp [inputQueries, inspectInput] at *
    split <;> split <;> omega
  · rw [Bool.eq_false_iff.mpr h]
    simp [inputQueries, inspectInput] at *
    split <;> split <;> omega

theorem input_query_budget (n : Nat) :
    inputQueries n ≤ n ∧ inputQueries n ≤ 64 + n / 128 := by
  unfold inputQueries
  split <;> omega

def inputBypass (observed queried candidates : Nat) (owns done : Bool) : Prop :=
  0 < observed ∧ queried = inputQueries observed ∧ candidates = 0 ∧
    owns = false ∧ done = false

theorem bypass_never_owns {n q c : Nat} {owns done : Bool}
    (h : inputBypass n q c owns done) :
    owns = false ∧ done = false ∧ c = 0 ∧ 0 < q := by
  unfold inputBypass inputQueries at h
  split at h <;> simp_all <;> omega

/-- A lab-only launch hint. An unpublished, unavailable or stale hardware
    reading can't lower the driver's answer. This concerns the numerical
    budget only. It does not promise residency or identical model outputs. -/
def launchBudget (driver capacity sample stamp age : Nat) : Nat :=
  if driver ≤ capacity ∧ stamp ≠ 0 ∧ age < 5000 ∧ sample ≠ 0 ∧ sample < driver
  then sample else driver

theorem launch_reduction_iff (d c s t a : Nat) :
    launchBudget d c s t a < d ↔
    d ≤ c ∧ t ≠ 0 ∧ a < 5000 ∧ 0 < s ∧ s < d := by
  unfold launchBudget
  split <;> omega

theorem launch_never_inflates (d c s t a : Nat) :
    launchBudget d c s t a ≤ d ∧ (launchBudget d c s t a = 0 ↔ d = 0) := by
  unfold launchBudget
  split <;> omega

/-- Within the observation window the result is the greatest feasible
    number of bytes under both readings. -/
theorem launch_feasible (d c s t a n : Nat)
    (driver : d ≤ c) (valid : s > 0) (published : t > 0) (recent : a < 5000) :
    n ≤ launchBudget d c s t a ↔ n ≤ d ∧ n ≤ s := by
  unfold launchBudget
  split <;> omega

end VRAMShift.Automatic
