/- OS locks supply mutual exclusion. Both workers use the tables emitted from
   this module. The driver must attest to parking and restoration. -/
namespace VRAMShift.Automatic

def quantum (rank : Nat) : Nat :=
  if rank == 0 then 1000 else if rank == 2 then 4000 else 2000

def yieldDue (waiting elapsed idle : Bool) := waiting && (elapsed || idle)
def releaseOK (owned parked : Bool) := owned && parked
def openOK (owned ready : Bool) := owned && ready

/-- The Linux call boundary is protected by the same mutex as the
    counters. A live capture spans multiple host calls. -/
def canClose (due ready quiescent outside safe : Bool) : Bool :=
  due && ready && quiescent && outside && safe

def closeTable : List Nat :=
  (List.range 32).map fun i =>
    (canClose (i.testBit 0) (i.testBit 1) (i.testBit 2)
      (i.testBit 3) (i.testBit 4)).toNat

theorem close_iff (d r s : Bool) (calls captures : Nat) :
    canClose d r (calls == 0) (captures == 0) s = true ↔
    d = true ∧ r = true ∧ calls = 0 ∧ captures = 0 ∧ s = true := by
  simp [canClose, and_assoc]

theorem close_encoding (d r q c s : Bool) :
    closeTable[d.toNat + 2 * r.toNat + 4 * q.toNat + 8 * c.toNat + 16 * s.toNat]? =
    some (canClose d r q c s).toNat := by
  cases d <;> cases r <;> cases q <;> cases c <;> cases s <;> decide

def gate (f : Bool → Bool → Bool) : List Nat :=
  (List.range 4).map fun i => (f (i.testBit 0) (i.testBit 1)).toNat

def dueTable : List Nat :=
  (List.range 8).map fun i =>
    (yieldDue (i.testBit 0) (i.testBit 1) (i.testBit 2)).toNat

theorem bounded (r : Nat) : 1000 ≤ quantum r ∧ quantum r ≤ 4000 := by
  unfold quantum
  split <;> first | decide | split <;> decide

theorem no_contention (expired idle : Bool) :
    yieldDue false expired idle = false := by simp [yieldDue]

theorem no_early_release (o p : Bool) (h : releaseOK o p = true) :
    o = true ∧ p = true := by simpa [releaseOK] using h

theorem no_early_resume (o r : Bool) (h : openOK o r = true) :
    o = true ∧ r = true := by simpa [openOK] using h

/-- If the lock has a unique holder, two different workers cannot admit
    submissions, including while the old owner is restoring. -/
theorem unique_admission (holder : Option Nat) (a b : Nat) (ra rb : Bool)
    (ha : openOK (holder == some a) ra = true)
    (hb : openOK (holder == some b) rb = true) : a = b := by
  have ea : holder = some a := by simpa using (no_early_resume _ _ ha).1
  have eb : holder = some b := by simpa using (no_early_resume _ _ hb).1
  exact Option.some.inj (ea.symm.trans eb)

theorem due_encoding (w e i : Bool) :
    dueTable[w.toNat + 2 * e.toNat + 4 * i.toNat]? = some (yieldDue w e i).toNat := by
  cases w <;> cases e <;> cases i <;> decide

theorem gate_encoding (a b : Bool) :
    (gate releaseOK)[a.toNat + 2 * b.toNat]? = some (releaseOK a b).toNat ∧
    (gate openOK)[a.toNat + 2 * b.toNat]? = some (openOK a b).toNat := by
  cases a <;> cases b <;> decide

/-- The first desktop can enroll a user only with a matching receipt and
    no previous choice. A matching receipt identifies this kit and GPU. -/
def defaultOn (current failed saved : Bool) (steps bytes turns : Nat) : Bool :=
  current && !failed && !saved && steps == 5 && bytes == 75497472 && 9 ≤ turns

theorem defaultOn_iff (c f s : Bool) (n b t : Nat) :
    defaultOn c f s n b t = true ↔
    c = true ∧ f = false ∧ s = false ∧ n = 5 ∧ b = 75497472 ∧ 9 ≤ t := by
  simp [defaultOn, and_assoc]

theorem opt_out_wins (c f : Bool) (n b t : Nat) :
    defaultOn c f true n b t = false := by simp [defaultOn]

end VRAMShift.Automatic
