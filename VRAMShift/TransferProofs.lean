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

omit [DecidableEq α] in
/-- Appending fields to the existing tag only removes possible misses,
for either saved-data reuse or verification of the uploaded bytes. -/
theorem risk_refines {β : Type} (extra : List UInt8 → β) (p : Piece) (d g : Bool)
    (h : risk (fun xs => (tag xs, extra xs)) p d g) : risk tag p d g := by
  rcases h with ⟨hd, hv, ne, eq⟩ | ⟨hg, ne, eq⟩
  · exact .inl ⟨hd, hv, ne, congrArg Prod.fst eq⟩
  · exact .inr ⟨hg, ne, congrArg Prod.fst eq⟩

/-- A stripe is a collection of little-endian words with their byte offsets.
The final partial word is zero-padded. Offsets are fixed across a comparison.
Representing each input with its offset allows any order of lane reduction. -/
abbrev LocatedWord := Fin 65536 × Fin 4294967296

def moments : List LocatedWord → Nat × Nat
  | [] => (0, 0)
  | (i, x) :: rest =>
    let tail := moments rest
    (x.val + tail.1, i.val * x.val + tail.2)

theorem moments_perm {a b : List LocatedWord} (p : a.Perm b) :
    moments a = moments b := by
  induction p with
  | nil => rfl
  | cons w _ ih => cases w; simp only [moments, ih]
  | swap w v _ => cases w; cases v; simp only [moments]; apply Prod.ext <;> simp <;> omega
  | trans _ _ x y => exact x.trans y

private theorem moments_limit (l : List LocatedWord) :
    (moments l).1 ≤ l.length * 4294967295 ∧
    (moments l).2 ≤ l.length * (65535 * 4294967295) := by
  induction l with
  | nil => simp [moments]
  | cons w rest ih =>
    obtain ⟨i, x⟩ := w
    have bound : i.val * x.val ≤ 65535 * 4294967295 :=
      Nat.mul_le_mul (Nat.le_of_lt_succ i.isLt) (Nat.le_of_lt_succ x.isLt)
    simp only [moments, List.length_cons, Nat.add_mul, Nat.one_mul]
    omega

/-- Even the worst complete stripe fits in the PTX unsigned accumulators.
The same bound applies to each partial sum. -/
theorem moments_fit (l : List LocatedWord) (size : l.length ≤ 16384) :
    (moments l).1 < 2^64 ∧ (moments l).2 < 2^64 := by
  have h := moments_limit l
  omega

theorem one_word_exact (i : Fin 65536) (x y : Fin 4294967296)
    (rest : List LocatedWord)
    (eq : moments ((i, x) :: rest) = moments ((i, y) :: rest)) : x = y := by
  have h := congrArg Prod.fst eq
  simp only [moments] at h
  exact Fin.ext (Nat.add_right_cancel h)

/-- Matching moments force both words to agree, even for opposite changes
that leave the plain sum unchanged. The unchanged words may appear in any
order. The two offsets can be anywhere in the stripe, including its tail. -/
theorem two_words_exact {a b rest : List LocatedWord} {i j : Fin 65536}
    {x y u v : Fin 4294967296} (order : i.val < j.val)
    (before : a.Perm ((i, x) :: (j, y) :: rest))
    (after : b.Perm ((i, u) :: (j, v) :: rest))
    (eq : moments a = moments b) : x = u ∧ y = v := by
  rw [moments_perm before, moments_perm after] at eq
  have total := congrArg Prod.fst eq
  have weighted := congrArg Prod.snd eq
  simp only [moments] at total weighted
  have plain : x.val + y.val = u.val + v.val := by omega
  have scaled := congrArg (fun n => i.val * n) plain
  simp only [Nat.mul_add] at scaled
  have separated : (j.val - i.val) * y.val = (j.val - i.val) * v.val := by
    rw [Nat.sub_mul, Nat.sub_mul]
    omega
  have second := Nat.mul_left_cancel (Nat.sub_pos_of_lt order) separated
  exact ⟨Fin.ext (by omega), Fin.ext second⟩

