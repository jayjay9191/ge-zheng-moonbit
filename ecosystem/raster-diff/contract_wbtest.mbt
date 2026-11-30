///|
test "same-count swap is detected and localized" {
  let value = compare_cells(
    3,
    2,
    [0, 1, -1, -2, 0, 1][:],
    [0, -1, 1, -2, 0, 1][:],
  )
  assert_eq(value.mismatches, 2)
  assert_eq(value.compared, 6)
  assert_eq(value.matrix[3 * 4 + 1], 1)
  assert_eq(value.matrix[1 * 4 + 3], 1)
  guard value.first is Some(cell) else { abort("missing mismatch") }
  assert_eq((cell.row, cell.column, cell.expected, cell.actual), (0, 1, 1, -1))
}

///|
test "reference no-data can be omitted without hiding actual no-data" {
  let value = compare_cells(
    2,
    2,
    [-2, 0, 1, -1][:],
    [1, -2, 1, -1][:],
    omit_reference_nodata=true,
  )
  assert_eq((value.compared, value.skipped, value.mismatches), (3, 1, 1))
  guard value.first is Some(cell) else { abort("missing mismatch") }
  assert_eq((cell.row, cell.column), (0, 1))
}

///|
test "range errors in omitted cells and dimensions still fail" {
  assert_true(
    (Ok(compare_cells(1, 1, [-2][:], [2][:], omit_reference_nodata=true)) catch {
      e => Err(e)
    })
    is Err(_),
  )
  assert_true(
    (Ok(compare_cells(2147483647, 2147483647, [], [])) catch { e => Err(e) })
    is Err(_),
  )
  assert_true(
    (Ok(compare_cells(2, 1, [0][:], [0, 0][:])) catch { e => Err(e) }) is Err(_),
  )
}
