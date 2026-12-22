import VRAMShift.Residency

namespace VRAMShift.Unified
open Residency

/-- The server must consume the idle probe. With fewer than 2^32 extra
    reads during that probe, any extra activity disqualifies the sample. -/
def quiet (start observed : Nat) : Bool :=
  decide (start < 4294967296 ∧ observed = (start + 1) % 4294967296)

theorem no_extra_reads (start extra : Nat) (bound : extra < 4294967296)
    (ok : quiet start ((start + 1 + extra) % 4294967296) = true) : extra = 0 := by
  simp only [quiet, decide_eq_true_eq] at ok
  omega

/-- Authorize the lock-only release after the idle check, closing the network
    gate and observing the managed worker's completion signal. A driver lock
    is still required before committing any release. -/
def mayLock (s : Session) (j : Job) (epoch : Nat) (idle closed ready : Bool) : Bool :=
  decide (s.epoch = epoch ∧ s.lease = some ⟨j, .running⟩) && idle && closed && ready

theorem authorized {s : Session} {j : Job} {e : Nat} {i g r : Bool}
    (ok : mayLock s j e i g r = true) :
    s.epoch = e ∧ s.lease = some ⟨j, .running⟩ ∧ i = true ∧ g = true ∧ r = true := by
  simp only [mayLock, Bool.and_eq_true, decide_eq_true_eq] at ok
  exact ⟨ok.1.1.1.1, ok.1.1.1.2, ok.1.1.2, ok.1.2, ok.2⟩

/-- The lock keeps the managed address space alive. CUDA owns the backing.
    The generic lease protocol reaches the same idle state as a checkpoint. -/
def release (s : Session) (j : Job) (e : Nat) (idle closed ready locked : Bool) :
    Option Session := do
  guard (mayLock s j e idle closed ready && locked)
  let s ← accept s j e .pause
  let s ← accept s j e .drained
  let s ← accept s j e .copied
  accept s j e .parked

theorem release_iff {s t : Session} {j : Job} {e : Nat} {i g r l : Bool} :
    release s j e i g r l = some t ↔
    s.epoch = e ∧ s.lease = some ⟨j, .running⟩ ∧
    i = true ∧ g = true ∧ r = true ∧ l = true ∧ t = ⟨none, e⟩ := by
  by_cases h : (mayLock s j e i g r && l) = true
  · obtain ⟨ok, hl⟩ := Bool.and_eq_true_iff.mp h
    obtain ⟨he, hs, hi, hg, hr⟩ := authorized ok
    simp [release, mayLock, accept, he, hs, next, guard, hi, hg, hr, hl]
    exact eq_comm
  · constructor
    · intro hstep; simp [release, h, guard] at hstep; contradiction
    · rintro ⟨he, hs, hi, hg, hr, hl, _⟩
      simp [mayLock, he, hs, hi, hg, hr, hl] at h

/-- The CUDA coherence contract is the premise. Repeated migrations of
    arbitrary subsets between the two memory tiers must preserve contents.
    No assumption about matching page locations or page fault order. -/
structure Page (α : Type) where
  cpu : α
  gpu : α
  onDevice : Bool

def read (p : Page α) : α := if p.onDevice then p.gpu else p.cpu

def move (p : Page α) (gpu : Bool) : Page α :=
  if gpu then {p with gpu := read p, onDevice := true}
  else {p with cpu := read p, onDevice := false}

theorem move_read (p : Page α) (toDevice : Bool) : read (move p toDevice) = read p := by
  cases toDevice <;> rfl

def migrate (pages : Nat → Page α) (request : Nat × Bool) (k : Nat) : Page α :=
  if request.1 = k then move (pages k) request.2 else pages k

theorem migration_trace (ops : List (Nat × Bool)) (pages : Nat → Page α) (k : Nat) :
    read ((ops.foldl migrate pages) k) = read (pages k) := by
  induction ops generalizing pages with
  | nil => rfl
  | cons h t ih =>
    rw [List.foldl_cons, ih]
    unfold migrate
    split
    · apply move_read
    · rfl

/-- A slot belongs to exactly one of four lanes. Only that lane can reuse
    its pending direct/staged flag, and reuse is at least eight issues away. -/
theorem save_slot (i : Nat) :
    i % 8 % 4 = i % 4 ∧ (i + 8) % 8 = i % 8 ∧
    ∀ j, i < j → j < i + 8 → j % 8 ≠ i % 8 := by
  constructor
  · omega
  constructor
  · omega
  · intro j hj hj'
    omega

/-- Vector writes cover exactly the full 128-byte groups. The ordinary
    tail copy covers the rest. No full vector reaches into the tail. -/
theorem staged_partition (n : Nat) :
    n / 128 * 128 + n % 128 = n ∧ n % 128 < 128 ∧
    ∀ i j, i < n / 128 → j < 8 → 128*i + 16*j + 16 ≤ n / 128 * 128 := by
  refine ⟨by omega, by omega, ?_⟩
  intro i j hi hj
  omega

end VRAMShift.Unified