namespace Prefetch

/-- One edge per observed predecessor. Two consecutive observations of the
    same successor enable a prediction. An alternative restarts the count. -/
def observe (prior : Option (Nat × Nat)) (target : Nat) : Option (Nat × Nat) :=
  match prior with
  | some (candidate, count) =>
    some (target, if candidate = target then min 2 (count + 1) else 1)
  | none => some (target, 1)

def predict : Option (Nat × Nat) → Option Nat
  | some (candidate, 2) => some candidate
  | _ => none

theorem two_observations (prior : Option (Nat × Nat)) (i : Nat) :
    predict (observe (observe prior i) i) = some i := by
  match prior with
  | none => simp [observe, predict]
  | some (k, n) =>
    have h : min 2 ((if k = i then min 2 (n + 1) else 1) + 1) = 2 := by
      split <;> omega
    simp [observe, h, predict]

theorem contradiction_resets (i j n : Nat) (different : i ≠ j) :
    predict (observe (some (i, n)) j) = none := by
  simp [predict, observe, different]

/-- An accelerator slot is identified within one forward on an immutable
    stack. A mismatch is discarded before issuing the requested load. The
    wait predicate models the stream dependency on the selected slot. -/
def selectSlot (pending : Option Nat) (requested : Nat) : Nat :=
  match pending with
  | some slot => if slot = requested then slot else requested
  | none => requested

theorem actual_dependency (pending : Option Nat) (i : Nat) :
    selectSlot pending i = i := by
  cases pending <;> simp [selectSlot]

def execute (guess : Nat → Option Nat) (wait : Nat → Bool) :
    Option Nat → List Nat → Option (List Nat)
  | _, [] => some []
  | pending, requested :: rest => do
      let slot := selectSlot pending requested
      guard (wait slot)
      let done ← execute guess wait (guess requested) rest
      return slot :: done

/-- Even an adversarial prediction cannot change which sequence completes.
    Failed waits have no successful execution in this model. -/
theorem completed_order (guess : Nat → Option Nat) (wait : Nat → Bool)
    (pending : Option Nat) (actual done : List Nat)
    (ok : execute guess wait pending actual = some done) :
    done = actual ∧ ∀ i ∈ done, wait i = true := by
  induction actual generalizing pending done with
  | nil => simp [execute] at ok; simp [ok]
  | cons head tail ih =>
    cases hw : wait head with
    | false =>
      simp [execute, actual_dependency, guard, hw] at ok
      contradiction
    | true =>
      cases hr : execute guess wait (guess head) tail with
      | none => simp [execute, actual_dependency, guard, hw, hr] at ok
      | some rest =>
        obtain ⟨eq, h⟩ := ih _ _ hr
        simp [execute, actual_dependency, guard, hw, hr] at ok
        subst done
        subst rest
        simpa [hw] using h

end Prefetch

namespace Projection

/- A key includes the input bytes and layout, immutable parameters and
   computation mode. A successful validation must identify this entire key.
   Discovery, admission and eviction are arbitrary. -/
variable {Key Value : Type} (compute : Key → Value) (matchesKey : Key → Key → Bool)

def lookup (key : Key) : List (Key × Value) → Value
  | [] => compute key
  | (saved, output) :: rest =>
      if matchesKey saved key then output else lookup key rest

def valid (cache : List (Key × Value)) : Prop :=
  ∀ entry ∈ cache, entry.2 = compute entry.1

theorem lookup_exact (sound : ∀ a b, matchesKey a b = true → a = b)
    (key : Key) (cache : List (Key × Value)) (ok : valid compute cache) :
    lookup compute matchesKey key cache = compute key := by
  induction cache with
  | nil => rfl
  | cons entry rest ih =>
    obtain ⟨saved, output⟩ := entry
    simp only [lookup]
    split
    next h =>
      rw [← sound saved key h]
      exact ok (saved, output) (by simp)
    next => exact ih (fun e he => ok e (List.mem_cons_of_mem _ he))

