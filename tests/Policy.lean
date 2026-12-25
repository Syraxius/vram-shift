import VRAMShift.Automatic
import VRAMShift.ReturnWindow
import VRAMShift.Lanes
import VRAMShift.Balance
import VRAMShift.Groups
import VRAMShift.Concurrent
import VRAMShift.Planning
import VRAMShift.Unified
import VRAMShift.Remote
import VRAMShift.TransferProofs
import VRAMShift.Managed
import VRAMShift.Residency
open VRAMShift VRAMShift.Job

example : Planning.capacity 8192 7680 4096 = 3072 := by decide
example : Planning.layers 3072 2048 257 20 = 3 := by decide
example : Planning.layers 3072 4096 257 20 = 0 := by decide
example : Planning.layers 3072 2048 256 3 = 3 := by decide
example : Planning.select [1, 5, 2, 6] 2 = some [1,5] := by decide
example : Planning.select [1, 1] 1 = none := by decide
example : Planning.select [1] 2 = none := by decide
example : Planning.within 700 0 701 2000 = false := by decide
example : Planning.within 700 2000 700 2000 = true := by decide
example : Planning.within 0 2000 700 2001 = false := by decide
example : Planning.decode (Planning.encode [0, 3, 0]) = [0, 3, 0] := by decide

example : Concurrent.qualifies 100 95 3 2 0 0 50 45 512 = true := by decide
example : Concurrent.qualifies 100 95 3 2 0 0 50 51 512 = false := by decide
example : Concurrent.qualifies 100 80 3 3 1 0 50 40 512 = false := by decide
example : Concurrent.admit true true 8192 7800 4608 3072 4096 = true := by decide
example : Concurrent.admit true false 8192 7800 4608 3072 4096 = false := by decide
example : Concurrent.admit true true 8192 7800 4607 3072 4096 = false := by decide

-- A remote write supersedes the stale value in the old device copy.
private def remapped := Remote.store (Unified.Page.mk 41 9 false) 42
example : (Remote.finish remapped ⟨true, true, true, 42, false⟩).map Unified.read = some 42 := by decide
example : (Remote.finish remapped ⟨true, true, true, 9, false⟩).isNone := by decide
example : (Remote.finish remapped ⟨true, false, true, 42, true⟩).isNone := by decide
example : (Remote.finish remapped ⟨true, true, false, 42, false⟩).isNone := by decide
example : (Remote.finish remapped ⟨true, true, false, 42, true⟩).map Unified.read = some 42 := by decide

private def activeManaged : Residency.Session := ⟨some ⟨llm, .running⟩, 7⟩
example : Unified.release activeManaged llm 7 true true true true = some ⟨none, 7⟩ := by decide
example : Unified.release activeManaged llm 7 true true true false = none := by decide
example : Unified.release activeManaged llm 6 true true true true = none := by decide
example : Unified.release activeManaged image 7 true true true true = none := by decide
example : Unified.release activeManaged llm 7 false true true true = none := by decide
example : Unified.release activeManaged llm 7 true false true true = none := by decide
example : Unified.release activeManaged llm 7 true true false true = none := by decide

example : Transfer.tileAction false true false true = 0 := by decide
example : Transfer.tileAction false false true true = 0 := by decide
example : Transfer.tileAction false true true true = 2 := by decide
example : Transfer.tileAction true true true true = 1 := by decide
example : Transfer.preload 0 64 = 0 := by decide
example : Transfer.preload 128 256 = 128 := by decide

-- A sign bit moves between adjacent words in one 64 KiB stripe.
-- The plain sums match. The position-weighted sums must differ.
example :
    let original := Transfer.moments [(64516, 2147483648), (64520, 0)]
    let changed := Transfer.moments [(64516, 0), (64520, 2147483648)]
    original.1 = changed.1 ∧ original.2 ≠ changed.2 := by decide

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

-- Windows host-progress audit. The age rule can select a waiting image
-- even just after an LLM submitted CUDA work. A selected request alone
-- therefore cannot establish that the current graph can drain.
example : (Desktop.select (Desktop.score 3 60000 0) [⟨1, 2, 59999⟩]).isNone := by decide
example : (Desktop.select (Desktop.score 3 60000 0) [⟨1, 2, 60000⟩]).isSome := by decide

