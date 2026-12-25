import VRAMShift.Automatic

/- Model the Windows parked-mapping budget, in whole MiB.
   Lock success is an input. This model does not assert properties of
   Windows lock scheduling, PCIe transfers or CUDA context completion. -/
namespace VRAMShift.ReturnWindow

def maxMiB : Nat := 1048576
def floorMiB : Nat := 1024
def divisor : Nat := 10
def hostDivisor : Nat := 6
def pinBytes : Nat := 15032385536
def startMs : Nat := 280
def ttlMs : Nat := 30000

def ceilMiB (n : Nat) := (n + 1048575) / 1048576

def limit (mib : Nat) : Nat :=
  if mib > maxMiB ∨ mib ≤ floorMiB then 0
  else mib - max floorMiB ((mib + divisor - 1) / divisor)

def large (budget peak : Nat) : Bool :=
  decide (budget ≤ maxMiB ∧ budget / 2 < peak ∧ peak < budget)

def request (b peak : Nat) :=
  if b = 0 ∨ maxMiB < b ∨ peak ≤ b / 3 ∨ b ≤ peak then 0
  else max peak ((5 * b + 7) / 8)

theorem request_bound (b n : Nat) (h : request b n ≠ 0) :
    n ≤ request b n ∧ request b n ≤ b ∧ b / 2 < request b n := by
  unfold request at *
  split
  · simp_all
  · omega

def room (budget mine peer : Nat) :=
  if large budget mine && large budget peer then budget - peer else 0

/-- Reserve one eighth of the spare space for transient allocations outside
    the measured heap. Rounding can only decrease the parked footprint. -/
def keepLimit (spare : Nat) := spare - (spare + 7) / 8

theorem keep_limit (spare : Nat) :
    8 * keepLimit spare ≤ 7 * spare ∧ 7 * spare < 8 * (keepLimit spare + 1) ∧
    keepLimit spare ≤ spare := by
  unfold keepLimit
  omega

def fits (budget used add : Nat) : Bool :=
  decide (0 < add ∧ used ≤ budget ∧ add ≤ budget - used)

def pin (free commit : Nat) :=
  min (min free commit / hostDivisor) pinBytes

theorem rounded (n : Nat) :
    n ≤ ceilMiB n * 1048576 ∧ ceilMiB n * 1048576 < n + 1048576 := by
  unfold ceilMiB
  omega

theorem guard (m : Nat) (h : limit m ≠ 0) :
    limit m + floorMiB ≤ m ∧ 10 * limit m ≤ 9 * m ∧ m ≤ maxMiB := by
  unfold limit at *
  split
  · simp_all
  · simp only [floorMiB, divisor, maxMiB] at *
    omega

theorem bounded_pin (f c : Nat) :
    pin f c ≤ pinBytes ∧ 6 * pin f c ≤ f ∧ 6 * pin f c ≤ c := by
  unfold pin hostDivisor
  omega

/-- A full save uses the same host budget when no part of the process
    stays in VRAM. The first slice has no dependency on a peer's demand. -/
theorem first_save_bound (f c n : Nat) (ok : fits (pin f c) 0 n = true) :
    0 < n ∧ n ≤ pinBytes ∧ 6 * n ≤ f ∧ 6 * n ≤ c := by
  have bound := bounded_pin f c
  simp [fits] at ok
  omega

/-- A borrowed interval in the host buffer is disjoint from all
    previous intervals in the prefix, and stays within its capacity. -/
theorem borrow (cap cursor n oldEnd : Nat) (older : oldEnd ≤ cursor)
    (h : fits cap cursor n = true) :
    oldEnd ≤ cursor ∧ cursor < cursor + n ∧ cursor + n ≤ cap := by
  simp [fits] at h
  omega

theorem large_only (b m p : Nat) (h : room b m p ≠ 0) :
    b / 2 < m ∧ b / 2 < p ∧ room b m p + p = b ∧ room b m p < m := by
  unfold room at *
  split
  · rename_i h'
    simp [large] at h'
    omega
  · simp_all

theorem transient_headroom (b m p kept : Nat)
    (eligible : room b m p ≠ 0) (bound : kept ≤ keepLimit (room b m p)) :
    kept + p + (room b m p + 7) / 8 ≤ b := by
  have full := large_only b m p eligible
  unfold keepLimit at bound
  omega

