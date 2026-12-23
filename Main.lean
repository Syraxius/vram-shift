import VRAMShift.Adaptive
import VRAMShift.Groups
import VRAMShift.Unified
import VRAMShift.Transfer
import VRAMShift.Managed
import VRAMShift.Launch
import VRAMShift.Residency
import VRAMShift.Recovery
import VRAMShift.ExpertFit
import VRAMShift.Compact
import VRAMShift.Concurrent
import VRAMShift.Planning
import VRAMShift.Lanes
import VRAMShift.Balance

open VRAMShift

def parseJob : String → Option Job
  | "llm" => some .llm
  | "image" => some .image
  | "video" => some .video
  | _ => none

def jobName : Job → String
  | .llm => "llm"
  | .image => "image"
  | .video => "video"

/-- Scheduler-only compatibility mode. The managed mode below tracks layouts. -/
def step (s : State Unit) (cmd : List String) : Option (State Unit × String) := do
  match cmd with
  | "grant" :: args =>
    let q ← args.mapM parseJob
    let t ← s.grant q
    let j ← t.owner
    return (t, jobName j)
  | ["saved", name] =>
    let j ← parseJob name
    let t ← s.saved j
    return (t, "ok")
  | _ => none

open Managed

def parseRequest : List String → Option Request
  | "grant" :: jobs => do return .grant (← jobs.mapM parseJob)
  | [action, name, id, value] => do
    let n ← value.toNat?
    let op ← match action with
      | "alloc" => some (Op.alloc n)
      | "free" => some (Op.free n)
      | _ => none
    return .worker (← parseJob name) (← id.toNat?) op
  | [action, name, id] => do
    let op ← match action with
      | "saved" => some Op.save
      | "finished" => some Op.finish
      | _ => none
    return .worker (← parseJob name) (← id.toNat?) op
  | _ => none

def render : Reply → String
  | .granted job id => s!"{jobName job} {id}"
  | .allocated offset free => s!"allocated {offset} {free}"
  | .released free => s!"released {free}"
  | .ok => "ok"

def managedStep (s : Session) (cmd : List String) : Option (Session × String) := do
  let (next, response) ← transition s (← parseRequest cmd)
  return (next, render response)

def serve {α : Type} (start : α) (process : α → List String → Option (α × String)) : IO Unit := do
  let input ← IO.getStdin
  let output ← IO.getStdout
  let mut state := start
  repeat
    let line ← input.getLine
    if line.isEmpty then break
    match process state (line.trimAscii.toString.splitOn " ") with
    | none => output.putStrLn "denied"
    | some (next, reply) =>
      state := next
      output.putStrLn reply
    output.flush

