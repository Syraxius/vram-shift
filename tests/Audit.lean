import Lean
import Main
import VRAMShift.TransferProofs
import VRAMShift.UnifiedProofs
import VRAMShift.Remote
import VRAMShift.Affine

open Lean

/- Reject unexpected assumptions, including ones hidden behind helpers. -/
run_cmd do
  let allowed := [`propext, `Classical.choice, `Quot.sound]
  let header := (← getEnv).header
  let mut modules : Nat := 0
  let mut declarations : Nat := 0
  for mod in header.moduleNames, data in header.moduleData do
    unless (`VRAMShift).isPrefixOf mod || mod == `Main do continue
    modules := modules + 1
    for decl in data.constants do
      declarations := declarations + 1
      for ax in ← collectAxioms decl.name do
        unless allowed.contains ax do
          throwError "{decl.name} depends on unexpected axiom {ax}"
  if modules == 0 || declarations == 0 then throwError "empty audit"
  logInfo m!"PASS axiom audit of {declarations} declarations in {modules} modules"
