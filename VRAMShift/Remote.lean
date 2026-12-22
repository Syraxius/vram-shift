import VRAMShift.Unified

namespace VRAMShift.Remote
open Unified

/-- A kernel can write a RAM-backed address without migrating it first. -/
def store (p : Page α) (x : α) : Page α :=
  if p.onDevice then {p with gpu := x} else {p with cpu := x}

theorem store_read (p : Page α) (x : α) : read (store p x) = x := by
  cases h : p.onDevice <;> simp [store, Unified.read, h]

theorem remote_promotion (p : Page α) (x : α) (h : p.onDevice = false) :
    (store p x).onDevice = false ∧ (move (store p x) true).gpu = x := by
  simp [store, move, Unified.read, h]

/-- During a remap the address is inaccessible to the client. The new
    backing must be readable, writable and contain the original value.
    A verified rollback also restores a complete mapping. -/
structure Transfer (α : Type) where
  toDevice : Bool
  drained : Bool
  installed : Bool
  observed : α
  rolledBack : Bool

def finish [DecidableEq α] (p : Page α) (t : Transfer α) : Option (Page α) :=
  if !t.drained then none
  else if t.installed ∧ t.observed = read p then
    some (store {p with onDevice := t.toDevice} t.observed)
  else if t.rolledBack then some p else none

theorem safe_finish [DecidableEq α] {p q : Page α} {t : Transfer α}
    (h : finish p t = some q) :
    t.drained ∧ read q = read p ∧
      ((t.installed ∧ t.observed = read p ∧ q.onDevice = t.toDevice) ∨
        (t.rolledBack ∧ q = p)) := by
  unfold finish at h
  split at h
  · contradiction
  next hd =>
    have drained : t.drained = true := by simpa using hd
    split at h
    next ok =>
      cases h
      refine ⟨drained, (store_read ..).trans ok.2, Or.inl ⟨ok.1, ok.2, ?_⟩⟩
      cases t.toDevice <;> simp [store]
    next =>
      split at h
      next rb => cases h; exact ⟨drained, rfl, Or.inr ⟨rb, rfl⟩⟩
      contradiction

/-- Index by client address. A launch can inspect the entire logical
    memory and write any subset, even one the placement policy missed. -/
abbrev Memory (α : Type) := Nat → Page α
def view (m : Memory α) (i : Nat) := read (m i)

inductive Event (α : Type)
  | relocate (i : Nat) (t : Transfer α)
  | launch (effect : (Nat → α) → Nat → Option α)

def step [DecidableEq α] (m : Memory α) : Event α → Option (Memory α)
  | .relocate i t => do
    let p ← finish (m i) t
    return fun j => if j = i then p else m j
  | .launch f => some fun i =>
    match f (view m) i with
    | none => m i
    | some x => store (m i) x

def flat (m : Nat → α) : Event α → Nat → α
  | .relocate .. => m
  | .launch f => fun i => (f m i).getD (m i)

theorem step_refines [DecidableEq α] {m n : Memory α} {e : Event α}
    (h : step m e = some n) : view n = flat (view m) e := by
  cases e with
  | relocate i t =>
    cases ht : finish (m i) t with
    | none => simp [step, ht] at h
    | some p =>
      simp [step, ht] at h
      subst n
      funext j
      by_cases eq : j = i
      · subst j; simpa [view, flat] using (safe_finish ht).2.1
      · simp [view, flat, eq]
  | launch f =>
    cases h
    funext i
    simp only [flat, view]
    cases hi : f (view m) i
    · rfl
    · exact store_read ..

/-- A failed remap without rollback stops the trace. Every completed trace
    has the same logical contents as a flat store with no transfers. -/
theorem trace_refines [DecidableEq α] (es : List (Event α)) {m n : Memory α}
    (h : es.foldlM step m = some n) : view n = es.foldl flat (view m) := by
  induction es generalizing m with
  | nil => cases h; rfl
  | cons e rest ih =>
    cases hs : step m e with
    | none => simp [List.foldlM, hs] at h
    | some m' =>
      have hr : rest.foldlM step m' = some n := by simpa [List.foldlM, hs] using h
      rw [List.foldl_cons, ih hr, step_refines hs]

end VRAMShift.Remote
