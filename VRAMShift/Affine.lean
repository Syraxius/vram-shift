/- Integer model for experiment/block_math.cu. The public Q4_K fixture
   provides groups of 32 codes. Leave the floating epilogue to the caller. -/
namespace VRAMShift.Affine

def hi (s : Int) := (s + 128 + 4096) / 256 - 16
def lo (s : Int) := s - hi s * 256

theorem split_exact (s : Int) :
    s = lo s + 256 * hi s ∧ -128 ≤ lo s ∧ lo s ≤ 127 ∧
      (s + 128) % 256 - 128 = lo s := by
  unfold lo hi
  omega

def signedByte (v : Int) : Int :=
  if v % 256 < 128 then v % 256 else v % 256 - 256

theorem signed_low (s : Int) : signedByte s = lo s := by
  unfold signedByte lo hi
  split <;> omega

theorem upper_byte (s : Int) (lower : -4096 ≤ s) (upper : s ≤ 4064) :
    -16 ≤ hi s ∧ hi s ≤ 16 := by
  unfold hi
  omega

theorem signed_high (s : Int) (lower : -4096 ≤ s) (upper : s ≤ 4064) :
    signedByte (hi s) = hi s := by
  have h := upper_byte s lower upper
  unfold signedByte
  split <;> omega

def reduce (n : Nat) (f : Nat → Int) : Int :=
  match n with
  | 0 => 0
  | k+1 => reduce k f + f k

theorem scaled (n : Nat) (a : Int) (f : Nat → Int) :
    reduce n (fun i => a * f i) = a * reduce n f := by
  induction n with
  | zero => simp [reduce]
  | succ n ih => simp only [reduce, ih, Int.mul_add]

theorem two_planes (n : Nat) (a x : Nat → Int) :
    reduce n (fun i => a i * x i) =
    reduce n (fun i => a i * lo (x i)) + 256 * reduce n (fun i => a i * hi (x i)) := by
  induction n with
  | zero => simp [reduce]
  | succ n ih =>
    have h : a n * x n = a n * lo (x n) + 256 * (a n * hi (x n)) := by
      calc
        _ = a n * (lo (x n) + 256 * hi (x n)) := congrArg (a n * ·) (split_exact _).1
        _ = _ := by rw [Int.mul_add, Int.mul_left_comm (a n) 256]
    simp only [reduce, ih, h]
    omega

structure Block where
  slope : Nat → Int
  offset : Nat → Int
  code : Nat → Nat → Int

abbrev Input := Nat → Nat → Int

def scalar (w : Block) (x : Input) :=
  (reduce 8 (fun g => reduce 32 (fun j => w.slope g * (w.code g j * x g j))),
   reduce 8 (fun g => reduce 32 (fun j => w.offset g * x g j)))

def compiled (w : Block) (x : Input) :=
  let sums := fun g => reduce 32 (x g)
  (reduce 8 (fun g => w.slope g * reduce 32 (fun j => w.code g j * x g j)),
   reduce 8 (fun g => w.offset g * lo (sums g)) +
     256 * reduce 8 (fun g => w.offset g * hi (sums g)))

theorem block_exact (w : Block) (x : Input) : scalar w x = compiled w x := by
  unfold scalar compiled
  simp only [scaled]
  exact Prod.ext rfl (two_planes 8 w.offset (fun g => reduce 32 (x g)))

/-- Shared reads of an immutable block, with a separate accumulator per input. -/
theorem shared_exact (w : Block) (xs : List Input) :
    xs.map (compiled w) = xs.map (scalar w) := by
  rw [funext (block_exact w)]

theorem bounds (n : Nat) (f : Nat → Int) (a b : Int) (h : ∀ i, a ≤ f i ∧ f i ≤ b) :
    n * a ≤ reduce n f ∧ reduce n f ≤ n * b := by
  induction n with
  | zero => simp [reduce]
  | succ n ih =>
    have hn := h n
    simp only [reduce, Int.natCast_succ, Int.add_mul, Int.one_mul]
    omega

theorem group_bounds (x : Nat → Int) (h : ∀ i, -128 ≤ x i ∧ x i ≤ 127) :
    -4096 ≤ reduce 32 x ∧ reduce 32 x ≤ 4064 := by
  exact bounds 32 x (-128) 127 h

theorem scale_bounds (x s : Int) (b : Nat) (hx : -(b:Int) ≤ x ∧ x ≤ b)
    (hs : 0 ≤ s ∧ s ≤ 63) : -(63 * (b:Int)) ≤ s * x ∧ s * x ≤ 63 * b := by
  have h₁ := Int.mul_le_mul_of_nonneg_left hx.1 hs.1
  have h₂ := Int.mul_le_mul_of_nonneg_left hx.2 hs.1
  have h₃ := Int.mul_le_mul_of_nonneg_right hs.2 (Int.natCast_nonneg b)
  rw [Int.mul_neg] at h₁
  omega

/-- Any partial dot of at most 32 nibbles times signed bytes fits.
    This bound is independent of order. -/
