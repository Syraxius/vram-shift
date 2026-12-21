namespace VRAMShift.Transfer

/-- Partition one mapped block into bounded chunks, including a partial tail. -/
def chunk (bytes width offset : Nat) := min width (bytes - offset)

theorem chunk_bounds {bytes width offset : Nat} (h : offset < bytes) (w : 0 < width) :
    0 < chunk bytes width offset ∧ chunk bytes width offset ≤ width ∧
    offset + chunk bytes width offset ≤ bytes ∧
    (offset + chunk bytes width offset < bytes → chunk bytes width offset = width) := by
  unfold chunk
  omega

/-- A completed chunk represents a synchronization followed by exact byte
    comparison. Submitted and checked offsets refer to consecutive prefixes.
    A failure has no transition that advances the checked prefix. -/
structure Progress where
  submitted : Nat
  checked : Nat
  deriving DecidableEq

def issue (bytes width : Nat) (s : Progress) : Progress :=
  {s with submitted := s.submitted + chunk bytes width s.submitted}

def verify (width : Nat) (s : Progress) (equal : Bool) : Option Progress := do
  guard (equal ∧ s.checked < s.submitted)
  return {s with checked := s.checked + chunk s.submitted width s.checked}

theorem issue_bounded {bytes width : Nat} {s : Progress}
    (h : s.submitted < bytes) (w : 0 < width) :
    s.checked = (issue bytes width s).checked ∧
    s.submitted < (issue bytes width s).submitted ∧ (issue bytes width s).submitted ≤ bytes := by
  have bounds := chunk_bounds h w
  simp [issue]
  omega

theorem verified_prefix {width : Nat} {s t : Progress} {equal : Bool}
    (w : 0 < width) (step : verify width s equal = some t) :
    equal = true ∧ s.checked < t.checked ∧ t.checked ≤ s.submitted ∧
    t.submitted = s.submitted := by
  by_cases h : equal = true ∧ s.checked < s.submitted
  · simp [verify, guard, h.1, h.2] at step
    subst t
    have bounds := chunk_bounds h.2 w
    simp [h.1]
    omega
  · simp [verify, guard, h] at step
    contradiction

/-- Slot i and its next use four issues later are identical. Slots for
    intervening transfers are all different, even across a wrap. -/
theorem ring_slots (i : Nat) :
    (i + 4) % 4 = i % 4 ∧
    ∀ j, i < j → j < i + 4 → j % 4 ≠ i % 4 := by
  constructor
  · omega
  · intro j hj h
    omega

theorem failed_compare (width : Nat) (s : Progress) : verify width s false = none := by
  simp [verify, guard]

/-- Every chunk has a unique worker. The workers may complete in any order. -/
theorem unique_lane (i : Nat) : ∃ lane : Fin 4, lane.val = i % 4 ∧
    ∀ other : Fin 4, other.val = i % 4 → other = lane := by
  refine ⟨⟨i % 4, by omega⟩, rfl, ?_⟩
  intro other h
  exact Fin.ext h

/-- If every worker has checked its own chunks, every submitted chunk has
    passed comparison. CUDA copy and synchronization are external assumptions. -/
theorem all_checked (count : Nat) (checked : Nat → Prop)
    (done : ∀ lane : Fin 4, ∀ i < count, i % 4 = lane.val → checked i) :
    ∀ i < count, checked i := by
  intro i hi
  obtain ⟨lane, hl, _⟩ := unique_lane i
  exact done lane i hi hl.symm

/-- Follow the actual step size, starting at an arbitrary global chunk number
    (the ring carries over from earlier blocks). If each lane compared every
    byte in its assigned slices, this covers every requested byte of the block.
    No alignment or multiple-of-four restriction applies to the last slice. -/
theorem block_checked (bytes width : Nat) (w : 0 < width)
    (snapshot restored : Nat → UInt8)
    (offset index : Nat)
    (done : ∀ (lane : Fin 4) i start, index ≤ i → offset ≤ start → start < bytes →
      (start - offset) = (i - index) * width → i % 4 = lane.val →
      ∀ j, start ≤ j → j < start + chunk bytes width start → snapshot j = restored j) :
    ∀ j, offset ≤ j → j < bytes → snapshot j = restored j := by
  intro j lo hi
  have h : offset < bytes := by omega
  obtain ⟨lane, hl, _⟩ := unique_lane index
  by_cases here : j < offset + chunk bytes width offset
  · exact done lane index offset (by omega) (by omega) h (by simp) hl.symm j lo here
  · have hw := (chunk_bounds h w).2.2.2 (by omega)
    apply block_checked bytes width w snapshot restored (offset + width) (index + 1) _ j (by omega) hi
    intro l i start left right bound diff slot
    apply done l i start (by omega) (by omega) bound _ slot
    rw [show i - index = i - (index + 1) + 1 by omega, Nat.add_mul, Nat.one_mul]
    omega
termination_by bytes - offset
decreasing_by omega

end VRAMShift.Transfer
