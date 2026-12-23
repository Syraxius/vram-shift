import Std

namespace VRAMShift.Balance

structure Budget where
  gpu : Nat
  ram : Nat
  cpus : Nat
  deriving Repr

structure Plan where
  id : Nat
  resources : Budget
  serial : Nat
  hiddenTime : Nat
  changed : Nat
  deriving Repr

/-- The input is an estimate. The maximum possible overlap for a case
    is the shorter of its two solo timings. Never subtract more. -/
def cost (p : Plan) := p.serial - p.hiddenTime

def fits (b : Budget) (p : Plan) : Prop :=
  p.resources.gpu ≤ b.gpu ∧ p.resources.ram ≤ b.ram ∧
  p.resources.cpus ≤ b.cpus ∧ p.changed = 0 ∧ 2 * p.hiddenTime ≤ p.serial

instance (b p) : Decidable (fits b p) := by unfold fits; infer_instance

def choose (b : Budget) : List Plan → Option Plan
  | [] => none
  | p :: ps =>
    let other := choose b ps
    if fits b p then
      match other with
      | none => some p
      | some q => if cost p ≤ cost q then some p else some q
    else other

theorem noneFit {b : Budget} {ps : List Plan} (h : choose b ps = none) :
    ∀ p ∈ ps, ¬ fits b p := by
  induction ps with
  | nil => simp
  | cons p ps ih =>
    simp only [choose] at h
    by_cases hp : fits b p
    · simp only [ite_eq_left hp] at h
      split at h <;> simp_all
      split at h <;> contradiction
    · simp only [ite_eq_right hp] at h
      exact List.forall_mem_cons.mpr ⟨hp, ih h⟩

theorem optimal {b : Budget} {ps : List Plan} {best : Plan}
    (h : choose b ps = some best) :
    best ∈ ps ∧ fits b best ∧ ∀ p ∈ ps, fits b p → cost best ≤ cost p := by
  induction ps generalizing best with
  | nil => contradiction
  | cons p ps ih =>
    simp only [choose] at h
    by_cases hp : fits b p
    · rw [ite_eq_left hp] at h
      cases hx : choose b ps with
      | none =>
        simp [hx] at h
        subst best
        exact ⟨.head _, hp, List.forall_mem_cons.mpr
          ⟨fun _ => Nat.le_refl _, fun q hq fit => (noneFit hx q hq fit).elim⟩⟩
      | some q =>
        obtain ⟨mem, good, least⟩ := ih hx
        simp only [hx] at h
        by_cases le : cost p ≤ cost q
        · simp [le] at h
          subst best
          exact ⟨.head _, hp, List.forall_mem_cons.mpr
            ⟨fun _ => Nat.le_refl _, fun r hr fit => Nat.le_trans le (least r hr fit)⟩⟩
        · simp [le] at h
          subst best
          exact ⟨.tail _ mem, good, List.forall_mem_cons.mpr ⟨by omega, least⟩⟩
    · rw [ite_eq_right hp] at h
      obtain ⟨mem, good, least⟩ := ih h
      exact ⟨.tail _ mem, good, List.forall_mem_cons.mpr ⟨fun fit => (hp fit).elim, least⟩⟩

theorem criticalPath (a b : Nat) :
    a + b - min a b = max a b ∧ 2 * min a b ≤ a + b := by omega

def parse (row : String) : Option Plan := do
  let [i,g,r,c,s,h,d] ← (row.splitOn ",").mapM String.toNat? | none
  return ⟨i,⟨g,r,c⟩,s,h,d⟩

end VRAMShift.Balance
