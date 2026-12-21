/- One client owns a sorted list of live ranges. Internal indices are in
   256-byte units. A failed operation returns none and changes no state. -/
namespace VRAMShift.Pool

def quantum : Nat := 256
def limit : Nat := 32768
def charge (bytes : Nat) := (bytes + quantum - 1) / quantum

structure Block where
  start : Nat
  size : Nat
  deriving BEq, Repr, DecidableEq

def Block.stop (b : Block) := b.start + b.size
abbrev Layout := List Block

def used : Layout → Nat
  | [] => 0
  | b :: bs => b.size + used bs

def available (bs : Layout) := (limit - used bs) * quantum

/-- Sorted, in bounds, positive lengths, and no overlap. -/
def Valid (lo : Nat) : Layout → Prop
  | [] => lo ≤ limit
  | b :: bs => lo ≤ b.start ∧ 0 < b.size ∧ Valid b.stop bs

/-- First usable gap. The list is canonical, so adjacent free space is
    implicitly coalesced by removing an entry. -/
def place (lo n : Nat) : Layout → Option (Nat × Layout)
  | [] =>
    if lo + n ≤ limit then some (lo, [⟨lo, n⟩]) else none
  | b :: bs =>
    if lo + n ≤ b.start then some (lo, ⟨lo, n⟩ :: b :: bs)
    else do
      let (p, rest) ← place b.stop n bs
      return (p, b :: rest)

def remove (p : Nat) : Layout → Option (Block × Layout)
  | [] => none
  | b :: bs =>
    if p = b.start then some (b, bs)
    else do
      let (found, rest) ← remove p bs
      return (found, b :: rest)

def alloc (bs : Layout) (bytes : Nat) : Option (Nat × Layout) := do
  guard (0 < bytes)
  let (p, next) ← place 0 (charge bytes) bs
  return (p * quantum, next)

def free (bs : Layout) (offset : Nat) : Option Layout := do
  guard (offset % quantum = 0)
  let (_, next) ← remove (offset / quantum) bs
  return next

theorem rounding {n : Nat} (h : n > 0) :
    0 < charge n ∧ n ≤ charge n * quantum ∧ charge n * quantum < n + quantum := by
  unfold charge quantum
  omega

variable {lo n p : Nat} {bs next : Layout}

theorem weaken {lo' : Nat} (ok : Valid lo bs) (h : lo' ≤ lo) : Valid lo' bs := by
  cases bs with
  | nil => exact Nat.le_trans h ok
  | cons b bs => exact ⟨Nat.le_trans h ok.1, ok.2⟩

theorem bounded (ok : Valid lo bs) : lo + used bs ≤ limit := by
  induction bs generalizing lo with
  | nil => exact ok
  | cons b bs ih =>
    obtain ⟨h, _, tail⟩ := ok
    have ht := ih tail
    simp only [used, Block.stop] at *
    omega

theorem member {b : Block} (ok : Valid lo bs) (hb : b ∈ bs) :
    lo ≤ b.start ∧ b.size > 0 ∧ b.stop ≤ limit := by
  induction bs generalizing lo with
  | nil => contradiction
  | cons a bs ih =>
    obtain ⟨low, pos, tail⟩ := ok
    rcases List.mem_cons.mp hb with rfl | h
    · have ht := bounded tail
      exact ⟨low, pos, by omega⟩
    · obtain ⟨h1, h2⟩ := ih tail h
      unfold Block.stop at h1
      exact ⟨by omega, h2⟩

theorem nonoverlap (ok : Valid lo bs) :
    bs.Pairwise (fun a b => a.stop ≤ b.start) := by
  induction bs generalizing lo with
  | nil => exact .nil
  | cons a bs ih =>
    exact .cons (fun _ h => (member ok.2.2 h).1) (ih ok.2.2)

