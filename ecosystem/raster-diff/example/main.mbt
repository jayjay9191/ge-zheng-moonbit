///|
fn main {
  let report = try! @diff.compare_cells(
    3,
    2,
    [0, 1, -1, -2, 0, 1][:],
    [0, -1, 1, -2, 0, 1][:],
  )
  println("compared=\{report.compared}, mismatches=\{report.mismatches}")
  if report.first is Some(cell) {
    println(
      "first=(\{cell.row}, \{cell.column}), \{cell.expected} -> \{cell.actual}",
    )
  }
}
