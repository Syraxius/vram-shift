import VRAMShift.Adaptive

namespace VRAMShift.Planning

/-- MiB available to the first app after protecting the desktop and its peer.
    The second launch still uses the live admission check. -/
def capacity (total free peer : Nat) : Nat :=
  min 20480 (min (total - peer - 1024) (free - peer - 512))

def layers (cap fixed size count : Nat) : Nat :=
  min count ((cap - fixed) / size)

theorem maximal {cap fixed size count : Nat} (hf : fixed ≤ cap) (hs : 0 < size) :
    let n := layers cap fixed size count
    n ≤ count ∧ fixed + n * size ≤ cap ∧
    ∀ m, m ≤ count → fixed + m * size ≤ cap → m ≤ n := by
  dsimp [layers]
  have h := Nat.div_mul_le_self (cap - fixed) size
  have hlo := Nat.mul_le_mul_right size (Nat.min_le_right count ((cap - fixed) / size))
  refine ⟨by omega, by omega, ?_⟩
  intro m hm hfit
  have hdiv := (Nat.le_div_iff_mul_le hs).mpr (show m * size ≤ cap - fixed by omega)
  omega

theorem jointlyFits {total free peer fixed size count : Nat}
    (hf : fixed ≤ capacity total free peer) (hl : 256 ≤ fixed)
    (hs : 0 < size) (hp : 256 ≤ peer) (hb : free ≤ total) :
    let live := fixed + layers (capacity total free peer) fixed size count * size
    Adaptive.join total free (free - live) live peer = true := by
  have bound := (maximal (count := count) hf hs).2.1
  generalize layers (capacity total free peer) fixed size count = n at *
  simp only [Adaptive.join, decide_eq_true_eq]
  unfold capacity at bound hf
  omega

/-- Returning processor numbers only from the allowed, deduplicated list.
    The native adapter orders it by cache locality before this call. -/
def select (eligible : List Nat) (count : Nat) : Option (List Nat) :=
  if eligible.Nodup ∧ 0 < count ∧ count ≤ eligible.length then
    some (eligible.take count)
  else none

theorem exactSubset {xs ys : List Nat} {n : Nat} (h : select xs n = some ys) :
    ys.Nodup ∧ ys.length = n ∧ 0 < n ∧ ∀ y ∈ ys, y ∈ xs := by
  unfold select at h
  split at h
  next ok =>
    obtain ⟨hd, hn, hc⟩ := ok
    cases h
    exact ⟨hd.take, by simp [Nat.min_eq_left hc], hn, fun _ => List.mem_of_mem_take⟩
  next => contradiction

/-- Optional per-case service limits. Zero leaves a limit unset. -/
def within (replyLimit imageLimit wait image : Nat) : Bool :=
  decide ((replyLimit = 0 ∨ wait ≤ replyLimit) ∧
          (imageLimit = 0 ∨ image ≤ imageLimit))

theorem respects {r i w b : Nat} (h : within r i w b = true) :
    (0 < r → w ≤ r) ∧ (0 < i → b ≤ i) := by
  simp [within] at h
  omega

/-- Checkpoint pages carry either all their bytes or the length of a zero run. -/
def encode (xs : List UInt8) : Nat ⊕ List UInt8 :=
  if xs = List.replicate xs.length 0 then .inl xs.length else .inr xs

def decode : Nat ⊕ List UInt8 → List UInt8
  | .inl n => List.replicate n 0
  | .inr xs => xs

theorem roundTrip (pages : List (List UInt8)) :
    (pages.map encode).map decode = pages := by
  have one (p : List UInt8) : decode (encode p) = p := by
    unfold encode
    split
    next h => exact h.symm
    next => rfl
  induction pages with
  | nil => rfl
  | cons p ps ih => simp only [List.map_cons, one, ih]

end VRAMShift.Planning

namespace VRAMShift.Planning.Scatter

/-- A gap carries a length. A copied run carries its bytes. Only lengths
    and positions (the mask) are needed to replay the compact payload. -/
abbrev Part := Nat ⊕ List UInt8

def payload : List Part → List UInt8
  | [] => []
  | .inl _ :: ps => payload ps
  | .inr data :: ps => data ++ payload ps

def replay : List Part → List UInt8 → List UInt8
  | [], _ => []
  | .inl n :: ps, src => List.replicate n 0 ++ replay ps src
  | .inr run :: ps, src => src.take run.length ++ replay ps (src.drop run.length)

theorem exact (ps : List Part) :
    replay ps (payload ps) = (ps.map decode).flatten := by
  induction ps with
  | nil => rfl
  | cons p ps ih =>
    cases p <;> simp [payload, replay, decode, ih]

theorem reconstruct (pages : List (List UInt8)) :
    replay (pages.map encode) (payload (pages.map encode)) = pages.flatten := by
  rw [exact, roundTrip]

theorem coalesce (a b : List UInt8) (ps : List Part) (src : List UInt8)
    :
    replay (.inr a :: .inr b :: ps) src = replay (.inr (a ++ b) :: ps) src := by
  simp [replay, List.drop_drop, ← List.append_assoc, List.take_add]

end VRAMShift.Planning.Scatter
