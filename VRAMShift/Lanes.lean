import Std

namespace VRAMShift.Lanes

/-- Each app holds a residual allocation when parked. Only one app per lane
    can use the rest of its peak. All quantities are in MiB. -/
structure App where
  peak : Nat
  idle : Nat
  deriving Repr, DecidableEq

def extra (a : App) := a.peak - a.idle

def largest : List App → Nat
  | [] => 0
  | a :: xs => max (extra a) (largest xs)

def charge (xs : List App) := (xs.map App.idle).sum + largest xs

/-- The index is allowed to be past the end (all apps parked). -/
def usage : List App → Nat → Nat
  | [], _ => 0
  | a :: xs, 0 => a.peak + (xs.map App.idle).sum
  | a :: xs, i+1 => a.idle + usage xs i

theorem bounded (xs : List App) (i : Nat) : usage xs i ≤ charge xs := by
  induction xs generalizing i with
  | nil => simp [usage]
  | cons a xs ih =>
    cases i with
    | zero => simp [usage, charge, largest, extra]; omega
    | succ i =>
      have h := ih i
      simp [usage, charge, largest] at h ⊢
      omega

/-- The bound is tight. Some choice of owner attains it without two
    simultaneous grants, even with heterogeneous parked costs. -/
theorem tight (xs : List App) : ∃ i, usage xs i = charge xs := by
  induction xs with
  | nil => exact ⟨0, rfl⟩
  | cons a xs ih =>
    obtain ⟨i, h⟩ := ih
    by_cases e : largest xs < extra a
    · refine ⟨0, ?_⟩
      simp [usage, charge, largest, extra] at *
      omega
    · refine ⟨i+1, ?_⟩
      simp [usage, charge, largest] at *
      omega

def footprint (ls : List (List App)) := (ls.map charge).sum
def draw : List (List App) → List Nat → Nat
  | [], _ => 0
  | lane :: rest, indices =>
    usage lane (indices.headD lane.length) + draw rest indices.tail

theorem allSwitches (ls : List (List App)) (indices : List Nat) :
    draw ls indices ≤ footprint ls := by
  induction ls generalizing indices with
  | nil => simp [draw]
  | cons lane rest ih =>
    simp only [draw, footprint, List.map_cons, List.sum_cons]
    exact Nat.add_le_add (bounded _ _) (ih _)

def admit (total initial free incoming : Nat) (ls : List (List App)) : Bool :=
  decide (initial ≤ total ∧ free ≤ total ∧ 256 ≤ incoming ∧ incoming + 512 ≤ free ∧
    footprint ls + 512 ≤ initial ∧ footprint ls + 1024 ≤ total)

theorem headroom {total initial free incoming : Nat} {ls : List (List App)}
    (h : admit total initial free incoming ls = true) (owners : List Nat) :
    draw ls owners + 1024 ≤ total ∧ draw ls owners + 512 ≤ initial ∧
    incoming + 512 ≤ free := by
  simp [admit] at h
  have := allSwitches ls owners
  omega

/-- An existing lane needs only the parked bytes and the positive
    difference between the new swing and the previous largest swing. -/
theorem insertion (a : App) (xs : List App) :
    charge (a :: xs) = charge xs + a.idle + (extra a - largest xs) := by
  simp [charge, largest]
  omega

/-- A locked native single-device checkpoint can use the smaller of a
    board-sized buffer and the greater of the supplied peak or padded
    whole-device usage. Other allocations on the board count against us. -/
def checkpoint (total free peak : Nat) :=
  min total (max peak (total - free + 512))

def canSave (total free peak ram : Nat) := decide
  (free ≤ total ∧ 256 ≤ peak ∧ peak ≤ total ∧ checkpoint total free peak + 2048 < ram)

theorem checkpointHeadroom {total free peak ram payload : Nat}
    (h : canSave total free peak ram = true)
    (physical : payload ≤ total)
    (observed : payload ≤ total - free + 512 ∨ payload ≤ peak) :
    payload + 2048 < ram ∧ peak + 2048 < ram := by
  unfold canSave at h
  rw [decide_eq_true_eq] at h
  unfold checkpoint at h
  omega

def parseApp (raw : String) : Option App := do
  let [peak, idle] := raw.splitOn ":" | none
  let p ← peak.toNat?
  let i ← idle.toNat?
  guard (256 ≤ p && p ≤ 20480 && 1 ≤ i && i ≤ p)
  return ⟨p,i⟩

def parse (raw : String) : Option (List App) :=
  (raw.splitOn ",").mapM parseApp

end VRAMShift.Lanes
