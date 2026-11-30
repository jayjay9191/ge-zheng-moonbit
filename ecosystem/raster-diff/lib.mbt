///|
#derive(Debug)
pub suberror RasterDiffError {
  Invalid(String)
}

///|
pub(all) struct CellMismatch {
  row : Int32
  column : Int32
  expected : Int32
  actual : Int32
}

///|
pub(all) struct RasterDiff {
  matrix : Array[Int32]
  compared : Int32
  skipped : Int32
  mismatches : Int32
  first : CellMismatch?
}

///|
/// Compare row-major rasters in the same grid. Matrix rows are
/// expected classes, columns are actual classes, each in order -2, -1, 0, 1.
pub fn compare_cells(
  width : Int32,
  height : Int32,
  expected : ArrayView[Int32],
  actual : ArrayView[Int32],
  omit_reference_nodata~ : Bool = false,
) -> RasterDiff raise RasterDiffError {
  let area = width.to_int64() * height.to_int64()
  if width <= 0 ||
    height <= 0 ||
    area != expected.length().to_int64() ||
    area != actual.length().to_int64() {
    raise Invalid("dimensions must be positive and match both input lengths")
  }
  let matrix = Array::make(16, 0)
  let mut skipped = 0
  let mut mismatches = 0
  let mut first = None
  for index in 0..<expected.length() {
    let want = expected[index]
    let got = actual[index]
    if want < -2 || want > 1 || got < -2 || got > 1 {
      raise Invalid("unsupported class at flat index \{index}")
    }
    if omit_reference_nodata && want == -2 {
      skipped += 1
      continue
    }
    let bin = (want + 2) * 4 + got + 2
    matrix[bin] += 1
    if want != got {
      mismatches += 1
      if first is None {
        first = Some({
          row: index / width,
          column: index % width,
          expected: want,
          actual: got,
        })
      }
    }
  }
  { matrix, compared: expected.length() - skipped, skipped, mismatches, first, }
}
