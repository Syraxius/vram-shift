import Std

namespace VRAMShift.Compact

/-- Offsets relative to the unmoving mapping. Gaps may contain padding. -/
structure Slice where
  start : Nat
  size : Nat
  deriving DecidableEq, Repr

abbrev ends (a : Slice) := a.start + a.size
abbrev apart (a b : Slice) := ends a ≤ b.start ∨ ends b ≤ a.start
abbrev fits (span : Nat) (a : Slice) :=
  0 < a.size ∧ a.size + 4096 ≤ span ∧ a.start % 4096 = 0 ∧ ends a ≤ span

def Valid (span : Nat) (xs : List Slice) :=
  (∀ a ∈ xs, fits span a) ∧ xs.Pairwise apart

/-- A placement proposal can come from the dense tail or a gap. -/
def place (span : Nat) (xs : List Slice) (a : Slice) : Option (List Slice) :=
  if fits span a ∧ ∀ b ∈ xs, apart a b then some (a :: xs) else none

def release (xs : List Slice) (start : Nat) : Option (List Slice) :=
  if xs.any (·.start == start) then some (xs.filter (·.start != start)) else none

def extent : List Slice → Nat
  | [] => 0
  | a :: xs => max (ends a) (extent xs)

theorem place_safe {span : Nat} {xs ys : List Slice} {a : Slice}
    (old : Valid span xs) (step : place span xs a = some ys) :
    Valid span ys ∧ ys = a :: xs := by
  unfold place at step
  split at step
  next h =>
    obtain rfl := Option.some.inj step
    exact ⟨⟨by simpa using And.intro h.1 old.1, List.pairwise_cons.mpr ⟨h.2, old.2⟩⟩, rfl⟩
  next => contradiction

theorem release_safe {span start : Nat} {xs ys : List Slice}
    (old : Valid span xs) (step : release xs start = some ys) :
    Valid span ys ∧ ∀ b, b ∈ ys ↔ b ∈ xs ∧ b.start ≠ start := by
  unfold release at step
  split at step
  · obtain rfl := Option.some.inj step
    refine ⟨⟨fun a h => old.1 a (List.mem_filter.mp h).1, old.2.filter _⟩, ?_⟩
    simp
  · contradiction

theorem extent_bound {xs : List Slice} {span : Nat} :
    extent xs ≤ span ↔ ∀ a ∈ xs, ends a ≤ span := by
  induction xs with
  | nil => simp [extent]
  | cons a xs ih => simp [extent, Nat.max_le, ih]

theorem live_bytes_covered {span : Nat} {xs : List Slice}
    (h : Valid span xs) (a : Slice) (live : a ∈ xs) :
    ends a ≤ extent xs ∧ extent xs ≤ span := by
  exact ⟨extent_bound.mp (Nat.le_refl _) a live,
    extent_bound.mpr (fun b hb => (h.1 b hb).2.2.2)⟩

/-- Exact restoration of the live prefix suffices for every surviving pointer,
    even after releasing the first or last slice. -/
theorem read_restored {xs : List Slice} {a : Slice} {k : Nat}
    {before after : Nat → UInt8} (live : a ∈ xs) (offset : k < a.size)
    (check : ∀ i < extent xs, after i = before i) :
    after (a.start + k) = before (a.start + k) := by
  apply check
  exact Nat.lt_of_lt_of_le (Nat.add_lt_add_left offset _) (extent_bound.mp (Nat.le_refl _) a live)

/-- Mapping candidates differ first by added snapshot bytes, then by
    the remaining 4 KiB units, which never exceed 512. -/
theorem preferGap {growthA growthB unitsA unitsB : Nat}
    (smaller : growthA < growthB) (bound : unitsA ≤ 512) :
    growthA * 513 + unitsA < growthB * 513 + unitsB := by omega

theorem complements {span a : Nat} (aligned : a % 4096 = 0) (lo : 4096 ≤ a)
    (hi : a + 4096 ≤ span) :
    fits span ⟨0,a⟩ ∧ fits span ⟨a,span-a⟩ ∧ apart ⟨0,a⟩ ⟨a,span-a⟩ := by
  simp [fits, apart, ends]
  omega

/-- Discarding an oversize candidate remains valid at every smaller budget. -/
theorem discard_large {span room later : Nat} (miss : room < span) (budget : later ≤ room) :
    ¬ span ≤ later := by omega

example : place 65536 [⟨4096, 1⟩] ⟨0, 4096⟩ = some [⟨0,4096⟩, ⟨4096,1⟩] := by decide
example : place 65536 [⟨4096, 1⟩] ⟨0, 4097⟩ = none := by decide
example : release [⟨0,8193⟩] 4096 = none := by decide
example : release [⟨0,8193⟩, ⟨12288,1⟩] 0 = some [⟨12288,1⟩] := by decide

end VRAMShift.Compact