def liveStep (s : Residency.Session) (cmd : List String) : Option (Residency.Session × String) := do
  match cmd with
  | ["pair-round", base, elapsed, pairs, wins, changes, outliers, waited, replied, free] =>
    let ok := Concurrent.qualifies (← base.toNat?) (← elapsed.toNat?) (← pairs.toNat?)
      (← wins.toNat?) (← changes.toNat?) (← outliers.toNat?)
      (← waited.toNat?) (← replied.toNat?) (← free.toNat?)
    return (s, if ok then "yes" else "no")
  | "balance" :: gpu :: ram :: cpus :: rows => do
    guard (!rows.isEmpty && rows.length ≤ 256)
    let budget : Balance.Budget := ⟨← gpu.toNat?, ← ram.toNat?, ← cpus.toNat?⟩
    let best ← Balance.choose budget (← rows.mapM Balance.parse)
    return (s, s!"{best.id} {Balance.cost best}")
  | ["park-budget", total, free, peak, ram] => do
    let ok := Lanes.canSave (← total.toNat?) (← free.toNat?) (← peak.toNat?) (← ram.toNat?)
    return (s, if ok then "ok" else "denied")
  | "lanes" :: total :: initial :: free :: peak :: lanes => do
    guard (!lanes.isEmpty && lanes.length ≤ 32)
    let layout ← lanes.mapM Lanes.parse
    let ok := Lanes.admit (← total.toNat?) (← initial.toNat?) (← free.toNat?) (← peak.toNat?) layout
    return (s, if ok then toString (Lanes.footprint layout) else "denied")
  | ["capacity", total, free, peer, fixed, size, count] =>
    let cap := Planning.capacity (← total.toNat?) (← free.toNat?) (← peer.toNat?)
    let n := Planning.layers cap (← fixed.toNat?) (← size.toNat?) (← count.toNat?)
    return (s, s!"{cap} {n}")
  | ["cpu-select", count, order] =>
    let cpus ← (order.splitOn ",").mapM String.toNat?
    let selected ← Planning.select cpus (← count.toNat?)
    return (s, String.intercalate "," (selected.map toString))
  | ["within", reply, image, wait, finish] =>
    let ok := Planning.within (← reply.toNat?) (← image.toNat?) (← wait.toNat?) (← finish.toNat?)
    return (s, if ok then "yes" else "no")
  | ["pair-admit", a, b, total, initial, free, live, incoming] =>
    guard (a ∈ ["yes", "no"] ∧ b ∈ ["yes", "no"])
    let ok := Concurrent.admit (a == "yes") (b == "yes") (← total.toNat?) (← initial.toNat?)
      (← free.toNat?) (← live.toNat?) (← incoming.toNat?)
    return (s, if ok then "ok" else "denied")
  | ["coexist", total, initial, free, live, incoming] =>
    let ok := Adaptive.join (← total.toNat?) (← initial.toNat?) (← free.toNat?) (← live.toNat?) (← incoming.toNat?)
    return (s, if ok then "ok" else "denied")
  | ["cool", rapid, age, owner, request, waiting] =>
    let hold := Adaptive.cool (← rapid.toNat?) (← age.toNat?) (← owner.toNat?)
      (← request.toNat?) (← waiting.toNat?)
    return (s, if hold then "wait" else "ok")
  | ["pressure", free, prev] =>
    return (s, toString (Adaptive.pressure (← free.toNat?) (← prev.toNat?)))
  | ["reserve", peak, kept] =>
    return (s, toString (Adaptive.reserve (← peak.toNat?) (← kept.toNat?)))
  | ["uvm-lock", name, id, idle, closed, ready, start, observed] =>
    let quiet := Unified.quiet (← start.toNat?) (← observed.toNat?)
    let allow := Unified.mayLock s (← parseJob name) (← id.toNat?)
      (idle == "1" && quiet) (closed == "1") (ready == "1")
    return (s, if allow then "ok" else "denied")
  | ["interrupt", name, id, requester, enabled] =>
    let allow := Desktop.interrupt s (← parseJob name) (← id.toNat?) (← parseJob requester) (enabled == "1")
    return (s, if allow then "ok" else "denied")
  | ["admit", name, id, running, observed] =>
    let allow := Desktop.admit s (← parseJob name) (← id.toNat?) (running == "1") (observed == "1")
    return (s, if allow then "ok" else "denied")
  | ["phase", name, id] =>
    let p ← Residency.phaseFor s (← parseJob name) (← id.toNat?)
    return (s, match p with
      | .restoring => "restoring"
      | .running => "running"
      | .draining => "draining"
      | .copying => "copying"
      | .unmapping => "unmapping")
  | ["prefer-profile", base, elapsed, pairs, wins, mismatches, slow] =>
    let ok := Transfer.preferProfile (← base.toNat?) (← elapsed.toNat?) (← pairs.toNat?)
      (← wins.toNat?) (← mismatches.toNat?) (← slow.toNat?)
    return (s, if ok then "yes" else "no")
  | ["phase-guard", base, first, elapsed, token] =>
    let ok := Transfer.phaseGuard (← base.toNat?) (← first.toNat?) (← elapsed.toNat?) (← token.toNat?)
    return (s, if ok then "yes" else "no")
  | ["expert-fit", layers, experts, budget] =>
    return (s, toString (ExpertFit.hostLayers (← layers.toNat?) (← experts.toNat?) (← budget.toNat?)))
  | ["group", requested, occupied] =>
    return (s, toString (Groups.grantGroup (← requested.toNat?) (← occupied.toNat?)))
  | ["trim", id] =>
    return (s, if Desktop.canTrim s (← id.toNat?) then "ok" else "denied")
  | ["preload", released, requested] =>
    return (s, toString (Transfer.preload (← released.toNat?) (← requested.toNat?)))
  | ["retain", free, movable, need] =>
    return (s, toString (Desktop.retain (← free.toNat?) (← movable.toNat?) (← need.toNat?)))
  | ["budget", d, c, p, n, b, l] =>
    let deficit := Desktop.shortfall (← d.toNat?) (← c.toNat?) (← p.toNat?)
      (← n.toNat?) (← b.toNat?) (← l.toNat?)
    return (s, toString deficit)
  | "pick" :: owner :: elapsed :: idle :: jobs =>
    guard (jobs.length ≤ 256)
    let q ← jobs.zipIdx.mapM fun (field, idx) => do
      let [job, age] := field.splitOn "/" | none
      pure (Desktop.Request.mk (idx+1) (priority (← parseJob job)) (← age.toNat?))
    let f := Desktop.score (← owner.toNat?) (← elapsed.toNat?) (← idle.toNat?)
    return (s, toString (((Desktop.select f q).map Desktop.Request.slot).getD 0))
  | "choose" :: jobs =>
    return (s, jobName (← choose (← jobs.mapM parseJob)))
  | "claim" :: jobs =>
    let t ← Residency.claim s (← jobs.mapM parseJob)
    let l ← t.lease
    return (t, s!"{jobName l.job} {t.epoch}")
  | ["departed", name, id] =>
    let t ← Residency.departed s (← parseJob name) (← id.toNat?)
    return (t, "ok")
  | [action, name, id] =>
    let event ← match action with
      | "restored" => some Residency.Event.restored
      | "pause" => some Residency.Event.pause
      | "drained" => some Residency.Event.drained
      | "copied" => some Residency.Event.copied
      | "rollback" => some Residency.Event.rollback
      | "parked" => some Residency.Event.parked
      | _ => none
    let t ← Residency.accept s (← parseJob name) (← id.toNat?) event
    return (t, "ok")
  | _ => none

def main (args : List String) : IO Unit := do
  match args with
  | ["--live"] => serve {} liveStep
  | ["--live", id] =>
    let some n := id.toNat? | throw (IO.userError "invalid epoch")
    serve { epoch := n } liveStep
  | ["--managed"] => serve {} managedStep
  | [] => serve ⟨fun _ => (), none⟩ step
  | _ => throw (IO.userError "usage: vramshift-policy [--managed | --live]")
