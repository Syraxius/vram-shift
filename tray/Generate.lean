import VRAMShift.Launch

def main : IO Unit := do
  let digits := String.join (VRAMShift.Launch.table.map toString)
  IO.println "// Generated from VRAMShift.Launch by tray/Generate.lean."
  let rows := String.join (VRAMShift.Launch.actions.map toString)
  IO.println ("internal static class Policy { internal const string Table = \"" ++ digits ++
    "\"; internal const string Actions = \"" ++ rows ++ "\"; }")