theorem dot_bounds (n : Nat) (count : n ≤ 32) (q x : Nat → Int)
    (valid : ∀ i, (0 ≤ q i ∧ q i ≤ 15) ∧ (-128 ≤ x i ∧ x i ≤ 127)) :
    -61440 ≤ reduce n (fun i => q i * x i) ∧
    reduce n (fun i => q i * x i) ≤ 61440 := by
  have h := bounds n (fun i => q i * x i) (-1920) 1920 (by
    intro i
    obtain ⟨⟨hq, hq'⟩, ⟨hx, hx'⟩⟩ := valid i
    have l := Int.mul_le_mul_of_nonneg_left hx hq
    have u := Int.mul_le_mul_of_nonneg_left hx' hq
    omega)
  omega

/-- 61440 covers a full group dot, its offset sum and both signed digits. -/
theorem accumulator (n : Nat) (count : n ≤ 8) (s x : Nat → Int)
    (hs : ∀ i, 0 ≤ s i ∧ s i ≤ 63)
    (hx : ∀ i, -61440 ≤ x i ∧ x i ≤ 61440) :
    -30965760 ≤ reduce n (fun i => s i * x i) ∧
    reduce n (fun i => s i * x i) ≤ 30965760 := by
  have h := bounds n (fun i => s i * x i) (-(63*61440)) (63*61440)
    (fun i => scale_bounds (x i) (s i) 61440 (hx i) (hs i))
  omega

def lane (b : Nat) := ((b / 10 / 32) * 10 + b % 10) * 32 + b / 10 % 32
def blockAt (i : Nat) := (i / 32 / 10 * 32 + i % 32) * 10 + i / 32 % 10
def stripe (b j : Nat) := lane b / 32 * 288 + j * 32 + lane b % 32

private theorem pair32 (a b : Nat) (h : b < 32) :
    (a*32+b)/32 = a ∧ (a*32+b)%32 = b := by omega

private theorem pair10 (a b : Nat) (h : b < 10) :
    (a*10+b)/10 = a ∧ (a*10+b)%10 = b := by omega

theorem roundtrip (b i : Nat) : blockAt (lane b) = b ∧ lane (blockAt i) = i := by
  constructor
  · have h := pair32 (b / 10 / 32 * 10 + b % 10) (b / 10 % 32) (by omega)
    have k := pair10 (b / 10 / 32) (b % 10) (by omega)
    unfold blockAt lane
    rw [h.1, h.2, k.1, k.2]
    omega
  · have h := pair10 (i / 32 / 10 * 32 + i % 32) (i / 32 % 10) (by omega)
    have k := pair32 (i / 32 / 10) (i % 32) (by omega)
    unfold lane blockAt
    rw [h.1, h.2, k.1, k.2]
    omega

theorem layout (b j tiles : Nat) (valid : j < 9) (full : b < tiles*320) :
    stripe b j < tiles*2880 ∧
    blockAt (stripe b j / 288 * 32 + stripe b j % 32) = b ∧
    stripe b j % 288 / 32 = j := by
  have h : lane b < tiles*320 := by unfold lane; omega
  have bound : stripe b j / 288 = lane b / 32 := by unfold stripe; omega
  have index : stripe b j % 32 = lane b % 32 := by unfold stripe; omega
  rw [bound, index, show lane b / 32 * 32 + lane b % 32 = lane b by omega, (roundtrip b b).1]
  unfold stripe
  omega

theorem high_reconstruction (n : Nat) (count : n ≤ 8) (s x : Nat → Int)
    (hs : ∀ i, 0 ≤ s i ∧ s i ≤ 63)
    (hx : ∀ i, -4096 ≤ x i ∧ x i ≤ 4064) :
    -2064384 ≤ 256 * reduce n (fun i => s i * hi (x i)) ∧
    256 * reduce n (fun i => s i * hi (x i)) ≤ 2064384 := by
  have h := bounds n (fun i => s i * hi (x i)) (-(63*16)) (63*16)
    (fun i => scale_bounds _ (s i) 16 (upper_byte (x i) (hx i).1 (hx i).2) (hs i))
  omega

/-- Earliest strictly profitable reuse for fixed nonnegative costs.
    Calibration samples supply estimates, not bounds on future GPU time. -/
def threshold (setup direct transformed : Nat) : Option Nat :=
  if transformed < direct then some (setup / (direct - transformed) + 1) else none

theorem threshold_exact (setup direct transformed uses : Nat) :
    (∃ k, threshold setup direct transformed = some k ∧ k ≤ uses) ↔
      setup + uses * transformed < uses * direct := by
  unfold threshold
  split
  · rename_i lt
    have h := Nat.div_lt_iff_lt_mul (x := setup) (y := uses)
      (k := direct - transformed) (by omega)
    rw [Nat.mul_sub, Nat.lt_sub_iff_add_lt] at h
    rw [← h]
    simp only [Option.some.injEq]
    constructor
    · rintro ⟨_, rfl, hle⟩
      exact hle
    · exact fun hlt => ⟨_, rfl, hlt⟩
  · rename_i ge
    have h := Nat.mul_le_mul_left uses (Nat.le_of_not_gt ge)
    simp
    omega

end VRAMShift.Affine
