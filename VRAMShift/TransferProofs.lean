import VRAMShift.Transfer
import VRAMShift.Residency

namespace VRAMShift.Transfer

/-- One logical chunk. The implementation binds a prior host copy to the
same allocation. Actual bytes are the result of the device upload or fill.
The tag is deliberately arbitrary. We assume no injectivity. -/
structure Piece where
  live : List UInt8
  prior : List UInt8
  actual : List UInt8
  valid : Bool

variable {α : Type} [DecidableEq α] (tag : List UInt8 → α)

def action (p : Piece) (fill delta : Bool) : Nat :=
  tileAction (fill && !nonzero p.live) p.valid delta (decide (tag p.live = tag p.prior))

def saved (p : Piece) (fill delta : Bool) : List UInt8 :=
  match action tag p fill delta with
  | 1 => List.replicate p.live.length 0
  | 2 => p.prior
  | _ => p.live

/-- The device comparison uses the tag taken at the safe point. The exact
path reads the restored bytes back and compares against the saved image. -/
def checked (p : Piece) (fill delta gpu : Bool) : Bool :=
  if gpu then decide (tag p.actual = tag p.live)
  else decide (p.actual = saved tag p fill delta)

def collision (xs ys : List UInt8) : Prop := xs ≠ ys ∧ tag xs = tag ys

/-- The only way the save policy can select incorrect bytes is a collision
on a reusable, opt-in tile. This theorem includes zero fills and cold saves. -/
theorem saved_or_collision (p : Piece) (f d : Bool) :
    saved tag p f d = p.live ∨
      (d = true ∧ p.valid = true ∧ collision tag p.live p.prior) := by
  by_cases zero : f && !nonzero p.live
  · have hz : nonzero p.live = false := by simp at zero; exact zero.2
    left
    simpa [saved, action, tileAction, zero] using (zero_fill_exact p.live).mp hz
  · by_cases same : p.valid && d && decide (tag p.live = tag p.prior)
    · simp only [Bool.and_eq_true, decide_eq_true_eq] at same
      obtain ⟨⟨hv, hd⟩, ht⟩ := same
      by_cases eq : p.live = p.prior
      · left; simp only [saved, action, tileAction, ite_eq_right zero, hv, hd, ht]; simp [eq]
      · exact Or.inr ⟨hd, hv, eq, ht⟩
    · left; simp [saved, action, tileAction, zero, same]

def risk (p : Piece) (d g : Bool) : Prop :=
  (d = true ∧ p.valid = true ∧ collision tag p.live p.prior) ∨
  (g = true ∧ collision tag p.actual p.live)

theorem checked_piece (p : Piece) (f d g : Bool)
    (ok : checked tag p f d g = true) :
    p.actual = p.live ∨ risk tag p d g := by
  cases g with
  | false =>
    simp [checked] at ok
    rcases saved_or_collision tag p f d with good | bad
    · exact .inl (ok.trans good)
    · exact .inr (.inl bad)
  | true =>
    simp [checked] at ok
    by_cases eq : p.actual = p.live
    · exact .inl eq
    · exact .inr (.inr ⟨rfl, eq, ok⟩)

/-- A mismatch anywhere in a successfully checked allocation yields an
actual collision witness on one of its chunks, including a partial tail. -/
theorem allocation_or_collision (xs : List Piece) (f d g : Bool)
    (ok : ∀ p ∈ xs, checked tag p f d g = true) :
    xs.flatMap Piece.actual = xs.flatMap Piece.live ∨ ∃ p ∈ xs, risk tag p d g := by
  induction xs with
  | nil => exact .inl rfl
  | cons p ps ih =>
    rcases checked_piece tag p f d g (ok p (by simp)) with head | bad
    · rcases ih (fun q h => ok q (by simp [h])) with tail | ⟨q, hq, bad⟩
      · left; simp [head, tail]
      · right; exact ⟨q, by simp [hq], bad⟩
    · right; exact ⟨p, by simp, bad⟩

