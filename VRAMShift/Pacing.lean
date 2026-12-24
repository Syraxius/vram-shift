/- Time slicing is advisory. Each peer already holds a different
   reservation. A hint cannot change ownership or authorize submission. -/
namespace VRAMShift.Pacing

def tick : Nat := 16
def window : Nat := 64
def side : Nat := 2^61
def reference : Nat := 192
def trial : Nat := 512
def cool : Nat := 2000

def candidate (testing peer opposite clear : Bool) : Bool :=
  testing && peer && opposite && clear

theorem needs_all (a p o c : Bool) :
    candidate a p o c = true ↔ a = true ∧ p = true ∧ o = true ∧ c = true := by
  simp [candidate, and_assoc]

def opposite (second : Bool) (ms : Nat) : Bool :=
  decide ((ms / window) % 2 ≠ second.toNat)

def delay (testing peer clear second : Bool) (ms : Nat) : Nat :=
  if candidate testing peer (opposite second ms) clear then window - ms % window else 0

/-- A request is delayed at most to the next boundary. This bounds the
    requested timeout. The OS may resume a thread later. -/
theorem delay_bound (a b c d : Bool) (t : Nat) :
    delay a b c d t ≤ window ∧
    (0 < delay a b c d t → t + delay a b c d t = (t / window + 1) * window) := by
  unfold delay
  split <;> simp [window] <;> omega

theorem no_joint_delay (a b c d e f : Bool) (t : Nat) :
    delay a b c false t = 0 ∨ delay d e f true t = 0 := by
  have h : t / window % 2 = 0 ∨ t / window % 2 = 1 := by omega
  rcases h with h | h
  · left; simp [delay, candidate, opposite, h]
  · right; simp [delay, candidate, opposite, h]

/-- Milliseconds assigned to the opposite slot since time zero. -/
def assigned (second : Bool) (t : Nat) : Nat :=
  t / 128 * 64 + if second then min (t % 128) 64 else t % 128 - 64

theorem debit (a b c s : Bool) (t u : Nat) (gap : t + delay a b c s t ≤ u) :
    assigned s t + delay a b c s t ≤ assigned s u := by
  by_cases ok : candidate a b (opposite s t) c = true
  · simp [delay, ok] at gap ⊢
    cases s <;> simp [assigned, candidate, opposite, window] at * <;> omega
  · simp [delay, ok] at gap ⊢
    cases s <;> simp [assigned] <;> omega

/-- The next poll is scheduled past the requested deadline, even on
    a spurious wake. This models one uninterrupted slot assignment. -/
inductive Schedule (s : Bool) : Nat → Nat → Nat → Prop
  | stop (t : Nat) : Schedule s t t 0
  | step (a b c : Bool) (t u v n : Nat) (gap : t + delay a b c s t ≤ u)
      (rest : Schedule s u v n) : Schedule s t v (delay a b c s t + n)

theorem total_debit {s : Bool} {t u n : Nat} (h : Schedule s t u n) :
    assigned s t + n ≤ assigned s u := by
  induction h with
  | stop => simp
  | step a b c t u v n gap _ ih =>
    have := debit a b c s t u gap
    omega

/-- Across any number of calls during a grant, requested delays use at
    most half the elapsed interval plus half of one boundary window. -/
theorem total_wait {s : Bool} {t u n : Nat} (h : Schedule s t u n) :
    2 * n + t ≤ u + window := by
  have bound := total_debit h
  cases s <;> simp [assigned, window] at * <;> omega

def lane (second : Bool) : Nat := if second then side else 0
def mark (second : Bool) (t d : Nat) : Nat := lane second + (t+d) / tick
def visible (now stamp : Nat) : Prop :=
  now / tick - 2 ≤ stamp ∧ stamp ≤ now / tick + 4

/-- Claims and seven-tick probes fit in a signed 64-bit file offset.
    The two ranges cannot collide even at the last uint64 clock tick. -/
theorem disjoint (t u d : Nat) (ht : t < 2^64) (hu : u < 2^64) (hd : d ≤ window) :
    mark false t d < lane true ∧ t / tick + 4 < lane true ∧
    mark true u d < 2^63 ∧ lane true + u / tick + 4 < 2^63 := by
  simp [mark, lane, tick, side, window] at *
  omega

theorem own_window (t d : Nat) (hd : d ≤ window) :
    visible t ((t+d) / tick) := by
  simp [visible, tick, window] at *
  omega

/-- Even if a client stops submitting, its final marker ages out. -/
theorem stale (t d u : Nat) (hd : d ≤ window) (later : t + 112 ≤ u) :
    ¬ visible u ((t+d) / tick) := by
  simp [visible, tick, window] at *
  omega

/-- Compare finite rates by cross multiplication. Counts saturate and
    an unknown or unusually long interval cannot pass. -/
def faster (n m a b : Nat) : Bool :=
  decide (6 ≤ n ∧ n ≤ 128 ∧ m < 1024 ∧ reference ≤ a ∧ a ≤ 512 ∧
          trial ≤ b ∧ b ≤ 1024 ∧ 105 * n * b ≤ 100 * m * a)

theorem gain (n m a b : Nat) (ok : faster n m a b) :
    0 < a ∧ 0 < b ∧ 0 < n ∧ 100 * (n*b) < 100 * (m*a) := by
  simp [faster, reference, trial, Nat.mul_assoc] at ok
  obtain ⟨hn, _, _, ha, _, hb, _, speed⟩ := ok
  have pos : 0 < n*b := Nat.mul_pos (by omega) (by omega)
  omega

theorem arithmetic (n m a b : Nat) (hn : n ≤ 128) (hm : m < 1024)
    (ha : a ≤ 512) (hb : b ≤ 1024) :
    105*n*b < 2^32 ∧ 100*m*a < 2^32 := by
  have h₁ := Nat.mul_le_mul (Nat.mul_le_mul_left 105 hn) hb
  have h₂ := Nat.mul_le_mul (Nat.mul_le_mul_left 100 (Nat.le_of_lt hm)) ha
  omega

end VRAMShift.Pacing
