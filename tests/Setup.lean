import VRAMShift.Automatic

-- Exercise both sides of every setup condition, including the user's
-- saved decision arriving between the check and default activation.
def main : IO Unit := do
  for i in List.range 64 do
    let ok := VRAMShift.Automatic.defaultOn (i.testBit 0) (i.testBit 1) (i.testBit 2)
      (if i.testBit 3 then 5 else 4) (if i.testBit 4 then 75497472 else 75497471)
      (if i.testBit 5 then 9 else 8)
    IO.print ok.toNat
