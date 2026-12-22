namespace VRAMShift.Adaptive

/-- Shared admission is conditional on the supplied working set bounds.
    The second test also accounts for unrelated users of the device. -/
def join (total initial free live incoming : Nat) : Bool :=
  decide (live ≥ 256 ∧ incoming ≥ 256 ∧ free ≤ total ∧
    live + incoming + 1024 ≤ total ∧ live + incoming + 512 ≤ initial ∧ incoming + 512 ≤ free)

theorem headroom {total initial free live incoming : Nat} (ok : join total initial free live incoming = true)
    {a b : Nat} (ha : a ≤ live) (hb : b ≤ incoming) :
    a + b + 1024 ≤ total ∧ a + b + 512 ≤ initial ∧ b + 512 ≤ free := by
  simp only [join, decide_eq_true_eq] at ok
  omega

/-- Windows default for two bounded servers reserves workspace separately
    from the observed allocations. This does not bound opaque allocations. -/
theorem boundedWorkspace {total initial free live incoming : Nat}
    (ok : join total initial free (live + 2048) (incoming + 2048) = true) :
    live + incoming + 5120 ≤ total ∧ live + incoming + 4608 ≤ initial ∧ incoming + 2560 ≤ free := by
  simp only [join, decide_eq_true_eq] at ok
  omega

theorem missingBound (total initial free live : Nat) :
    join total initial free live 0 = false := by
  simp [join]

def reserve (peak retainedMiB : Nat) : Nat := max 256 (peak - retainedMiB)

theorem coverage (peak kept : Nat) (h : 256 ≤ peak) :
    reserve peak kept + kept ≥ peak ∧ reserve peak kept ≤ peak := by
  unfold reserve
  omega

/-- A low reading must persist unless the emergency threshold is reached. -/
def pressure (free previous : Nat) : Nat :=
  if free < 96 then 2 else if free < 256 then min 2 (previous + 1) else 0

theorem hysteresis (prev : Nat) {a b : Nat} (ha : a < 256) (hb : b < 256) :
    pressure b (pressure a prev) = 2 := by
  unfold pressure
  repeat' split
  all_goals omega

theorem transient (free : Nat) (h : 96 ≤ free) : pressure free 0 < 2 := by
  unfold pressure
  repeat' split
  all_goals omega

/-- Slow down repeated rapid handoffs only for a fresh non-urgent request. -/
def cool (rapid age owner request waiting : Nat) : Bool :=
  decide (rapid ≥ 3 ∧ age < 650 ∧ 0 < owner ∧ request ≤ owner ∧ waiting < 1500)

theorem bounded {r a o q w : Nat} (h : cool r a o q w = true) :
    r ≥ 3 ∧ a < 650 ∧ o > 0 ∧ q ≤ o ∧ w < 1500 := by
  simpa [cool] using h

/-- The ranking hint has a fixed bound. It never authorizes reuse. -/
def bump (heat : Nat) (dirty : Bool) : Nat :=
  heat / 2 + if dirty then 512 else 0

theorem heat_bound {heat : Nat} (h : heat < 1024) (dirty : Bool) :
    bump heat dirty < 1024 := by
  unfold bump
  split <;> omega

/-- Addresses published as restored remain published if we permute only
    the suffix that has not been exposed to clients. -/
theorem published {ready rest next : List Nat} (same : rest.Perm next) :
    (ready ++ next).take ready.length = ready ∧
    (ready ++ rest).Perm (ready ++ next) := by
  exact ⟨by simp, same.append_left ready⟩

theorem cold_budget (pin host cold add : Nat) (fits : host + cold ≤ pin)
    (request : add ≤ pin - host - cold) (limit : cold + add ≤ 256 * 1048576) :
    host + cold + add ≤ pin ∧ cold + add ≤ 268435456 := by
  omega

end VRAMShift.Adaptive