theorem strict_allocation (xs : List Piece) (fill : Bool)
    (ok : ∀ p ∈ xs, checked tag p fill false false = true) :
    xs.flatMap Piece.actual = xs.flatMap Piece.live := by
  simpa [risk] using allocation_or_collision tag xs fill false false ok

/-- A readback cannot repair a wrong save. This example uses an intentionally
constant test tag to exhibit the missing premise in an unconditional proof. -/
example : ∃ p : Piece, checked (fun _ => 0) p false true false = true ∧ p.actual ≠ p.live :=
  ⟨⟨[1], [2], [2], true⟩, by decide⟩

/-- Each successful mapping goes on the private stack. Release in reverse
order on pressure, including any mappings made before the claim. -/
def unwind {β : Type} [DecidableEq β] : List β → List β → Option (List β)
  | [], stack => some stack
  | _ :: _, [] => none
  | x :: xs, y :: ys => if x = y then unwind xs ys else none

theorem unwind_exact {β : Type} [DecidableEq β] (mapped kept : List β) :
    unwind mapped (mapped ++ kept) = some kept := by
  induction mapped with
  | nil => rfl
  | cons x xs ih => simp [unwind, ih]

open Residency in
theorem rollback_after_preload {β : Type} [DecidableEq β]
    (early later retained : List β) (j : Job) (id : Nat) :
    let stack := later.reverse ++ early.reverse ++ retained
    unwind (early ++ later).reverse stack = some retained ∧
    accept ⟨some ⟨j, .restoring⟩, id⟩ j id .rollback = some ⟨none, id⟩ := by
  constructor
  · rw [List.reverse_append]
    exact unwind_exact _ _
  · simp [accept, next, guard]

/-- Window messages are cumulative. Each worker has its own FIFO of
expected (epoch, limit) pairs. Stale or oversized replies have no effect. -/
def windowAck (epoch limit replyEpoch replyLimit used : Nat) : Option Nat :=
  if epoch = replyEpoch ∧ limit = replyLimit ∧ used ≤ limit then some used else none

theorem ack_bound {e l e' l' n k : Nat} (ok : windowAck e l e' l' n = some k) :
    e = e' ∧ l = l' ∧ k = n ∧ k ≤ l := by
  unfold windowAck at ok
  split at ok <;> simp_all <;> omega

theorem duplicate_rejected (e old next n : Nat) (advance : old < next) :
    windowAck e next e old n = none := by
  simp [windowAck, Nat.ne_of_gt advance]

theorem rolling_capacity (capacity released target used : Nat)
    (released_ok : released ≤ capacity) (claim : used ≤ preload released target) :
    capacity - released + used ≤ capacity ∧ used ≤ target := by
  unfold preload at claim
  omega

/-- Distinct in-flight ordinals less than one ring apart cannot
share storage. Both banks assigned to one lane have the same owner. -/
theorem slot_lifetime (i j : Nat) (lt : i < j) (live : j < i + 8) :
    i % 8 ≠ j % 8 ∧ (i % 8) % 4 = i % 4 := by omega

theorem batch_disjoint (base len next offset : Nat) (later : base + len ≤ next)
    (inside : offset < len) : base + offset < next := by omega

/-- A candidate file offset has no authority. Until a successful exact
comparison commits, cancellation leaves the original snapshot in RAM. -/
def matchSource (host candidate : List UInt8) (cancelled : Bool) :=
  if !cancelled && decide (host = candidate) then candidate else host

theorem match_cancel_safe (host candidate : List UInt8) (cancelled : Bool) :
    matchSource host candidate cancelled = host := by
  by_cases h : host = candidate <;> simp [matchSource, h]

/-- The Linux controller may complete a custom operation only after
the last checked prefix covers the entire driver mapping. -/
def mayComplete (expected observed verified : Nat) (ok : Bool) :=
  ok && decide (expected = observed) && decide (observed = verified)

theorem complete_coverage (expected observed verified : Nat) (ok : Bool)
    (done : mayComplete expected observed verified ok = true) :
    ok = true ∧ expected = verified := by
  simp [mayComplete] at done
  exact ⟨done.1.1, done.1.2.trans done.2⟩

end VRAMShift.Transfer