/-- Arbitrary subsets may be kept after a hit or miss. This permits
    a byte cap or a replacement rule driven by transfer cost. -/
theorem retain_valid (sound : ∀ a b, matchesKey a b = true → a = b)
    (key : Key) (cache retained : List (Key × Value)) (ok : valid compute cache)
    (subset : ∀ e ∈ retained, e ∈ (key, lookup compute matchesKey key cache) :: cache) :
    valid compute retained := by
  intro e he
  rcases List.mem_cons.mp (subset e he) with eq | old
  · subst e
    exact lookup_exact compute matchesKey sound key cache ok
  · exact ok e old

end Projection

namespace Lookahead

/-- Accounting for selected transfers on a single lookahead stream. A row
    contains the bytes charged for its prefetch, or zero on demand.
    The current transfer can coexist with its successor only. -/
def admissible (budget current : Nat) : List Nat → Bool
  | [] => true
  | next :: rest => decide (current + next ≤ budget) && admissible budget next rest

theorem live_pair_bound (budget current : Nat) (earlier tail : List Nat) (a b : Nat)
    (ok : admissible budget current (earlier ++ a :: b :: tail)) :
    a + b ≤ budget := by
  induction earlier generalizing current with
  | nil =>
    simp [admissible] at ok
    exact ok.2.1
  | cons h t ih =>
    simp only [List.cons_append, admissible, Bool.and_eq_true] at ok
    exact ih h ok.2

end Lookahead

/-- If the same option passes on two separate prompt suites, aggregating
    their elapsed times and counts preserves the screening guarantees.
    The converse need not hold, so screen each suite before combining. -/
theorem combine_profile_results
    {b₁ b₂ t₁ t₂ n₁ n₂ w₁ w₂ m₁ m₂ s₁ s₂ : Nat}
    (a : preferProfile b₁ t₁ n₁ w₁ m₁ s₁)
    (b : preferProfile b₂ t₂ n₂ w₂ m₂ s₂) :
    preferProfile (b₁ + b₂) (t₁ + t₂) (n₁ + n₂) (w₁ + w₂) (m₁ + m₂) (s₁ + s₂) := by
  simp only [preferProfile, decide_eq_true_eq] at *
  omega

theorem combine_phase_results {b₁ b₂ f₁ f₂ t₁ t₂ r₁ r₂ : Nat}
    (a : phaseGuard b₁ f₁ t₁ r₁) (b : phaseGuard b₂ f₂ t₂ r₂) :
    phaseGuard (b₁ + b₂) (f₁ + f₂) (t₁ + t₂) (r₁ + r₂) := by
  simp only [phaseGuard, decide_eq_true_eq] at *
  omega

-- A large improvement can hide a second round that got slower.
example : preferProfile (100 + 100) (60 + 110) (4 + 4) (4 + 2) 0 0 = true ∧
    preferProfile 100 110 4 2 0 0 = false := by decide

namespace CachePlacement

/-- The launcher's rank-zero CPUs (one per L2 group) precede every later
    rank. The topology reader and the resulting permutation are checked
    separately. Sorting the selected IDs for the OS preserves membership. -/
theorem budget {eligible leaders rest : List Nat} {n : Nat}
    (perm : eligible.Perm (leaders ++ rest)) (unique : eligible.Nodup)
    (fits : n ≤ eligible.length) :
    let picked := (leaders ++ rest).take n
    picked.length = n ∧ picked.Nodup ∧ ∀ cpu ∈ picked, cpu ∈ eligible := by
  dsimp only
  refine ⟨?_, (perm.nodup unique).sublist (List.take_sublist ..), ?_⟩
  · rw [List.length_take, ← perm.length_eq, Nat.min_eq_left fits]
  · exact fun _ h => perm.mem_iff.mpr (List.mem_of_mem_take h)