theorem place_spec (ok : Valid lo bs) (positive : n > 0)
    (h : place lo n bs = some (p, next)) :
    Valid lo next ∧ used next = used bs + n ∧ ⟨p, n⟩ ∈ next ∧
    ∀ b ∈ bs, b ∈ next := by
  induction bs generalizing lo p next with
  | nil =>
    simp only [place] at h
    split at h
    · cases h; simp_all [Valid, used, Block.stop]
    · contradiction
  | cons a bs ih =>
    obtain ⟨low, pos, tail⟩ := ok
    simp only [place] at h
    split at h
    · cases h
      exact ⟨⟨Nat.le_refl _, positive, by assumption, pos, tail⟩,
        Nat.add_comm _ _, .head _, fun _ hb => .tail _ hb⟩
    · cases hp : place a.stop n bs with
      | none => simp [hp] at h
      | some r =>
        obtain ⟨q, rest⟩ := r
        simp [hp] at h
        obtain ⟨rfl, rfl⟩ := h
        obtain ⟨valid, cost, fresh, keep⟩ := ih tail hp
        refine ⟨⟨low, pos, valid⟩, ?_, .tail _ fresh, ?_⟩
        · simp [used, cost, Nat.add_assoc]
        · intro b hb
          rcases List.mem_cons.mp hb with rfl | h'
          · exact .head _
          · exact .tail _ (keep _ h')

theorem remove_spec {x : Block} (ok : Valid lo bs)
    (h : remove p bs = some (x, next)) :
    Valid lo next ∧ x ∈ bs ∧ x.start = p ∧ used next + x.size = used bs ∧
    ∀ b, b ∈ next ↔ b ∈ bs ∧ b.start ≠ p := by
  induction bs generalizing lo next with
  | nil => contradiction
  | cons a bs ih =>
    obtain ⟨low, pos, tail⟩ := ok
    simp only [remove] at h
    split at h
    · rename_i he
      cases h
      refine ⟨weaken tail (by unfold Block.stop; omega), .head _, he.symm,
        Nat.add_comm _ _, ?_⟩
      intro b
      constructor
      · intro hb
        have ge := (member tail hb).1
        unfold Block.stop at ge
        exact ⟨.tail _ hb, by omega⟩
      · rintro ⟨hm, hn⟩
        rcases List.mem_cons.mp hm with rfl | hb
        · exact (hn he.symm).elim
        · exact hb
    · rename_i he
      cases hp : remove p bs with
      | none => simp [hp] at h
      | some r =>
        obtain ⟨y, rest⟩ := r
        simp [hp] at h
        obtain ⟨rfl, rfl⟩ := h
        obtain ⟨valid, found, addr, cost, keep⟩ := ih tail hp
        refine ⟨⟨low, pos, valid⟩, .tail _ found, addr, ?_, ?_⟩
        · simp [used, Nat.add_assoc, cost]
        · intro b
          by_cases eq : b = a
          · subst b; simp [Ne.symm he]
          · simp [eq, keep]

theorem alloc_spec {bytes offset : Nat} (ok : Valid 0 bs)
    (h : alloc bs bytes = some (offset, next)) :
    Valid 0 next ∧ offset % quantum = 0 ∧ offset + bytes ≤ limit * quantum ∧
    available next + charge bytes * quantum = available bs ∧
    ∀ b ∈ bs, b ∈ next := by
  by_cases pos : 0 < bytes
  · cases hp : place 0 (charge bytes) bs with
    | none => simp [alloc, guard, pos, hp] at h
    | some r =>
      obtain ⟨q, rest⟩ := r
      simp [alloc, guard, pos, hp] at h
      obtain ⟨rfl, rfl⟩ := h
      obtain ⟨hn, cost, live, keep⟩ := place_spec ok (rounding pos).1 hp
      have endBound := (member hn live).2.2
      have sumBound := bounded hn
      have roundBound := (rounding pos).2.1
      refine ⟨hn, Nat.mul_mod_left _ _, ?_, ?_, keep⟩
      · simp only [Block.stop, quantum] at *
        omega
      · unfold available quantum
        omega
  · simp [alloc, guard, pos] at h; contradiction

theorem free_spec {offset : Nat} (ok : Valid 0 bs)
    (h : free bs offset = some next) :
    Valid 0 next ∧
    (∃ b ∈ bs, b.start * quantum = offset ∧
      available next = available bs + b.size * quantum) ∧
    ∀ b, b ∈ next ↔ b ∈ bs ∧ b.start * quantum ≠ offset := by
  by_cases aligned : offset % quantum = 0
  · cases hp : remove (offset / quantum) bs with
    | none => simp [free, guard, aligned, hp] at h
    | some r =>
      obtain ⟨x, rest⟩ := r
      simp [free, guard, aligned, hp] at h
      subst next
      obtain ⟨valid, found, addr, cost, keep⟩ := remove_spec ok hp
      have hb := bounded ok
      unfold quantum at aligned addr keep
      refine ⟨valid, ⟨x, found, ?_, ?_⟩, ?_⟩
      · unfold quantum; omega
      · unfold available quantum; omega
      · intro b
        rw [keep]
        unfold quantum
        exact and_congr_right fun _ => by omega
  · simp [free, guard, aligned] at h; contradiction

theorem reject_double_free {offset : Nat} (ok : Valid 0 bs)
    (h : free bs offset = some next) : free next offset = none := by
  cases h2 : free next offset with
  | none => rfl
  | some more =>
    obtain ⟨hn, _, keep⟩ := free_spec ok h
    obtain ⟨x, hx, he, _⟩ := (free_spec hn h2).2.1
    exact ((keep x).mp hx).2 he |>.elim

/-- An independent placement criterion in units of 256 bytes. -/
def Fits (lo n p : Nat) (bs : Layout) : Prop :=
  lo ≤ p ∧ p + n ≤ limit ∧ ∀ b ∈ bs, p + n ≤ b.start ∨ b.stop ≤ p

/-- Any candidate gap gives a successful placement at least as early.
    In particular, exhaustion cannot be reported while a fitting gap exists. -/
theorem first_fit (fit : Fits lo n p bs) :
    ∃ q out, place lo n bs = some (q, out) ∧ q ≤ p := by
  induction bs generalizing lo with
  | nil =>
    obtain ⟨low, high, _⟩ := fit
    exact ⟨lo, [⟨lo, n⟩], by simp [place, show lo + n ≤ limit by omega], low⟩
  | cons a bs ih =>
    obtain ⟨low, high, disjoint⟩ := fit
    by_cases gap : lo + n ≤ a.start
    · exact ⟨lo, ⟨lo, n⟩ :: a :: bs, by simp [place, gap], low⟩
    · have side := disjoint a (.head _)
      obtain ⟨q, rest, h, before⟩ := ih (lo := a.stop)
        ⟨by omega, high, fun b hb => disjoint b (.tail _ hb)⟩
      exact ⟨q, a :: rest, by simp [place, gap, h], before⟩

theorem alloc_complete {bytes : Nat} (pos : 0 < bytes)
    (fit : Fits 0 (charge bytes) p bs) :
    ∃ offset out, alloc bs bytes = some (offset, out) ∧ offset ≤ p * quantum := by
  obtain ⟨q, out, h, before⟩ := first_fit fit
  exact ⟨q * quantum, out, by simp [alloc, guard, pos, h], Nat.mul_le_mul_right _ before⟩

theorem remove_placed (ok : Valid lo bs) (pos : 0 < n)
    (h : place lo n bs = some (p, next)) : remove p next = some (⟨p, n⟩, bs) := by
  induction bs generalizing lo p next with
  | nil =>
    simp only [place] at h
    split at h
    · cases h; simp [remove]
    · contradiction
  | cons a bs ih =>
    simp only [place] at h
    split at h
    · cases h; simp [remove]
    · cases hp : place a.stop n bs with
      | none => simp [hp] at h
      | some pair =>
        obtain ⟨q, rest⟩ := pair
        simp [hp] at h
        obtain ⟨rfl, rfl⟩ := h
        obtain ⟨_, apos, tail⟩ := ok
        obtain ⟨valid, _, fresh, _⟩ := place_spec tail pos hp
        have low : a.stop ≤ q := (member valid fresh).1
        have ne : q ≠ a.start := by unfold Block.stop at low; omega
        simp [remove, ne, ih tail hp]

/-- Frees the returned pointer immediately. The exact pre-allocation layout
    is restored, including every prior address and every gap. -/
theorem alloc_free {bytes offset : Nat} (ok : Valid 0 bs)
    (h : alloc bs bytes = some (offset, next)) : free next offset = some bs := by
  by_cases pos : 0 < bytes
  · cases hp : place 0 (charge bytes) bs with
    | none => simp [alloc, guard, pos, hp] at h
    | some pair =>
      obtain ⟨q, rest⟩ := pair
      simp [alloc, guard, pos, hp] at h
      obtain ⟨rfl, rfl⟩ := h
      have rem := remove_placed ok (rounding pos).1 hp
      simp [free, guard, Nat.mul_mod_left, Nat.mul_div_cancel _ (show 0 < quantum by decide), rem]
  · simp [alloc, guard, pos] at h; contradiction

end VRAMShift.Pool