/-- A pair of parked allocations can both keep a disjoint edge even
    when neither whole workload could fit in half of the budget. -/
theorem disjoint (b m p : Nat) (x y : Nat)
    (left : x ≤ room b m p) (right : y ≤ room b p m) : x + y ≤ b := by
  by_cases h : room b m p = 0
  · have : room b p m ≤ b := by unfold room; split <;> omega
    omega
  have hp := large_only b m p h
  by_cases k : room b p m = 0
  · omega
  have hm := large_only b p m k
  omega

/-- A peer's hint alone is insufficient. The entrant checks its own
    extent against all currently reserved credit. -/
def admit (b peak : Nat) (exclusive announced clear : Bool) : Bool :=
  large b peak && exclusive && announced && clear

theorem cannot_admit_stale (b p : Nat) (x a : Bool) :
    admit b p x a false = false := by simp [admit]

theorem bounded_growth (b used size held peak : Nat)
    (reserved : peak + held ≤ b) (ok : fits peak used size = true) :
    used + size + held ≤ b := by
  simp [fits] at ok
  omega

/-- Model the worker's mark pass in any input order. A block ID can
    stand for the original VA and allocation identity. The second field
    is the rounded device span. No splitting occurs during this pass. -/
abbrev Block := Nat × Nat

def partition : List Block → Nat → List Block × List Block
  | [], _ => ([], [])
  | x :: xs, budget =>
    if x.2 ≤ budget then
      let (keep, save) := partition xs (budget - x.2)
      (x :: keep, save)
    else
      let (keep, save) := partition xs budget
      (keep, x :: save)

/-- Every input allocation appears exactly as many times after the split
    and after a full recall. Marked spans never exceed the locked bytes. -/
theorem partition_sound (xs : List Block) (budget : Nat) :
    let (keep, save) := partition xs budget
    xs.Perm (keep ++ save) ∧ (keep.map Prod.snd).sum ≤ budget := by
  induction xs generalizing budget with
  | nil => simp [partition]
  | cons x xs ih =>
    by_cases h : x.2 ≤ budget
    · have prior := ih (budget - x.2)
      cases eq : partition xs (budget - x.2) with | mk keep save =>
        simp only [partition, ite_eq_left h, eq, List.cons_append, List.map_cons, List.sum_cons] at prior ⊢
        exact ⟨prior.1.cons x, by have := prior.2; omega⟩
    · have prior := ih budget
      cases eq : partition xs budget with | mk keep save =>
        simp only [partition, ite_eq_right h, eq] at prior ⊢
        exact ⟨List.perm_cons_append_cons x prior.1, prior.2⟩

def quiet (fast rested : Bool) (age elapsed : Nat) :=
  (!fast || decide (startMs ≤ age)) &&
  decide (Automatic.idleMs false (!fast && rested) ≤ elapsed)

theorem protected_start (r : Bool) (a q : Nat) (early : a < startMs) :
    quiet true r a q = false := by simp [quiet, Nat.not_le.mpr early]

/-- A busy returning writer can amortize one additional round trip.
    The extension is fixed at admission. It cannot renew mid-turn. -/
def turnMs (fast : Bool) (base restore : Nat) :=
  if fast && base == Automatic.quantum 2 then
    base + min (base / 2) (2 * restore)
  else base

theorem turn_bounded (fast : Bool) (base restore : Nat) :
    base ≤ turnMs fast base restore ∧ turnMs fast base restore ≤ base + base / 2 ∧
    turnMs fast base restore ≤ base + 2 * restore := by
  unfold turnMs
  split <;> omega

theorem ordinary_unchanged (f : Bool) (b t : Nat) (h : b ≠ Automatic.quantum 2) :
    turnMs f b t = b := by simp [turnMs, h]

theorem idle_yields (f : Bool) (b t age : Nat) :
    Automatic.yieldDue true (decide (turnMs f b t ≤ age)) true = true := by
  simp [Automatic.yieldDue]

theorem deadline (f idle : Bool) (b t age : Nat) (h : b + b / 2 ≤ age) :
    Automatic.yieldDue true (decide (turnMs f b t ≤ age)) idle = true := by
  have due := Nat.le_trans (turn_bounded f b t).2.1 h
  simp [Automatic.yieldDue, due]

end VRAMShift.ReturnWindow