-- The direct allocation whose physical handle is still live stays mapped.
-- Only the worker's movable prefix may be given to canPark.
example :
    let cache : Desktop.Mapping := ⟨true, true, false, true⟩
    let buffer : Desktop.Mapping := ⟨false, true, false, false⟩
    let blocks := [cache, buffer]
    Desktop.disposition cache.direct cache.mapped cache.released cache.accessible = 2 ∧
    Desktop.canPark false false false blocks = false ∧
    (blocks.filter Desktop.moves).length = 1 ∧
    Desktop.canPark false false false (blocks.filter Desktop.moves) = true := by decide

example : Desktop.canTrim ⟨none, 4⟩ 2 = true := by decide
example : Desktop.canTrim ⟨none, 4⟩ 5 = false := by decide
example : Desktop.canTrim ⟨some ⟨llm, .running⟩, 4⟩ 2 = false := by decide
example : Desktop.layerAllowed true true true = true := by decide
example : Desktop.layerAllowed true true false = false := by decide
example : Desktop.layerAllowed true false true = false := by decide

-- Two single-card owners, an overlapping split model and a third independent card.
example : Groups.grantGroup 3 (Groups.occupied [1,2]) = 0 := by decide
example : Groups.grantGroup 3 (Groups.occupied [4]) = 3 := by decide
example : Groups.grantGroup 2 (Groups.occupied [3]) = 0 := by decide
example : Groups.ready 2 2 1 true = false := by decide
example : Groups.ready 2 2 2 true = true := by decide
example : Groups.ready 2 2 2 false = false := by decide

example : Remote.select true true true true false = true := by decide
example : Remote.select true false true true false = false := by decide
example : Remote.select true true true true true = false := by decide
example : Remote.usage 128 [16, 16, 16, 16] = 64 := by decide
example : Remote.partition 16384 9280 25600 = some (16384, 9216) := by decide
example : Remote.partition 0 64 64 = some (0, 64) := by decide
example : Remote.partition 0 64 65 = none := by decide
example : Remote.withScratch 256 128 320 32 = some (224, 96) := by decide
example : Remote.withScratch 16384 9280 25600 1024 = some (16384, 9216) := by decide

example : Lanes.charge [⟨3900, 300⟩, ⟨4000, 500⟩] = 4400 := by decide
example : Lanes.admit 8192 7680 5600 4000 [[⟨2600,400⟩],[⟨3900,300⟩,⟨4000,500⟩]] := by decide
example : Lanes.admit 8192 7680 4511 4000 [[⟨2600,400⟩],[⟨4000,500⟩]] = false := by decide
#guard Lanes.canSave 8188 4980 3136 9558
#guard !Lanes.canSave 8188 4980 7510 9558
#guard !Lanes.canSave 8188 512 3136 9558
#guard !Lanes.canSave 8188 8200 3136 9558
#guard Lanes.parseApp "2048:2049" == none
example : (Balance.choose ⟨4000,8000,8⟩
    [⟨1,⟨3999,8000,8⟩,300,140,1,2⟩, ⟨2,⟨4000,8000,8⟩,300,100,0,2⟩,
     ⟨3,⟨4001,8000,8⟩,200,90,0,2⟩]).map Balance.Plan.id = some 2 := by decide

