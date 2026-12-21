import VRAMShift

namespace VRAMShift.Residency

/-- A grant includes the time spent restoring and retiring its mapping. -/
inductive Phase where
  | restoring | running | draining | copying | unmapping
  deriving DecidableEq, Repr

structure Lease where
  job : Job
  phase : Phase
  deriving DecidableEq, Repr

structure Session where
  lease : Option Lease := none
  epoch : Nat := 0
  deriving DecidableEq, Repr

inductive Event where
  | restored | pause | drained | copied | parked | rollback
  deriving DecidableEq, Repr

open Phase Event

def next : Phase → Event → Option (Option Phase)
  | restoring, rollback => some none
  | restoring, restored => some (some running)
  | running, pause => some (some draining)
  | draining, drained => some (some copying)
  | copying, copied => some (some unmapping)
  | unmapping, parked => some none
  | _, _ => none

def claim (s : Session) (pending : List Job) : Option Session := do
  guard s.lease.isNone
  let j ← choose pending
  return ⟨some ⟨j, restoring⟩, s.epoch + 1⟩

/-- The host may report a completed process exit. This is separate from
    parking. No snapshot of a dead worker can be resumed. -/
def departed (s : Session) (j : Job) (id : Nat) : Option Session := do
  let current ← s.lease
  guard (current.job = j ∧ s.epoch = id)
  return ⟨none, id⟩

theorem departure_spec {s t : Session} {j : Job} {id : Nat}
    (h : departed s j id = some t) :
    (∃ p, s.lease = some ⟨j, p⟩) ∧ s.epoch = id ∧ t = ⟨none, id⟩ := by
  cases hs : s.lease with
  | none => simp [departed, hs] at h
  | some current =>
    obtain ⟨owner, phase⟩ := current
    by_cases ok : owner = j ∧ s.epoch = id
    · obtain ⟨rfl, rfl⟩ := ok
      simp [departed, hs, guard] at h
      subst t
      exact ⟨⟨phase, rfl⟩, rfl, rfl⟩
    · simp [departed, hs, guard, ok] at h; contradiction

def accept (s : Session) (j : Job) (id : Nat) (event : Event) : Option Session := do
  let current ← s.lease
  guard (current.job = j ∧ s.epoch = id)
  let phase ← next current.phase event
  return ⟨phase.map (Lease.mk j), id⟩

variable {s t : Session} {j : Job} {id : Nat} {event : Event} {q : List Job}

theorem claim_spec (h : claim s q = some t) :
    s.lease = none ∧ t.epoch = s.epoch + 1 ∧
    ∃ job ∈ q, t.lease = some ⟨job, restoring⟩ ∧ ∀ k ∈ q, priority k ≤ priority job := by
  cases hs : s.lease with
  | some => simp [claim, guard, hs] at h; contradiction
  | none =>
    cases hc : choose q with
    | none => simp [claim, guard, hs, hc] at h
    | some job =>
      simp [claim, guard, hs, hc] at h
      subst t
      exact ⟨rfl, rfl, job, choice_is_pending hc, rfl, fun _ hk => choice_is_highest hc hk⟩

theorem authenticated (h : accept s j id event = some t) :
    s.epoch = id ∧ t.epoch = id ∧ ∃ p, s.lease = some ⟨j, p⟩ ∧
    ∃ target, next p event = some target ∧ t.lease = target.map (Lease.mk j) := by
  cases hs : s.lease with
  | none => simp [accept, hs] at h
  | some current =>
    obtain ⟨owner, phase⟩ := current
    by_cases ok : owner = j ∧ s.epoch = id
    · obtain ⟨rfl, rfl⟩ := ok
      cases hn : next phase event with
      | none => simp [accept, hs, guard, hn] at h
      | some target =>
        simp [accept, hs, guard, hn] at h
        subst t
        exact ⟨rfl, rfl, phase, rfl, target, hn, rfl⟩
    · simp [accept, hs, guard, ok] at h; contradiction

theorem only_after_restore (h : accept s j id event = some t)
    (run : t.lease = some ⟨j, running⟩) :
    s.lease = some ⟨j, restoring⟩ ∧ event = restored := by
  obtain ⟨_, _, p, hp, target, hn, ht⟩ := authenticated h
  cases p <;> cases event <;> simp_all [next]

