import VRAMShift.Pool
import VRAMShift.Automatic
import VRAMShift.ReturnWindow

/- VRAMShift, experiment 01. One physical slot, one outstanding request
   per class. A payload represents the entire movable buffer of a client. -/
namespace VRAMShift

inductive Job where
  | llm | image | video
  deriving DecidableEq, Repr

open Job

def priority : Job → Nat
  | llm => 3
  | image => 2
  | video => 1

def choose (pending : List Job) : Option Job :=
  if llm ∈ pending then some llm
  else if image ∈ pending then some image
  else if video ∈ pending then some video
  else none

theorem choice_is_pending {q : List Job} {j : Job}
    (h : choose q = some j) : j ∈ q := by
  unfold choose at h
  split at h
  · cases h; assumption
  split at h
  · cases h; assumption
  split at h
  · cases h; assumption
  contradiction

theorem choice_is_highest {q : List Job} {j k : Job}
    (h : choose q = some j) (hk : k ∈ q) : priority k ≤ priority j := by
  unfold choose at h
  split at h
  · cases h; cases k <;> decide
  split at h
  · cases h; cases k <;> first | decide | contradiction
  split at h
  · cases h; cases k <;> first | decide | contradiction
  contradiction

theorem no_lost_request {q : List Job} (h : choose q = none) : q = [] := by
  cases q with
  | nil => rfl
  | cons j js =>
    unfold choose at h
    split at h
    · contradiction
    split at h
    · contradiction
    split at h
    · contradiction
    cases j <;> simp_all

/-- The host snapshot for the owner may be stale. Only that client's current
    value lives in the slot. Other clients' snapshots are independent. -/
structure State (α : Type) where
  host : Job → α
  slot : Option (Job × α)

namespace State
variable {α : Type}

def owner (s : State α) := s.slot.map Prod.fst

def read (s : State α) (j : Job) : α :=
  match s.slot with
  | none => s.host j
  | some (k, x) => if k = j then x else s.host j

/-- A grant reserves the slot before a worker may restore its buffer. -/
def grant (s : State α) (q : List Job) : Option (State α) :=
  match s.slot, choose q with
  | none, some j => some { s with slot := some (j, s.host j) }
  | _, _ => none

/-- A trusted report that GPU work drained and the snapshot is complete.
    Physical synchronization and transfer are obligations of the native code. -/
def saved (s : State α) (j : Job) : Option (State α) :=
  match s.slot with
  | none => none
  | some (k, x) =>
    if j = k then some ⟨fun i => if k = i then x else s.host i, none⟩
    else none

/-- A successful grant starts in an idle state and selects exactly the
    policy's choice. It preserves every client's logical buffer. -/
theorem grant_spec {s t : State α} {q : List Job} (h : s.grant q = some t) :
    s.owner = none ∧ t.owner = choose q ∧ t.owner ≠ none ∧
    ∀ i, t.read i = s.read i := by
  cases s with
  | mk host slot =>
    cases slot <;> cases hq : choose q <;> simp [grant, hq] at h
    subst t
    simp [owner, read]

theorem saved_spec {s t : State α} {j : Job} (h : s.saved j = some t) :
    s.owner = some j ∧ t.owner = none ∧ ∀ i, t.read i = s.read i := by
  cases s with
  | mk host slot =>
    cases slot with
    | none => simp [saved] at h
    | some pair =>
      obtain ⟨k, x⟩ := pair
      by_cases hj : j = k
      · subst j; simp [saved] at h; subst t; simp [owner, read]
      · simp [saved, hj] at h

theorem no_double_grant {s t : State α} {q : List Job}
    (h : s.grant q = some t) (next : List Job) : t.grant next = none := by
  have hn := (grant_spec h).2.2.1
  cases ht : t.slot with
  | none => simp [owner, ht] at hn
  | some _ => simp [grant, ht]

/-- Saving an arbitrary, possibly modified buffer and restoring it after a
    handoff preserves its contents. This includes an arbitrary host snapshot. -/
