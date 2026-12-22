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

namespace VRAMShift.Remote

/-- Two consecutive, completely observed low-use turns. A single opaque
    launch cancels the sample. Refresh in VRAM after three remote turns. -/
def select (eligible observed light previous refresh : Bool) : Bool :=
  eligible && observed && light && previous && !refresh

def eligibleTable := (List.range 32).map fun i =>
  if select (i.testBit 0) (i.testBit 1) (i.testBit 2) (i.testBit 3) (i.testBit 4)
  then 1 else 0

theorem selected_iff (e o l p r : Bool) :
    select e o l p r = true ↔
      e = true ∧ o = true ∧ l = true ∧ p = true ∧ r = false := by
  simp [select, and_assoc]

/-- Saturate the observed byte count at the allocation size. No amount
    of repeated use can turn a hot interval back into a light one. -/
def usage (size : Nat) (requests : List Nat) :=
  requests.foldl (fun n x => n + min x (size - n)) 0

theorem usage_exact (size : Nat) (requests : List Nat) :
    usage size requests = min requests.sum size := by
  suffices ∀ n, n ≤ size → requests.foldl (fun a x => a + min x (size - a)) n =
      min (n + requests.sum) size by simpa [usage] using this 0 (Nat.zero_le _)
  induction requests with
  | nil => intro n h; simp [Nat.min_eq_left h]
  | cons x xs ih =>
    intro n h
    rw [List.foldl_cons, ih _ (by omega), List.sum_cons]
    omega

theorem light_bound (size : Nat) (requests : List Nat) (pos : 0 < size)
    (light : usage size requests ≤ size / 8) : 8 * requests.sum ≤ size := by
  rw [usage_exact] at light
  omega

end VRAMShift.Remote

namespace VRAMShift.Remote

/-- Quantities are in whole mapping granules. Device and locked host
    budgets are independent. A host-only allocation has a zero prefix. -/
def partition (device host requested : Nat) : Option (Nat × Nat) :=
  let prefixSize := min device requested
  let tail := requested - prefixSize
  if 0 < requested ∧ tail ≤ host then some (prefixSize, tail) else none

theorem partition_fits {d h n a b : Nat} (ok : partition d h n = some (a, b)) :
    a ≤ d ∧ b ≤ h ∧ a + b = n ∧ (b > 0 → a = d) ∧
    (d - a) + (h - b) + n = d + h := by
  simp only [partition] at ok
  split at ok
  · simp only [Option.some.injEq, Prod.mk.injEq] at ok
    omega
  contradiction

theorem over_budget {d h n : Nat} (excess : d + h < n) :
    partition d h n = none := by
  simp only [partition]
  split
  · omega
  rfl

/-- The two halves give exactly one location for every valid byte, even
    for an operation spanning their boundary. -/
theorem single_location {prefixSize tail offset : Nat} (inside : offset < prefixSize + tail) :
    (offset < prefixSize ∧ ¬prefixSize ≤ offset) ∨
    (prefixSize ≤ offset ∧ offset - prefixSize < tail ∧ prefixSize + (offset - prefixSize) = offset) := by
  omega

end VRAMShift.Remote

namespace VRAMShift.Remote

/-- Prefer keeping a device-only scratch allowance. Borrow it if the
    preferred split cannot fit. Units are complete allocation granules. -/
def withScratch (device host requested reserve : Nat) : Option (Nat × Nat) :=
  match partition (device - reserve) host requested with
  | some result => some result
  | none => partition device host requested

theorem scratch_fits {d h n r a b : Nat} (ok : withScratch d h n r = some (a,b)) :
    a ≤ d ∧ b ≤ h ∧ a + b = n ∧ (d - a) + (h - b) + n = d + h := by
  unfold withScratch at ok
  split at ok
  next x hp =>
    cases ok
    have f := partition_fits hp
    omega
  next => have f := partition_fits ok; omega

theorem scratch_preserves_capacity (d h n r : Nat) :
    (withScratch d h n r).isSome = true ↔ 0 < n ∧ n ≤ d + h := by
  simp only [withScratch, partition]
  by_cases hp : 0 < n ∧ n - min (d - r) n ≤ h
  · rw [ite_eq_left hp]; simp; omega
  · rw [ite_eq_right hp]
    by_cases hf : 0 < n ∧ n - min d n ≤ h
    · rw [ite_eq_left hf]; simp; omega
    · rw [ite_eq_right hf]; simp; omega

end VRAMShift.Remote
