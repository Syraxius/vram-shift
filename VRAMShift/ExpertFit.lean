import Std

namespace VRAMShift.ExpertFit

/-- Equal expert storage per layer. Keep as many complete layers resident
    as possible while budgeting cache for half of the remaining experts.
    Inputs are the expert MiB and the cache MiB reported by the all-host fit.
    Zero means keep the native placement. -/
def hostLayers (layers experts budget : Nat) : Nat :=
  if experts ≤ budget then 0
  else
    let resident := (2 * budget - experts) * layers / experts
    if resident = 0 then 0 else layers - resident

theorem placement (layers experts budget : Nat)
    (selected : hostLayers layers experts budget ≠ 0) :
    let h := hostLayers layers experts budget
    0 < h ∧ h < layers ∧
    (layers - h) * experts + layers * experts ≤ 2 * budget * layers ∧
    2 * budget * layers < (layers - h + 1) * experts + layers * experts := by
  unfold hostLayers at *
  split at selected
  · contradiction
  next small =>
    rw [ite_eq_right small]
    dsimp only at selected ⊢
    split at selected
    · contradiction
    next positive =>
      rw [ite_eq_right positive]
      let r := (2 * budget - experts) * layers / experts
      have lt : r < layers := by omega
      have sub := Nat.sub_sub_self (Nat.le_of_lt lt)
      have lower := Nat.div_mul_le_self ((2 * budget - experts) * layers) experts
      have upper := Nat.lt_mul_div_succ ((2 * budget - experts) * layers)
        (show 0 < experts by omega)
      change r * experts ≤ _ at lower
      change _ < experts * (r + 1) at upper
      rw [Nat.sub_mul, Nat.mul_comm experts layers] at lower
      rw [Nat.sub_mul, Nat.mul_comm experts layers, Nat.mul_comm experts (r + 1)] at upper
      have pos : 0 < r * experts := Nat.mul_pos (by omega) (by omega)
      change 0 < layers - r ∧ layers - r < layers ∧ _ ∧ _
      rw [sub]
      omega

example : hostLayers 40 25200 19490 = 19 := by decide
example : hostLayers 40 25200 12600 = 0 := by decide
example : hostLayers 40 25200 26000 = 0 := by decide

end VRAMShift.ExpertFit