/-- With one representative of each distinct cache first, the first
    min(budget, cache count) choices touch distinct caches. -/
theorem first_round (cache : Nat → Nat) (leaders rest : List Nat) (n : Nat)
    (distinct : (leaders.map cache).Nodup) :
    let groups := ((leaders ++ rest).take (min n leaders.length)).map cache
    groups.Nodup ∧ groups.length = min n leaders.length := by
  dsimp only
  have le := Nat.min_le_right n leaders.length
  rw [List.take_append_of_le_length le, List.map_take]
  exact ⟨distinct.sublist (List.take_sublist ..), by
    rw [List.length_take, List.length_map, Nat.min_eq_left le]⟩

theorem covered (cache : Nat → Nat) (leaders rest : List Nat) (n : Nat)
    (fits : leaders.length ≤ n) :
    ∀ group ∈ leaders.map cache, group ∈ ((leaders ++ rest).take n).map cache := by
  rw [List.take_append, List.take_of_length_le fits, List.map_append]
  exact fun _ h => List.mem_append_left _ h

end CachePlacement

namespace Sparse

/-- Address calculation of the Windows zero scan. Each of the 256 lanes
    reads a vector of 16 bytes per round. A full tile has 512 rounds. -/
theorem coverage (i : Nat) (h : i < 2097152) :
    i / 4096 < 512 ∧ i % 4096 / 16 < 256 ∧ i % 16 < 16 ∧
    4096 * (i / 4096) + 16 * (i % 4096 / 16) + i % 16 = i := by
  omega

theorem vector_in_bounds (r lane : Nat) (hr : r < 512) (hl : lane < 256) :
    4096 * r + 16 * lane + 16 ≤ 2097152 := by omega

/-- Grid y splits a tile only for small scans. The vote buffer holds
    524288 words. The largest split scan needs only 256 of them. -/
def slices (tiles : Nat) : Nat :=
  if 8 ≤ tiles ∧ tiles < 128 then 256 / tiles else 1

theorem slice_budget (tiles : Nat) (cap : tiles ≤ 524288) :
    0 < slices tiles ∧ slices tiles ≤ 32 ∧ tiles * slices tiles ≤ 524288 ∧
    (slices tiles ≠ 1 → tiles * slices tiles ≤ 256) := by
  unfold slices
  split
  · rename_i h
    have := Nat.div_le_div_left (a := 256) h.1 (by decide)
    have := Nat.mul_div_le 256 tiles
    have := Nat.div_pos (a := 256) (b := tiles) (by omega) (by omega)
    omega
  · simp [cap]

/-- The GPU visits row part + k * width. Each row belongs to exactly
    the slice selected by its remainder, even if width does not divide 512. -/
theorem slice_coverage (row width : Nat) (hw : width > 0) :
    row % width < width ∧ row % width + width * (row / width) = row ∧
    ∀ part k, part < width → part + width * k = row → part = row % width := by
  refine ⟨Nat.mod_lt _ hw, Nat.mod_add_div _ _, ?_⟩
  intro part k bound eq
  rw [← eq, Nat.add_mul_mod_self_left, Nat.mod_eq_of_lt bound]

theorem slice_index (tiles tile part : Nat) (cap : tiles ≤ 524288)
    (ht : tile < tiles) (hp : part < slices tiles) :
    tile * slices tiles + part + 1 ≤ 524288 ∧
    tile * slices tiles + part + 1 ≠ 0 := by
  have n := (slice_budget tiles cap).2.2.1
  have h := Nat.mul_le_mul_right (slices tiles) (show tile + 1 ≤ tiles from ht)
  rw [Nat.add_mul, Nat.one_mul] at h
  omega

def unanimous (tags : Nat → Nat) (tile width : Nat) : Bool :=
  (List.range width).all fun part =>
    tags (tile * width + part) == tile * width + part + 1

