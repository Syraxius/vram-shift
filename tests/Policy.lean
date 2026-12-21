import VRAMShift.Desktop
import VRAMShift.Managed
import VRAMShift.Residency
open VRAMShift VRAMShift.Job

-- Clients have different stale host data. Video has updated its active copy.
def initial : State Nat := ⟨(fun | llm => 42 | image => 7 | video => 13), some (video, 99)⟩

example : initial.owner = some video := by decide
example : (initial.grant [llm]).isNone := by decide
example : (initial.saved image).isNone := by decide
example : choose [video, image, llm] = some llm := by decide
example : choose [video, image] = some image := by decide

def switchBack : Option (State Nat) := do
  let s ← initial.saved video
  let s ← s.grant [video, llm]
  let s ← s.saved llm
  s.grant [video]

example : (switchBack.map fun s => (s.owner, s.read video, s.read llm)) =
    some (some video, 99, 42) := by decide


example : Arena.aligned 200000 = 200192 := by decide
example : Arena.aligned (200192 + 200000) = 400384 := by decide

open Pool
example : alloc [] 0 = none := by decide
example : alloc [] 257 = some (0, [⟨0, 2⟩]) := by decide
example : alloc [⟨0, 1⟩, ⟨3, 1⟩] 512 =
    some (256, [⟨0, 1⟩, ⟨1, 2⟩, ⟨3, 1⟩]) := by decide
example : alloc [] 8388608 = some (0, [⟨0, 32768⟩]) := by decide
example : alloc [] 8388609 = none := by decide
example : free [⟨0, 2⟩] 256 = none := by decide
example : free [⟨0, 2⟩] 0 = some [] := by decide

open Residency

def sampling : Session := ⟨some ⟨image, .running⟩, 2⟩
def interrupted := handoff sampling image llm [image, llm]

example : interrupted = some ⟨some ⟨llm, .running⟩, 3⟩ := by decide
example : (interrupted.bind fun s => handoff s llm image [llm, image]) = none := by decide
example : (interrupted.bind fun s => handoff s llm image [image]) =
    some ⟨some ⟨image, .running⟩, 4⟩ := by decide
example : accept ⟨some ⟨image, .running⟩, 4⟩ image 2 .pause = none := by decide

-- The Linux driver's checkpoint combines drain, save and release. Until its
-- success is confirmed, a second grant must fail even with higher priority.
example (j : Job) (epoch : Nat) (pending : List Job) :
    (do
      let t ← accept ⟨some ⟨j, .running⟩, epoch⟩ j epoch .pause
      claim t pending) = none := by
  simp [accept, guard, next, claim]

-- One paired cycle ends with both workers parked. It consumes exactly two
-- epochs even when the pending image request arrived first.
example (n : Nat) :
    (do
      let s ← claim ⟨none, n⟩ [image, llm]
      let s ← accept s llm (n+1) .restored
      let s ← handoff s llm image [image]
      let s ← accept s image (n+2) .pause
      let s ← accept s image (n+2) .drained
      let s ← accept s image (n+2) .copied
      accept s image (n+2) .parked) = some ⟨none, n+2⟩ := by
  simp [handoff, accept, guard, next, claim, choose]

def rendering : VRAMShift.Residency.Session := ⟨some ⟨.image, .running⟩, 5⟩
example : VRAMShift.Desktop.interrupt rendering .image 5 .llm true = true := by decide
example : VRAMShift.Desktop.interrupt rendering .image 4 .llm true = false := by decide
example : VRAMShift.Desktop.interrupt rendering .image 5 .image true = false := by decide
example : VRAMShift.Desktop.interrupt rendering .image 5 .llm false = false := by decide
