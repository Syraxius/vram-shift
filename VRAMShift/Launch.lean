import VRAMShift

namespace VRAMShift.Launch

/-- Bits 0 and 1 represent the supported LLM and image service.
    Only a duplicate of the same service is suppressed. -/
def requested (selected active : Nat) (i : Nat) : Bool :=
  selected.testBit i && !active.testBit i

def decision (mask : Nat) : Nat :=
  (if requested mask (mask / 4) 0 then 1 else 0) +
  (if requested mask (mask / 4) 1 then 2 else 0)

def table : List Nat := (List.range 16).map decision

theorem table_entry (i : Fin 16) :
    table[i.val]? = some (decision i.val) := by decide +revert

/-- Each selected service is started exactly when that service is missing,
    regardless of the other service's state. -/
theorem launch_independently : ∀ selected active : Fin 4, ∀ service : Fin 2,
    (decision (selected.val + 4 * active.val)).testBit service.val =
      (selected.val.testBit service.val && !active.val.testBit service.val) := by decide

theorem both_when_idle : decision 3 = 3 := by decide
theorem image_while_llm_running : decision (2 + 4) = 2 := by decide
theorem llm_while_image_running : decision (1 + 8) = 1 := by decide
theorem no_duplicates : ∀ selected : Fin 4, decision (selected.val + 12) = 0 := by decide

/-- Per-row action. The UI tests pending work, exact instance ownership
    and endpoint occupancy in that order. 0 disabled, 1 start, 2 stop. -/
def row (mask : Nat) : Nat :=
  if mask.testBit 0 then 0 else
  if mask.testBit 1 then 2 else
  if mask.testBit 2 then 0 else 1

def actions : List Nat := (List.range 8).map row

theorem stop_only_owned : ∀ m : Fin 8, actions[m.val]? = some 2 ↔
    m.val.testBit 0 = false ∧ m.val.testBit 1 = true := by decide

theorem start_only_free : ∀ m : Fin 8, actions[m.val]? = some 1 ↔
    m.val.testBit 0 = false ∧ m.val.testBit 1 = false ∧ m.val.testBit 2 = false := by decide

/-- A row and its launch generation must both match. -/
def removeInstance (live : String → Option String) (row token : String) :=
  fun key => if key = row ∧ live key = some token then none else live key

theorem sibling_preserved (live : String → Option String) (key row token : String)
    (h : key ≠ row) : removeInstance live row token key = live key := by
  simp [removeInstance, h]

theorem stale_preserved (live : String → Option String) (row token : String)
    (h : live row ≠ some token) : removeInstance live row token row = live row := by
  simp [removeInstance, h]

end VRAMShift.Launch