/-- A positive tag certifies only its own rows. Missing, stale or
    misnumbered tags cannot substitute for the matching slice. -/
theorem slices_exact (xs : List UInt8) (tile width : Nat) (tags : Nat → Nat)
    (hw : width > 0) (full : xs.length = 2097152)
    (sound : ∀ part, part < width →
      tags (tile * width + part) = tile * width + part + 1 →
      ∀ i (hi : i < xs.length), i / 4096 % width = part → xs[i] = 0)
    (ok : unanimous tags tile width = true) : nonzero xs = false := by
  simp [unanimous] at ok
  apply (zero_fill_exact xs).mpr
  apply List.ext_getElem (by simp)
  intro i h₁ h₂
  have hi := (coverage i (by omega)).1
  have part := (slice_coverage (i / 4096) width hw).1
  rw [List.getElem_replicate]
  exact (sound _ part (ok _ part) i h₂ rfl).symm

#guard slices 8 == 32
#guard slices 93 == 2
#guard slices 128 == 1
#guard unanimous (fun i => i + 1) 4 7
#guard !unanimous (fun i => if i == 34 then 0 else i + 1) 4 7

/-- The independent restore pass visits a contiguous 64 KiB segment
    with 256 lanes and 16 rounds. No partial segment receives a tag. -/
theorem fill_coverage (i : Nat) (h : i < 65536) :
    i / 4096 < 16 ∧ i % 4096 / 16 < 256 ∧ i % 16 < 16 ∧
    4096 * (i / 4096) + 16 * (i % 4096 / 16) + i % 16 = i := by
  omega

theorem or_exact (words : List UInt32) (acc : UInt32) :
    words.foldl (· ||| ·) acc = 0 ↔ acc = 0 ∧ ∀ w ∈ words, w = 0 := by
  induction words generalizing acc with
  | nil => simp
  | cons w ws ih => simp [ih, UInt32.or_eq_zero_iff, and_assoc]

/-- Each disjoint run owns the next interval of the staging buffer. -/
theorem run_bounds (cursor expected tiles j : Nat)
    (limit : expected ≤ 524288) (fits : tiles * 32 ≤ expected - cursor)
    (inRun : j < tiles * 32) :
    cursor ≤ cursor + j ∧ cursor + j < expected ∧
    cursor + j + 1 ≤ 524288 ∧ cursor + j + 1 ≠ 0 ∧
    (cursor + j) * 4 + 4 ≤ 2097152 := by omega

def fillsValid (expected returned : Nat) (tags : Nat → Nat) : Bool :=
  returned == expected && unanimous tags 0 expected

theorem fill_exact (bytes : List UInt8) (expected returned : Nat) (tags : Nat → Nat)
    (size : bytes.length = expected * 65536)
    (sound : ∀ j, j < returned → tags j = j + 1 →
      ∀ i (hi : i < bytes.length), i / 65536 = j → bytes[i] = 0)
    (ok : fillsValid expected returned tags = true) :
    bytes = List.replicate bytes.length 0 := by
  simp [fillsValid, unanimous] at ok
  apply List.ext_getElem (by simp)
  intro i hi _
  rw [List.getElem_replicate]
  exact sound (i / 65536) (by omega) (ok.2 _ (by omega)) i hi rfl

theorem missing_falls_back (expected returned j : Nat) (tags : Nat → Nat)
    (missing : returned ≠ expected ∨ (j < expected ∧ tags j ≠ j + 1)) :
    fillsValid expected returned tags = false := by
  apply Bool.eq_false_iff.mpr
  intro h
  simp [fillsValid, unanimous] at h
  rcases missing with hne | ⟨lt, hne⟩
  · exact hne h.1
  · exact hne (h.2 j lt)

#guard fillsValid 32 32 (fun i => i+1)
#guard !fillsValid 32 31 (fun i => i+1)
#guard !fillsValid 32 32 (fun i => if i == 31 then 0 else i+1)

