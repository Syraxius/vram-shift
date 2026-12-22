import VRAMShift.Desktop

namespace VRAMShift.Groups

/-- One bit per physical GPU. Grant the entire requested set or none of it.
    CUDA ordinal order is an independent, immutable property of the worker. -/
def grantGroup (requested occupied : Nat) : Nat :=
  if requested &&& occupied = 0 then requested else 0

theorem group_atomic (r o : Nat) : grantGroup r o = r ∨ grantGroup r o = 0 := by
  unfold grantGroup
  split <;> simp

theorem group_exclusive (r o : Nat) : grantGroup r o &&& o = 0 := by
  unfold grantGroup
  split <;> simp_all

theorem group_complete (r o : Nat) (nonempty : r ≠ 0) :
    grantGroup r o = r ↔ r &&& o = 0 := by
  unfold grantGroup
  split <;> simp_all [Ne.symm nonempty]

/-- The combined completion marker covers every observed CUDA context. -/
def allComplete (events : List Bool) : Bool := events.all id

theorem completion_each (events : List Bool) (h : allComplete events = true)
    (b : Bool) (hb : b ∈ events) : b = true := by
  exact List.all_eq_true.mp h b hb

/-- The supervisor fixes a UUID-to-bit dictionary while any worker exists.
    A grant covers one entire process. A release follows a successful park
    or confirmed process exit. Rejected commands leave the list unchanged. -/
def occupied : List Nat → Nat
  | [] => 0
  | m :: ms => m ||| occupied ms

theorem occupied_bit {mask i : Nat} {live : List Nat}
    (mem : mask ∈ live) (bit : mask.testBit i = true) :
    (occupied live).testBit i = true := by
  induction live with
  | nil => contradiction
  | cons a tail ih =>
    rcases List.mem_cons.mp mem with eq | rest
    · subst a; simp [occupied, Nat.testBit_or, bit]
    · simp [occupied, Nat.testBit_or, ih rest]

/-- Even a partially overlapping group must wait until the last shared
    card is released, regardless of how many other devices are free. -/
theorem one_busy_card_blocks {live : List Nat} {held requested i : Nat}
    (member : held ∈ live) (busy : held.testBit i = true)
    (needs : requested.testBit i = true) :
    grantGroup requested (occupied live) = 0 := by
  have conflict : requested &&& occupied live ≠ 0 := by
    intro h
    have bit : (requested &&& occupied live).testBit i = true := by
      simp [Nat.testBit_and, needs, occupied_bit member busy]
    simp [h] at bit
  simp [grantGroup, conflict]

/-- For the Windows priority probe a lower-priority contender must wait
    while its conflicting owner is busy, up to the fairness threshold.
    The native drain is a separate requirement at every priority. -/
theorem busy_priority_wait (owner slice idle : Nat) (r : Desktop.Request)
    (higher : owner > r.rank) (busy : idle < 250) (fresh : r.age < 60000) :
    Desktop.select (Desktop.score owner slice idle) [r] = none := by
  have zero : Desktop.score owner slice idle r = 0 := by
    unfold Desktop.score
    split
    · rfl
    · simp [Nat.not_le_of_gt fresh, Nat.not_le_of_gt busy,
        Nat.not_lt_of_ge (Nat.le_of_lt higher), Nat.ne_of_gt higher]
  simp [Desktop.select, zero]

def Separate (a b : Nat) : Prop :=
  ∀ i, a.testBit i = true → b.testBit i = true → False

inductive Reachable : List Nat → Prop where
  | empty : Reachable []
  | grant {live : List Nat} {req : Nat} : Reachable live → req ≠ 0 →
      grantGroup req (occupied live) = req → Reachable (req :: live)
  | release {live : List Nat} (keep : Nat → Bool) : Reachable live →
      Reachable (live.filter keep)

/-- Across arbitrary sequences of whole-process admissions and departures,
    no two active groups contain the same physical GPU. -/