theorem only_after_drain (h : accept s j id event = some t)
    (save : t.lease = some ⟨j, copying⟩) :
    s.lease = some ⟨j, draining⟩ ∧ event = drained := by
  obtain ⟨_, _, p, hp, target, hn, ht⟩ := authenticated h
  cases p <;> cases event <;> simp_all [next]

theorem only_after_copy (h : accept s j id event = some t)
    (unmap : t.lease = some ⟨j, unmapping⟩) :
    s.lease = some ⟨j, copying⟩ ∧ event = copied := by
  obtain ⟨_, _, p, hp, target, hn, ht⟩ := authenticated h
  cases p <;> cases event <;> simp_all [next]

theorem only_after_unmap_or_rollback (h : accept s j id event = some t) (idle : t.lease = none) :
    (s.lease = some ⟨j, unmapping⟩ ∧ event = parked) ∨
    (s.lease = some ⟨j, restoring⟩ ∧ event = rollback) := by
  obtain ⟨_, _, p, hp, target, hn, ht⟩ := authenticated h
  cases p <;> cases event <;> simp_all [next]

/-- Compose the live acknowledgements for one completed switch.
    The queue is sampled at claim time, after the old mapping has gone. -/
def handoff (s : Session) (fromJob toJob : Job) (pending : List Job) : Option Session := do
  let n := s.epoch
  let s ← accept s fromJob n pause
  let s ← accept s fromJob n drained
  let s ← accept s fromJob n copied
  let s ← accept s fromJob n parked
  let s ← claim s pending
  accept s toJob (n + 1) restored

open Job

/-- If the LLM requests service and then yields to the waiting image worker,
    the original class runs again with a fresh epoch. No fairness assumption
    is made about how long the LLM stays active. -/
theorem image_preemption_round_trip (n : Nat) (first second : List Job)
    (requested : llm ∈ first) (waiting : image ∈ second) (idle : llm ∉ second) :
    (do
      let s ← handoff ⟨some ⟨image, running⟩, n⟩ image llm first
      handoff s llm image second) = some ⟨some ⟨image, running⟩, n + 2⟩ := by
  simp [handoff, accept, guard, next, claim, choose, requested, waiting, idle]

end VRAMShift.Residency

namespace VRAMShift.Residency

/-- Replaying acknowledged policy transitions has no native side effects.
    A partially replayed session must never replace the guard's ledger. -/
def replay (s : Session) (entries : List (Job × Nat × Event)) : Option Session :=
  entries.foldlM (fun state e => accept state e.1 e.2.1 e.2.2) s

theorem replay_append (s : Session) (xs ys : List (Job × Nat × Event)) :
    replay s (xs ++ ys) = (replay s xs >>= fun t => replay t ys) := by
  simp [replay, List.foldlM_append]

theorem stale_replay (s : Session) (j : Job) (id : Nat) (ev : Event)
    (stale : s.epoch ≠ id) (xs : List (Job × Nat × Event)) :
    replay s ((j,id,ev) :: xs) = none := by
  have bad : accept s j id ev = none := by
    cases h : accept s j id ev with
    | none => rfl
    | some t => exact False.elim (stale (authenticated h).1)
  simp [replay, bad]

end VRAMShift.Residency

namespace VRAMShift.Residency

def phaseFor (s : Session) (j : Job) (n : Nat) : Option Phase := do
  let owner ← s.lease
  guard (owner.job = j ∧ s.epoch = n)
  return owner.phase

theorem phaseFor_spec {s : Session} {j : Job} {n : Nat} {p : Phase} :
    phaseFor s j n = some p ↔ s.lease = some ⟨j,p⟩ ∧ s.epoch = n := by
  cases h : s.lease with
  | none => simp [phaseFor, h]
  | some a =>
    obtain ⟨who, stage⟩ := a
    by_cases ok : who = j ∧ s.epoch = n
    · simp [phaseFor, h, guard, ok.1, ok.2]
    · simp [phaseFor, h, guard, ok]
      constructor
      · intro impossible; cases impossible
      · rintro ⟨⟨q, _⟩, eq⟩; exact (ok ⟨q,eq⟩).elim

end VRAMShift.Residency