/-- A flag can be missing. A positive vote requires all lanes to find
    zero bytes throughout their assigned vectors. A nonzero lane may stop
    early. The final partial tile never receives a vote. -/
structure Tile where
  bytes : List UInt8
  voted : Bool
  full : voted = true → bytes.length = 2097152
  sound : voted = true → nonzero bytes = false

def kept (t : Tile) : List UInt8 := if t.voted then [] else t.bytes

def expand (t : Tile) : List UInt8 :=
  if t.voted then List.replicate t.bytes.length 0 else kept t

theorem exact (t : Tile) : expand t = t.bytes := by
  by_cases h : t.voted = true
  · simpa [expand, h] using (zero_fill_exact t.bytes).mp (t.sound h)
  · simp [expand, kept, h]

theorem packed_round_trip (ts : List Tile) :
    ts.flatMap expand = ts.flatMap Tile.bytes := by simp [show expand = Tile.bytes from funext exact]

theorem packed_budget (ts : List Tile) :
    (ts.flatMap kept).length + (ts.filter Tile.voted).length * 2097152 =
      (ts.flatMap Tile.bytes).length := by
  induction ts with
  | nil => simp
  | cons t ts ih =>
    simp only [List.flatMap_cons, List.length_append, List.filter_cons]
    split
    · rename_i h
      rw [show kept t = [] by simp [kept, h], List.length_nil, List.length_cons, t.full h]
      omega
    · rename_i h
      rw [show kept t = t.bytes by simp [kept, h]]
      omega

/-- A nonempty tile occupies exactly the next segment of the stored
    payload. Even two directories with identical totals can have different
    offsets, so the worker rebuilds them on every handoff. -/
theorem packed_segment (before after : List Tile) (t : Tile) (h : t.voted = false) :
    ((before ++ t :: after).flatMap kept).drop (before.flatMap kept).length =
      t.bytes ++ after.flatMap kept := by
  simp [kept, h]

/-- Count only the savings over the whole mapped working set. Avoid
    forming 64 * omitted or total + 63 in the machine implementation. -/
def prefill (total omitted : Nat) : Bool :=
  decide (0 < total ∧ total / 64 + (decide (total % 64 ≠ 0)).toNat ≤ omitted)

theorem prefill_iff (total omitted : Nat) :
    prefill total omitted = true ↔ total > 0 ∧ total ≤ 64 * omitted := by
  by_cases h : total % 64 = 0 <;> simp [prefill, h] <;> omega

theorem prefill_bound (total omitted size payload limit : Nat)
    (bound : omitted ≤ total) (charge : payload ≤ size)
    (sumOK : total ≤ limit) (room : size ≤ limit - total) :
    omitted + (size - payload) ≤ total + size ∧ total + size ≤ limit ∧
    (total + size) / 64 + (decide ((total + size) % 64 ≠ 0)).toNat ≤ limit := by
  by_cases h : (total + size) % 64 = 0 <;> simp [h] <;> omega

theorem dense_stays_inline (total omitted extra : Nat)
    (dense : 64 * omitted < total) : prefill (total + extra) omitted = false := by
  apply Bool.eq_false_iff.mpr
  intro h
  have := (prefill_iff _ _).mp h
  omega

#guard !prefill 0 0
#guard prefill 134217728 2097152
#guard !prefill 134217729 2097152
#guard !prefill 13153337344 50331648

end Sparse

namespace Routes

/-- A proof of byte identity, not just a matching source address. A
    repeated range can use the device representation only while the owner
    maintains this equality, including across the preload fence. -/
theorem gather_exact (width : Nat) (positive : 0 < width)
    (host : Nat → UInt8) (device : Nat → Nat → UInt8) (cached : Nat → Bool)
    (resident : ∀ p, cached p = true → ∀ i < width, device p i = host (p*width+i))
    (offset : Nat) :
    (if cached (offset / width) then device (offset / width) (offset % width)
     else host offset) = host offset := by
  split
  · rename_i h
    rw [resident _ h _ (Nat.mod_lt _ positive), Nat.mul_comm, Nat.div_add_mod]
  · rfl