-- Only a returning, rested client can use the shorter quiet interval.
#guard Automatic.idleTable == [150, 180, 32, 32]
#guard !Automatic.yieldDue true false (31 ≥ Automatic.idleMs true true)
#guard Automatic.yieldDue true false (32 ≥ Automatic.idleMs true true)
#guard !Automatic.yieldDue true false (32 ≥ Automatic.idleMs true false)
#guard !Automatic.yieldDue false true true
#guard !Automatic.canClose true true false true true
#guard !Automatic.canClose true true true false true
#guard Automatic.remainingDelay 30 4 == 26
#guard Automatic.remainingDelay 20 35 == 0
#guard !Automatic.pollPending 1 1 0
#guard !Automatic.pollPending 1 0 0
#guard Automatic.pollPending 1 0 1
#guard Automatic.pollPending 1 0 2
#guard !Automatic.demandDue false true true false
#guard Automatic.demandDue false true false true
#guard Automatic.demandDue true false true false
#guard Automatic.standbyTable == [0,2,0,2,0,2,1,2]
#guard Automatic.shareHere true true true true
#guard !Automatic.shareHere false true true true
#guard !Automatic.shareHere true true false true
#guard !Automatic.shareHere true true true false
#guard !Automatic.shareHere true false true true
#guard Automatic.initialProbe true true true true
#guard !Automatic.initialProbe true false true true
#guard !Automatic.initialProbe false true true true
#guard Automatic.idleUsable true true 5 5 8 40
#guard !Automatic.idleUsable true true 5 6 8 40
#guard !Automatic.idleUsable true true 5 5 8 39
#guard !Automatic.idleUsable true true 5 5 60 10
#guard !Automatic.idleUsable false true 5 5 8 40
#guard Automatic.pairTable == [0,0,0,0,0,0,0,1]
#guard Automatic.launchBudget 9 10 7 1 4999 == 7
#guard Automatic.launchBudget 9 10 7 1 5000 == 9
#guard Automatic.launchBudget 9 10 7 0 0 == 9
#guard Automatic.launchBudget 9 10 0 1 1 == 9
#guard Automatic.launchBudget 9 10 10 1 1 == 9
#guard Automatic.launchBudget 11 10 8 1 1 == 11
#guard Automatic.room (8*1024^3) (3584*1024^2)
#guard !Automatic.room (8*1024^3) (3584*1024^2+1)
#guard !Automatic.room 0 0
#guard Pacing.delay true true true false 64 == 64
#guard Pacing.delay true true true true 64 == 0
#guard Pacing.delay true false true false 65 == 0
#guard Pacing.delay true true false false 65 == 0
#guard Pacing.faster 10 21 256 512
#guard !Pacing.faster 10 20 256 512
#guard Automatic.activeRequest false true true true
#guard !Automatic.activeRequest false true true false
#guard !Automatic.activeRequest true true true true
#guard Automatic.activeStep true false false false == 1
#guard Automatic.activeStep true true true false == 1
#guard Automatic.activeStep true true true true == 0
#guard Automatic.activeStep true true false true == 2
#guard !Automatic.activeAccept true false true true
#guard !Automatic.activeAccept true true false true
#guard Automatic.activeAccept true true true true
#guard Automatic.allowance (8*1024^3) (3584*1024^2) == 0
#guard Automatic.allowance (8*1024^3) (3584*1024^2-1) == 1
#guard Automatic.allowance (8*1024^3) (3*1024^3) == 64*1024^2
#guard Automatic.debit 64 3 2 == some 60
#guard Automatic.debit 64 64 2 == some 0
#guard Automatic.debit 64 65 2 == none
#guard Automatic.debit 1 1 2 == none
#guard Automatic.debit 64 0 1 == none
#guard Automatic.debit 64 1 0 == none
example : (Automatic.Admission.readers (fun i => if i then some 1 else some 2)).mayGrow 1 → False := by
  intro h
  have : (2 : Nat) = 1 := Option.some.inj (h false)
  contradiction

-- A burst after a small reference image can consume the measured reserve.
example : ReturnWindow.partition [(1,7), (2,3), (3,8), (4,1)] 4 =
    ([(2,3), (4,1)], [(1,7), (3,8)]) := by decide
example : ReturnWindow.admit 22107 16288 true true false = false := by decide
example : ReturnWindow.admit 22107 16288 true true true = true := by decide
example : ReturnWindow.limit 24564 = 22107 := by decide
example : ReturnWindow.request 22107 9572 = 13817 := by decide
example : ReturnWindow.room 22107 16288 13817 = 8290 := by decide
example : ReturnWindow.keepLimit 8290 = 7253 := by decide
example : ReturnWindow.keepLimit 1 = 0 := by decide
example : ReturnWindow.room 22107 16288 0 = 0 := by decide
example : ReturnWindow.fits 13817 13318 500 = false := by decide
example : ReturnWindow.turnMs true 4000 850 = 5700 := by decide
example : ReturnWindow.turnMs true 4000 9000 = 6000 := by decide
example : ReturnWindow.turnMs false 4000 850 = 4000 := by decide
example : ReturnWindow.turnMs true 2000 850 = 2000 := by decide
example : ReturnWindow.quiet true true 113 92 = false := by decide
example : ReturnWindow.quiet true true 284 158 = true := by decide
