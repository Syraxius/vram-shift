import VRAMShift.Unified

namespace VRAMShift.Unified
open Residency

/-- One logical page per (address space, index). Only the current running
    lease holder may issue writes. Migration is independent of that lease. -/
abbrev Store (α : Type) := Job → Nat → Page α

inductive Action (α : Type)
  | relocate (job : Job) (index : Nat) (gpu : Bool)
  | write (job : Job) (epoch index : Nat) (value : α)

def physical (s : Session) (m : Store α) (a : Action α) (j : Job) (k : Nat) : Page α :=
  match a with
  | .relocate who n gpu =>
    if who = j ∧ n = k then move (m j k) gpu else m j k
  | .write who e n value =>
    if s.lease = some ⟨who, .running⟩ ∧ s.epoch = e ∧ who = j ∧ n = k then
      {m j k with gpu := value, onDevice := true}
    else m j k

/-- Reference machine with no physical residency, eviction or transfers. -/
def logical (s : Session) (m : Job → Nat → α) (a : Action α) (j : Job) (k : Nat) : α :=
  match a with
  | .relocate .. => m j k
  | .write who e n value =>
    if who = j ∧ n = k ∧ s.epoch = e ∧ s.lease = some ⟨j, .running⟩ then value else m j k

def view (m : Store α) (j : Job) (k : Nat) := read (m j k)

theorem simulates (s : Session) (m : Store α) (a : Action α) :
    view (physical s m a) = logical s (view m) a := by
  funext j k
  cases a with
  | relocate who n gpu =>
    simp only [view, physical, logical]
    split
    · exact move_read _ _
    · rfl
  | write who e n value =>
    by_cases h : who = j
    · subst who
      by_cases good : s.lease = some ⟨j, .running⟩
      · by_cases epoch : s.epoch = e
        · by_cases same : n = k <;> simp [view, physical, logical, good, epoch, same, read]
        · simp [view, physical, logical, epoch]
      · simp [view, physical, logical, good]
    · simp [view, physical, logical, h]

/-- Arbitrary lease histories, stale writes, and interleavings of migration
    with valid writes refine a flat logical store with the same grants. -/
theorem trace_refinement (history : List (Session × Action α)) (m : Store α) :
    view (history.foldl (fun mem e => physical e.1 mem e.2) m) =
      history.foldl (fun mem e => logical e.1 mem e.2) (view m) := by
  induction history generalizing m with
  | nil => rfl
  | cons h t ih =>
    rw [List.foldl_cons, List.foldl_cons, ih, simulates]

theorem parked_isolation (s : Session) (j : Job) (k : Nat)
    (parked : s.lease ≠ some ⟨j, .running⟩) (ops : List (Action α)) (m : Store α) :
    view (ops.foldl (physical s) m) j k = view m j k := by
  induction ops generalizing m with
  | nil => rfl
  | cons a t ih =>
    rw [List.foldl_cons, ih, simulates]
    cases a <;> simp [logical, parked]

/-- After a successful managed release, the next admitted class has a
    fresh epoch. A delayed lock command for the old one cannot authorize. -/
theorem fresh_after_release {s t u : Session} {j : Job} {e : Nat}
    {i g r l : Bool} {q : List Job}
    (saved : release s j e i g r l = some t) (grant : claim t q = some u) :
    u.epoch = e + 1 ∧ mayLock u j e true true true = false := by
  obtain ⟨_, _, _, _, _, _, rfl⟩ := release_iff.mp saved
  have h : u.epoch = e + 1 := (claim_spec grant).2.1
  exact ⟨h, by simp [mayLock, h]⟩

end VRAMShift.Unified