theorem exclusive_history {live : List Nat} (h : Reachable live) :
    live.Pairwise Separate := by
  induction h with
  | empty => exact .nil
  | release keep _ ih => exact ih.filter keep
  | @grant live req _ nonempty accepted ih =>
    refine List.pairwise_cons.mpr ⟨?_, ih⟩
    intro mask mem i requested held
    have zero := (group_complete req _ nonempty).mp accepted
    have present : (req &&& occupied live).testBit i = true := by
      simp [Nat.testBit_and, requested, occupied_bit mem held]
    simp [zero] at present

/-- Logical positions index the original worker's ordered UUID list. Two
    workers may use the same cards in different orders. -/
structure Chunk where
  uuid : Nat
  context : Nat
  address : Nat
  span : Nat
  permissions : List Nat
  bytes : List UInt8
  deriving DecidableEq

/-- A descriptor is checked against its own saved record. Released physical
    handle identities may change. The application's observable data cannot. -/
def matchesChunk (saved restored : Chunk) : Bool :=
  decide (saved.uuid = restored.uuid ∧ saved.context = restored.context ∧
    saved.address = restored.address ∧ saved.span = restored.span ∧
    saved.permissions = restored.permissions ∧ saved.bytes = restored.bytes)

theorem match_iff (a b : Chunk) : matchesChunk a b = true ↔ a = b := by
  cases a; cases b; simp [matchesChunk]

/-- The worker enumerates chunks in snapshot order, comparing every byte.
    A missing suffix or an extra mapping also fails verification. -/
def verified : List Chunk → List Chunk → Bool
  | [], [] => true
  | a :: xs, b :: ys => matchesChunk a b && verified xs ys
  | _, _ => false

theorem verified_iff (saved restored : List Chunk) :
    verified saved restored = true ↔ saved = restored := by
  induction saved generalizing restored with
  | nil => cases restored <;> simp [verified]
  | cons a xs ih => cases restored <;> simp [verified, match_iff, ih]

def ready (mapped expected checked : Nat) (valid : Bool) : Bool :=
  decide (mapped = expected) && decide (checked = expected) && valid

def gateTable : List Nat :=
  (List.range 8).map fun i =>
    ((i.testBit 0) && (i.testBit 1) && (i.testBit 2)).toNat

theorem gate_index (mapped expected checked : Nat) (valid : Bool) :
    gateTable[(decide (mapped = expected)).toNat +
      2 * (decide (checked = expected)).toNat + 4 * valid.toNat]? = some 1 ↔
    ready mapped expected checked valid = true := by
  unfold ready
  cases decide (mapped = expected) <;> cases decide (checked = expected) <;>
    cases valid <;> decide

/-- Neither a partial restore nor returning a chunk to a different UUID,
    address, context or permission set can open the application gate. -/
theorem resume_preserves_placement {saved restored : List Chunk} {mapped checked : Nat}
    (openGate : ready mapped saved.length checked (verified saved restored) = true) :
    mapped = saved.length ∧ checked = saved.length ∧
    ∀ i : Nat, restored[i]? = saved[i]? := by
  simp [ready, verified_iff] at openGate
  obtain ⟨⟨hm, hc⟩, rfl⟩ := openGate
  exact ⟨hm, hc, fun _ => rfl⟩

theorem crossed_restore_denied (a b : Chunk) (different : a.uuid ≠ b.uuid) :
    verified [a,b] [b,a] = false := by
  have ne : a ≠ b := fun h => different (congrArg Chunk.uuid h)
  simp [← Bool.not_eq_true, verified_iff, ne]

/-- Progress on one card alone cannot certify a split worker's completion. -/
theorem all_contexts_drained {events : List Bool} {start now : Nat} {clean : Bool}
    (h : Desktop.canSeal (allComplete events) (decide (now = start)) clean = true) :
    now = start ∧ clean = true ∧ ∀ b ∈ events, b = true := by
  simp [Desktop.canSeal] at h
  exact ⟨h.1.2, h.2, completion_each events h.1.1⟩

end VRAMShift.Groups
