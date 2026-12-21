import VRAMShift

namespace VRAMShift.Managed

open Pool

/-- A fresh grant number distinguishes successive turns of the same client. -/
structure Session where
  slots : State Layout := ⟨fun _ => [], none⟩
  epoch : Nat := 0

inductive Op where
  | alloc (bytes : Nat)
  | free (offset : Nat)
  | save
  | finish

inductive Request where
  | grant (pending : List Job)
  | worker (job : Job) (epoch : Nat) (op : Op)

inductive Reply where
  | granted (job : Job) (epoch : Nat)
  | allocated (offset remaining : Nat)
  | released (remaining : Nat)
  | ok

def Session.valid (s : Session) := ∀ j, Valid 0 (s.slots.read j)

def edit (s : Session) (j : Job) (bs : Layout) : Session :=
  {s with slots := {s.slots with slot := some (j, bs)}}

def applyOp (s : Session) (j : Job) (op : Op) : Option (Session × Reply) := do
  let bs := s.slots.read j
  match op with
  | .alloc bytes =>
    let (p, next) ← alloc bs bytes
    return (edit s j next, .allocated p (available next))
  | .free p =>
    let next ← free bs p
    return (edit s j next, .released (available next))
  | .save | .finish =>
    let finish := match op with | .finish => true | _ => false
    if bs.isEmpty != finish then none
    else
      let slots ← s.slots.saved j
      return ({s with slots}, .ok)

/-- The interpreter uses this exact transition. On none, the caller retains s. -/
def transition (s : Session) : Request → Option (Session × Reply)
  | .grant pending => do
    let slots ← s.slots.grant pending
    let j ← slots.owner
    return (⟨slots, s.epoch + 1⟩, .granted j (s.epoch + 1))
  | .worker j id op =>
    if s.slots.owner = some j ∧ s.epoch = id then applyOp s j op else none

variable {s t : Session} {j : Job} {id : Nat} {op : Op} {reply : Reply}

theorem init_valid : ({} : Session).valid := by
  intro j
  exact Nat.zero_le _

theorem stale_denied (h : id ≠ s.epoch) :
    transition s (.worker j id op) = none := by
  simp [transition, Ne.symm h]

theorem foreign_denied (h : s.slots.owner ≠ some j) :
    transition s (.worker j id op) = none := by
  simp [transition, h]

theorem fresh_grant {q : List Job}
    (h : transition s (.grant q) = some (t, reply)) :
    s.slots.owner = none ∧ t.epoch = s.epoch + 1 ∧ t.slots.owner = choose q ∧
    t.slots.owner ≠ none ∧ ∀ i, t.slots.read i = s.slots.read i := by
  cases g : s.slots.grant q with
  | none => simp [transition, g] at h
  | some slots =>
    obtain ⟨idle, chosen, active, preserve⟩ := State.grant_spec g
    cases ho : slots.owner with
    | none => contradiction
    | some x =>
      simp [transition, g, ho] at h
      obtain ⟨rfl, rfl⟩ := h
      exact ⟨idle, rfl, chosen, active, preserve⟩

theorem edit_other {i : Job} {bs : Layout}
    (owner : s.slots.owner = some j) (ne : j ≠ i) :
    (edit s j bs).slots.read i = s.slots.read i := by
  cases hs : s.slots.slot with
  | none => simp [State.owner, hs] at owner
  | some pair =>
    obtain ⟨k, old⟩ := pair
    simp [State.owner, hs] at owner
    subst k
    simp [edit, State.read, hs, ne]

theorem edit_valid {bs : Layout} (ok : s.valid) (h : Valid 0 bs)
    (owner : s.slots.owner = some j) : (edit s j bs).valid := by
  intro i
  by_cases eq : j = i
  · simp [edit, State.read, eq, h]
  · rw [edit_other owner eq]
    exact ok i