theorem round_trip {s t u : State α} {j : Job}
    (hs : s.saved j = some t) (hg : t.grant [j] = some u) :
    u.owner = some j ∧ u.read j = s.read j := by
  rw [(grant_spec hg).2.1, (grant_spec hg).2.2.2, (saved_spec hs).2.2]
  cases j <;> simp [choose]

/-- The original scheduler-only mode keeps just the permission to use the slot. Replacing each
    payload by () commutes with both successful and rejected transitions. -/
def erase (s : State α) : State Unit :=
  ⟨fun _ => (), s.slot.map fun (j, _) => (j, ())⟩

theorem erase_grant (s : State α) (q : List Job) :
    (s.grant q).map erase = s.erase.grant q := by
  cases s with
  | mk host slot =>
    cases slot <;> cases h : choose q <;> simp [erase, grant, h]

theorem erase_saved (s : State α) (j : Job) :
    (s.saved j).map erase = s.erase.saved j := by
  cases s with
  | mk host slot =>
    cases slot with
    | none => rfl
    | some pair =>
      obtain ⟨k, x⟩ := pair
      by_cases hj : j = k <;> simp [erase, saved, hj]

/-- Arbitrarily many handoffs. Any other job may change its entire resident
    payload between grants. No other job may write the protected buffer. -/
inductive Interleave (i : Job) (start : State α) : State α → Prop where
  | beginTrace : Interleave i start start
  | acquire {s t : State α} {q : List Job} :
      Interleave i start s → s.grant q = some t → Interleave i start t
  | release {s t : State α} {j : Job} :
      Interleave i start s → s.saved j = some t → Interleave i start t
  | write {host : Job → α} {j : Job} {x y : α} :
      Interleave i start ⟨host, some (j, x)⟩ → j ≠ i →
      Interleave i start ⟨host, some (j, y)⟩

theorem isolation {i : Job} {s t : State α} (history : Interleave i s t) :
    t.read i = s.read i := by
  induction history with
  | beginTrace => rfl
  | acquire _ h ih => exact ((grant_spec h).2.2.2 i).trans ih
  | release _ h ih => exact ((saved_spec h).2.2 i).trans ih
  | write _ ne ih => simpa [read, ne] using ih

/-- Interpret the payload as a logical byte charge rather than physical
    residency. A client's free budget depends only on its own charge. -/
def available (s : State Nat) (budget : Nat) (j : Job) : Nat :=
  budget - s.read j

theorem private_budget {i : Job} {s t : State Nat} (history : Interleave i s t)
    (budget : Nat) (fits : s.read i ≤ budget) :
    t.available budget i = s.available budget i ∧
    t.available budget i + t.read i = budget := by
  unfold available
  rw [isolation history]
  exact ⟨rfl, Nat.sub_add_cancel fits⟩

end State
end VRAMShift

namespace VRAMShift.Arena

/-- Offset of the next suballocation in the 8 MiB vectorAdd experiment. -/
def aligned (used : Nat) := (used + 255) / 256 * 256

def capacity : Nat := 8 * 1024 * 1024

/-- For every admitted slice, all prior bytes precede the new interval,
    the start is aligned, and the new high-water mark stays within the slot.
    The intermediate sum is safe in the Windows x64 size_t range. -/
theorem slice_bounds {used size : Nat} (bounded : used ≤ capacity)
    (positive : 0 < size) (fits : size ≤ capacity - aligned used) :
    used ≤ aligned used ∧ aligned used % 256 = 0 ∧
    aligned used + size ≤ capacity ∧ used + 255 < 2^64 := by
  unfold capacity aligned at *
  omega

/-- Translate a byte offset to an address after a new physical mapping.
    The reserved virtual base and the slice offset are the only inputs. -/
theorem disjoint {base used size old : Nat} (prior : old < used)
    (bounded : used ≤ capacity) (positive : 0 < size)
    (fits : size ≤ capacity - aligned used) :
    base + old < base + aligned used ∧
    base + aligned used + size ≤ base + capacity := by
  have bounds := slice_bounds bounded positive fits
  omega

end VRAMShift.Arena
