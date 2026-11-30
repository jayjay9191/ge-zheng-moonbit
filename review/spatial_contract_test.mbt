///|
fn signed_window(
  width : Int32,
  height : Int32,
  classes : Array[Int32],
) -> (@lib.Chip, @lib.Chip) {
  let base = boundary_chip(width, height)
  let a = {
    ..base,
    nir: classes.map(code => if code == -1 { 40000 } else { 20000 }),
  }
  let b = {
    ..base,
    nir: classes.map(code => if code == 1 { 40000 } else { 20000 }),
    qa: classes.map(code => if code == -2 { 8 } else { 0 }),
  }
  (a, b)
}

///|
fn contains_pixel_rejection(chip : @lib.Chip, row : Int32, col : Int32) -> Bool {
  try {
    ignore(@lib.inspect_sources(chip, chip, 0.15, row, col))
    false
  } catch {
    @lib.Invalid(reason) => reason.contains("outside")
  }
}

///|
test "spatial first and last pixel centers are based on one-based indices" {
  let chip = boundary_chip(3, 2)
  let first = @lib.inspect_sources(chip, chip, 0.15, 1, 1)
  let last = @lib.inspect_sources(chip, chip, 0.15, 2, 3)
  assert_eq((first.x_center, first.y_center), (300015, 3499985))
  assert_eq((last.x_center, last.y_center), (300075, 3499955))
}

///|
test "spatial coordinate zero is outside the one-based key space" {
  let chip = boundary_chip(2, 2)
  assert_true(contains_pixel_rejection(chip, 0, 1))
  assert_true(contains_pixel_rejection(chip, 1, 0))
}

///|
test "spatial rejects the first row and column just beyond the grid" {
  let chip = boundary_chip(2, 3)
  assert_true(contains_pixel_rejection(chip, 4, 1))
  assert_true(contains_pixel_rejection(chip, 1, 3))
}

///|
test "spatial shifted common window starts at matched cells not input origin" {
  let a = {
    ..boundary_chip(3, 2),
    nir: [21000, 22000, 23000, 24000, 25000, 26000],
  }
  let b = { ..boundary_chip(1, 1), x: a.x + 60, y: a.y - 30, nir: [30000], }
  let e = @lib.inspect_sources(a, b, 0.15, 1, 1)
  assert_eq(
    (e.x_center, e.y_center, e.nir_before, e.nir_after),
    (300075, 3499955, 26000, 30000),
  )
}

///|
test "spatial masked pixel retains raw readings but withholds the delta" {
  let (a, b) = signed_window(2, 1, [-2, 1])
  let evidence = @lib.inspect_sources(a, b, 0.15, 1, 1)
  assert_eq(
    (
      evidence.qa_after,
      evidence.reason_after,
      evidence.class_code,
      evidence.delta,
    ),
    (8, 2, -2, None),
  )
}

///|
test "spatial evidence cannot reuse an audit against different date metadata" {
  let (a, b) = exact_gain_cell()
  let audit = @lib.compare(a, b, 0.15)
  let ok = try {
    ignore(@lib.inspect_pixel(a, { ..b, date: "2024-07-01", }, audit, 1, 1))
    true
  } catch {
    @lib.Invalid(reason) => !reason.contains("sources or common window")
  }
  assert_true(!ok)
}

///|
test "spatial classification-only audit preserves water and class but omits raw difference grids" {
  let a = boundary_chip(2, 1)
  let b = { ..a, qa: [128, 0], nir: [40000, 20000], }
  let result = @lib.compare_classification(a, b, 0.15)
  assert_eq((result.classes, result.water_code), ([1, 0], [2, 0]))
  assert_true(result.delta.is_empty() && result.ndvi_before.is_empty())
}

///|
test "spatial summary returns totals and deliberately omits all pixel grids" {
  let (a, b) = signed_window(3, 1, [1, -1, -2])
  let result = @lib.compare(a, b, 0.15, pixel_grids=false)
  assert_eq((result.gain, result.loss, result.excluded), (1, 1, 1))
  assert_true(
    result.classes.is_empty() &&
    result.water_code.is_empty() &&
    result.before_reason.is_empty(),
  )
}

///|
test "spatial tiles split an uneven width into exact non-overlapping columns" {
  let (a, b) = signed_window(5, 1, [1, 1, -1, 0, -2])
  let tiles = @lib.tile_counts(
    @lib.compare_classification(a, b, 0.15),
    rows=1,
    columns=2,
  )
  assert_eq(tiles.map(tile => (tile.column_start, tile.width)), [(0, 2), (2, 3)])
  assert_eq(tiles.map(tile => (tile.counts.gain, tile.counts.loss)), [
    (2, 0),
    (0, 1),
  ])
}

///|
test "spatial tiles split an uneven height into exact non-overlapping rows" {
  let (a, b) = signed_window(1, 5, [1, 0, -2, -2, -1])
  let tiles = @lib.tile_counts(
    @lib.compare_classification(a, b, 0.15),
    rows=2,
    columns=1,
  )
  assert_eq(
    tiles.map(tile => (tile.row_start, tile.height, tile.counts.excluded)),
    [(0, 2, 0), (2, 3, 2)],
  )
}