theorem op_valid (ok : s.valid) (owner : s.slots.owner = some j)
    (h : applyOp s j op = some (t, reply)) :
    t.valid ∧ t.epoch = s.epoch ∧
    ∀ i, j ≠ i → t.slots.read i = s.slots.read i := by
  cases op with
  | alloc n =>
    cases a : alloc (s.slots.read j) n with
    | none => simp [applyOp, a] at h
    | some pair =>
      obtain ⟨offset, next⟩ := pair
      simp [applyOp, a] at h
      obtain ⟨rfl, rfl⟩ := h
      exact ⟨edit_valid ok (alloc_spec (ok j) a).1 owner, rfl, fun _ ne => edit_other owner ne⟩
  | free p =>
    cases f : free (s.slots.read j) p with
    | none => simp [applyOp, f] at h
    | some next =>
      simp [applyOp, f] at h
      obtain ⟨rfl, rfl⟩ := h
      exact ⟨edit_valid ok (free_spec (ok j) f).1 owner, rfl, fun _ ne => edit_other owner ne⟩
  | save | finish =>
    simp only [applyOp] at h
    split at h
    · contradiction
    · cases hs : s.slots.saved j with
      | none => simp [hs] at h
      | some slots =>
        simp [hs] at h
        obtain ⟨rfl, rfl⟩ := h
        refine ⟨fun i => ?_, rfl, fun i _ => (State.saved_spec hs).2.2 i⟩
        rw [(State.saved_spec hs).2.2 i]; exact ok i

theorem step_valid {req : Request} (ok : s.valid)
    (h : transition s req = some (t, reply)) : t.valid ∧ s.epoch ≤ t.epoch := by
  cases req with
  | grant q =>
    obtain ⟨_, fresh, _, _, same⟩ := fresh_grant h
    exact ⟨fun j => by rw [same]; exact ok j, by omega⟩
  | worker job epoch op =>
    simp only [transition] at h
    split at h
    · rename_i auth
      obtain ⟨valid, stable, _⟩ := op_valid ok auth.1 h
      exact ⟨valid, Nat.le_of_eq stable.symm⟩
    · contradiction

/-- Invalid input cannot mutate the session. -/
def advance (s : Session) (req : Request) : Session :=
  match transition s req with
  | none => s
  | some (next, _) => next

theorem history_valid (requests : List Request) :
    (requests.foldl advance ({} : Session)).valid := by
  suffices ∀ start : Session, start.valid → (requests.foldl advance start).valid from
    this {} init_valid
  induction requests with
  | nil => exact fun _ ok => ok
  | cons req tail ih =>
    intro start ok
    apply ih
    unfold advance
    split
    · exact ok
    · rename_i next reply h
      exact (step_valid ok h).1

/-- A handoff, an acknowledgement, or a request from a different client. -/
def untouched (i : Job) : Request → Prop
  | .grant _ | .worker _ _ .save | .worker _ _ .finish => True
  | .worker j _ _ => j ≠ i

theorem other_step {i : Job} {req : Request} (ok : s.valid) (other : untouched i req)
    (h : transition s req = some (t, reply)) : t.slots.read i = s.slots.read i := by
  cases req with
  | grant => exact (fresh_grant h).2.2.2.2 i
  | worker job epoch action =>
    simp only [transition] at h
    split at h
    · rename_i auth
      cases action with
      | alloc | free => exact (op_valid ok auth.1 h).2.2 i other
      | save | finish =>
        simp only [applyOp] at h
        split at h
        · contradiction
        · cases hs : s.slots.saved job with
          | none => simp [hs] at h
          | some slots =>
            simp [hs] at h
            obtain ⟨rfl, rfl⟩ := h
            exact (State.saved_spec hs).2.2 i
    · contradiction

/-- The actual allocator layout and hence its budget survive any number
    of switches and other clients' operations, including rejected ones. -/
theorem layout_isolation {i : Job} (requests : List Request) (ok : s.valid)
    (other : ∀ r ∈ requests, untouched i r) :
    (requests.foldl advance s).slots.read i = s.slots.read i := by
  induction requests generalizing s with
  | nil => rfl
  | cons req tail ih =>
    simp only [List.foldl_cons, advance]
    have rest : ∀ r ∈ tail, untouched i r := fun r hr => other r (.tail _ hr)
    split
    · exact ih ok rest
    · rename_i next reply h
      exact (ih (step_valid ok h).1 rest).trans (other_step ok (other req (.head _)) h)

theorem live_finish_denied (live : (s.slots.read j).isEmpty = false) :
    transition s (.worker j id .finish) = none := by
  simp [transition, applyOp, live]

theorem no_early_regrant {q : List Job} (busy : s.slots.owner ≠ none) :
    transition s (.grant q) = none := by
  cases g : s.slots.grant q with
  | none => simp [transition, g]
  | some slots => exact (busy (State.grant_spec g).1).elim

end VRAMShift.Managed