/-- A 16-byte read cannot cross a page boundary when its starting byte
    is aligned. The 256 threads cover every vector of a full 4 KiB group. -/
theorem vector_bound (i : Nat) :
    (i * 16) % 1048576 + 16 ≤ 1048576 ∧
    i / 256 * 256 + i % 256 = i ∧ i % 256 < 256 := by omega

/-- For each equal-size candidate compare membership in the compiled plan
    with membership in any alternative plan. The weight counts bytes
    requested in the training trace, including partial intersections. -/
structure Choice where
  weight : Nat
  selected : Bool
  other : Bool

def Ranked (p : Choice) (cut : Nat) :=
  if p.selected then cut ≤ p.weight else p.weight ≤ cut

def gain (s : Choice → Bool) (p : Choice) := if s p then p.weight else 0

def score (s : Choice → Bool) (xs : List Choice) := (xs.map (gain s)).sum

theorem weighted (cut : Nat) (xs : List Choice) (ordered : ∀ p ∈ xs, Ranked p cut) :
    score Choice.other xs + (xs.filter Choice.selected).length * cut ≤
      score Choice.selected xs + (xs.filter Choice.other).length * cut := by
  induction xs with
  | nil => simp [score]
  | cons p xs ih =>
    have h := ordered p (by simp)
    specialize ih (fun a ha => ordered a (by simp [ha]))
    rcases p with ⟨w,s,o⟩
    unfold score at *
    cases s <;> cases o <;> simp [Ranked, gain, Nat.add_mul] at h ⊢ <;> omega

/-- Maximum covered bytes on this trace for an equal page budget.
    There is no claim of optimal latency or prediction of a future trace. -/
theorem optimal (cut : Nat) (xs : List Choice) (ordered : ∀ p ∈ xs, Ranked p cut)
    (budget : (xs.filter Choice.other).length ≤ (xs.filter Choice.selected).length) :
    score Choice.other xs ≤ score Choice.selected xs := by
  have h := weighted cut xs ordered
  have hb := Nat.mul_le_mul_right cut budget
  omega

/-- A column records the reward for placing this page on the GPU and
    the cost of the requests crossing its left edge. Work backwards from
    the requested final state. The initial phantom page has no cost. -/
structure Edge where
  reward : Int
  split : Nat

def cell (a : Edge) (prev cur : Bool) : Int :=
  (if cur then a.reward else 0) - (if prev == cur then 0 else (a.split : Int))

def best : List Edge → Bool → Int
  | [], _ => 0
  | a :: rest, cur =>
      max (best rest false + cell a false cur) (best rest true + cell a true cur)

def path : List Edge → (Nat → Bool) → Int
  | [], _ => 0
  | a :: rest, choose =>
      path rest (fun i => choose (i+1)) + cell a (choose 1) (choose 0)

theorem price_relaxation (xs : List Edge) (choose : Nat → Bool) :
    path xs choose ≤ best xs (choose 0) := by
  induction xs generalizing choose with
  | nil => simp [path, best]
  | cons a xs ih =>
    have h := ih (fun i => choose (i+1))
    simp only [path, best, Nat.zero_add] at h ⊢
    cases e : choose 1 <;> rw [e] at h <;> omega

/-- For a price per selected page, even an over-budget optimum bounds all
    feasible plans. Each price can tighten this upper bound. -/
theorem price_bound (optimum gain : Int) (price used limit : Nat)
    (capacity : used ≤ limit)
    (dominated : gain - (price : Int) * used ≤ optimum) :
    gain ≤ optimum + (price : Int) * limit := by
  have h : (price : Int) * used ≤ (price : Int) * limit := by
    exact Int.mul_le_mul_of_nonneg_left (by omega) (by omega)
  omega

end Routes

end VRAMShift.Transfer