///|
test "spatial all-invalid tile is retained in a usable whole window" {
  let (a, b) = signed_window(2, 2, [-2, 1, -2, 0])
  let tiles = @lib.tile_counts(
    @lib.compare_classification(a, b, 0.15),
    rows=1,
    columns=2,
  )
  assert_eq(
    (tiles[0].counts.valid, tiles[0].counts.excluded, tiles[1].counts.valid),
    (0, 2, 2),
  )
}

///|
test "spatial tile labels and window offsets use different documented origins" {
  let (a, b) = signed_window(2, 2, [1, -1, 0, -2])
  let tiles = @lib.tile_counts(@lib.compare_classification(a, b, 0.15))
  assert_eq(tiles.map(t => (t.row, t.column, t.row_start, t.column_start)), [
    (1, 1, 0, 0),
    (1, 2, 0, 1),
    (2, 1, 1, 0),
    (2, 2, 1, 1),
  ])
}

///|
test "spatial stable cell breaks a gain patch on a single row" {
  let (a, b) = signed_window(3, 1, [1, 0, 1])
  let result = @lib.change_regions(@lib.compare_classification(a, b, 0.15))
  assert_eq(
    (
      result.gain.regions,
      result.gain.isolated_pixels,
      result.gain.largest_area_m2,
    ),
    (2, 2, 900L),
  )
}

///|
test "spatial masked cell breaks a loss patch on a single column" {
  let (a, b) = signed_window(1, 3, [-1, -2, -1])
  let result = @lib.change_regions(
    @lib.compare_classification(a, b, 0.15),
    connectivity=8,
  )
  assert_eq(
    (result.loss.regions, result.loss.pixels, result.loss.largest_pixels),
    (2, 2, 1),
  )
}

///|
test "spatial unlike signs never connect despite touching by an edge" {
  let (a, b) = signed_window(2, 2, [1, -1, 1, -1])
  let result = @lib.change_regions(
    @lib.compare_classification(a, b, 0.15),
    connectivity=8,
  )
  assert_eq(
    (
      result.gain.regions,
      result.gain.pixels,
      result.loss.regions,
      result.loss.pixels,
    ),
    (1, 2, 1, 2),
  )
}

///|
test "spatial eight neighbors connect corner-touching negative changes only when requested" {
  let (a, b) = signed_window(2, 2, [-1, 0, 0, -1])
  let audit = @lib.compare_classification(a, b, 0.15)
  assert_eq(@lib.change_regions(audit).loss.regions, 2)
  assert_eq(@lib.change_regions(audit, connectivity=8).loss.largest_pixels, 2)
}

///|
test "spatial minimum patch size keeps a component exactly on the boundary" {
  let (a, b) = signed_window(4, 1, [1, 1, 0, 1])
  let result = @lib.change_regions(
    @lib.compare_classification(a, b, 0.15),
    min_pixels=2,
  )
  assert_eq(
    (
      result.gain.pixels,
      result.gain.discarded_regions,
      result.gain.discarded_pixels,
    ),
    (2, 1, 1),
  )
}

///|
test "spatial all stable window reports empty changes for either sign" {
  let chip = boundary_chip(2, 2)
  let result = @lib.change_regions(
    @lib.compare_classification(chip, chip, 0.15),
  )
  assert_eq(
    (result.gain.regions, result.loss.regions, result.gain.largest_area_m2),
    (0, 0, 0L),
  )
}

///|
test "spatial ring around an invalid hole remains one component" {
  let (a, b) = signed_window(3, 3, [1, 1, 1, 1, -2, 1, 1, 1, 1])
  let result = @lib.change_regions(@lib.compare_classification(a, b, 0.15))
  assert_eq(
    (result.gain.regions, result.gain.pixels, result.gain.largest_area_m2),
    (1, 8, 7200L),
  )
}

///|
test "spatial wet bridge can be removed without changing whole-window classifications" {
  let (a, b) = signed_window(3, 1, [1, 1, 1])
  let audit = @lib.compare_classification(a, { ..b, qa: [0, 128, 0], }, 0.15)
  let dry = @lib.change_regions(audit, land_only=true)
  assert_eq(
    (audit.gain, dry.gain.regions, dry.gain.water_excluded_pixels),
    (3, 2, 1),
  )
}

///|
test "spatial refuses an unsupported neighbor topology" {
  let chip = boundary_chip(1, 1)
  let audit = @lib.compare_classification(chip, chip, 0.15)
  let rejected = try {
    ignore(@lib.change_regions(audit, connectivity=6))
    false
  } catch {
    @lib.Invalid(reason) => reason.contains("4 or 8")
  }
  assert_true(rejected)
}

///|
test "spatial land-only patches require a full water grid" {
  let chip = boundary_chip(1, 1)
  let audit = @lib.compare_classification(chip, chip, 0.15)
  let rejected = try {
    ignore(@lib.change_regions({ ..audit, water_code: [], }, land_only=true))
    false
  } catch {
    @lib.Invalid(reason) => reason.contains("complete water flags")
  }
  assert_true(rejected)
}
