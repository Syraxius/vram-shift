import VRAMShift.Adaptive
import VRAMShift.Transfer

namespace VRAMShift.Concurrent

/-- The two completions are relative to the same origin. -/
def finish (background foreground : Nat) := max background foreground

theorem finished {background foreground deadline : Nat} :
    finish background foreground ≤ deadline ↔
    background ≤ deadline ∧ foreground ≤ deadline := by
  unfold finish
  omega

/-- A measured round must beat sequential dispatch without sacrificing
    time to first useful response or the minimum free device memory. -/
def qualifies (serial together pairs wins changed outliers waited responded free : Nat) : Bool :=
  Transfer.preferProfile serial together pairs wins changed outliers &&
    decide (0 < responded ∧ responded ≤ waited ∧ 512 ≤ free)

theorem qualified {s t n w c o a b f : Nat}
    (h : qualifies s t n w c o a b f = true) :
    t < s ∧ 20 * t ≤ 19 * s ∧ 3 ≤ n ∧ n < 2 * w ∧
    c = 0 ∧ o = 0 ∧ 0 < b ∧ b ≤ a ∧ 512 ≤ f := by
  simp [qualifies, Transfer.preferProfile] at h
  omega

/-- Past performance can veto the existing memory gate, never override it. -/
def admit (first second : Bool) (total initial free live incoming : Nat) : Bool :=
  first && second && Adaptive.join total initial free live incoming

theorem admitted {a b : Bool} {t i f l n : Nat}
    (h : admit a b t i f l n = true) :
    a = true ∧ b = true ∧ l + n + 1024 ≤ t ∧ l + n + 512 ≤ i ∧ n + 512 ≤ f := by
  simp [admit, Adaptive.join] at h
  exact ⟨h.1.1, h.1.2, h.2.2.2.2⟩

end VRAMShift.Concurrent
