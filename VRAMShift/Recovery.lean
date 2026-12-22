import VRAMShift.Residency

namespace VRAMShift.Recovery
open Residency

/- A controller ticket is single use. Natural numbers model distinct nonces
   and capabilities. An already issued receipt has no device action. -/
structure Mailbox where
  session : Nat
  permit : Nat
  receipt : Option Nat

def consume (m : Mailbox) (session permit ticket : Nat) : Option Mailbox :=
  if session = m.session ∧ permit = m.permit ∧ m.receipt ≠ some ticket then
    some {m with permit := m.permit + 1, receipt := some ticket}
  else none

theorem single_use {m n : Mailbox} {s p ticket : Nat}
    (ok : consume m s p ticket = some n) (next : Nat) :
    n.receipt = some ticket ∧ consume n s p next = none ∧
    consume n s n.permit ticket = none := by
  unfold consume at ok
  split at ok
  · rename_i h
    cases Option.some.inj ok
    simp [consume, h.2.1]
  · contradiction

structure Image where
  worker : Nat
  device : Nat
  address : Nat
  bytes : List UInt8
  deriving DecidableEq

structure Host where
  generation : Nat
  serial : Nat
  lease : Session
  saved : Image
  quarantined : Bool

def restart (s : Host) : Host := {s with generation := s.generation + 1}

def propose (s : Host) (g seq : Nat) (queue : List Job) : Option Session :=
  if s.quarantined = false ∧ g = s.generation ∧ seq = s.serial then
    claim s.lease queue
  else none

theorem restart_fence (s : Host) (seq : Nat) (q : List Job) :
    (restart s).lease = s.lease ∧ (restart s).saved = s.saved ∧
    propose (restart s) s.generation seq q = none := by
  simp [restart, propose]

theorem replacement_cannot_displace {s : Host} {g seq : Nat} {q : List Job} {t : Session}
    (h : propose (restart s) g seq q = some t) :
    s.lease.lease = none ∧ t.epoch = s.lease.epoch + 1 := by
  unfold propose at h
  split at h
  · exact ⟨(claim_spec h).1, (claim_spec h).2.1⟩
  · contradiction

/- A retry is meaningful only for a completed copy with a mismatch.
   An unknown driver state never authorizes a second hardware command. -/
inductive Readback where
  | unknown
  | complete (data : Image)

def verify (expected : Image) (first : Readback) (retry : Option Image) : Bool :=
  match first with
  | .unknown => false
  | .complete actual => decide (actual = expected ∨ retry = some expected)

def finish (s : Host) (j : Job) (epoch : Nat) (first : Readback) (retry : Option Image) : Host :=
  if !s.quarantined && verify s.saved first retry then
    match accept s.lease j epoch .restored with
    | some next => {s with lease := next}
    | none => {s with quarantined := true}
  else {s with quarantined := true}

theorem failed_copy_preserves (s : Host) (j : Job) (epoch : Nat)
    (first : Readback) (retry : Option Image) (h : verify s.saved first retry = false)
    (g seq : Nat) (q : List Job) :
    let t := finish s j epoch first retry
    t.saved = s.saved ∧ t.lease = s.lease ∧
    propose (restart t) g seq q = none := by
  simp [finish, h, propose, restart]

theorem ambiguous_never_retries (s : Host) (j : Job) (e : Nat) (r : Option Image) :
    finish s j e .unknown r = {s with quarantined := true} := by
  simp [finish, verify]

theorem admission_requires_verified_image (s : Host) (j : Job) (e : Nat)
    (first : Readback) (retry : Option Image)
    (safe : (finish s j e first retry).quarantined = false)
    (running : (finish s j e first retry).lease.lease = some ⟨j, .running⟩) :
    s.lease.epoch = e ∧ s.lease.lease = some ⟨j, .restoring⟩ ∧
    ∃ actual, first = .complete actual ∧ (actual = s.saved ∨ retry = some s.saved) := by
  unfold finish at safe running
  split at safe
  · rename_i h
    rw [ite_eq_left h] at running
    split at safe
    · rename_i t accepted
      rw [accepted] at running
      refine ⟨(authenticated accepted).1, (only_after_restore accepted running).1, ?_⟩
      cases first with
      | unknown => simp [verify] at h
      | complete actual => exact ⟨actual, rfl, by simpa [verify] using (Bool.and_eq_true_iff.mp h).2⟩
    · contradiction
  · contradiction

end VRAMShift.Recovery
