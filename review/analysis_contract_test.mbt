///|
fn four_transitions() -> @lib.NdviTransitions raise @lib.AuditError {
  let (a, b) = signed_window(4, 1, [1, 1, -1, 0])
  @lib.ndvi_transitions(a, b, [0.1, 0.3])
}

///|
test "transition rows represent the earlier date and columns the later date" {
  assert_eq(four_transitions().counts, [[1, 0, 2], [0, 0, 0], [1, 0, 0]])
}

///|
test "transition counts transpose when dates are swapped" {
  let (a, b) = signed_window(4, 1, [1, 1, -1, 0])
  assert_eq(@lib.ndvi_transitions(b, a, [0.1, 0.3]).counts, [
    [1, 0, 1],
    [0, 0, 0],
    [2, 0, 0],
  ])
}

///|
test "transition crossings count a two-band movement at both intervening cuts" {
  let rows = @lib.summarize_ndvi_transitions(four_transitions()).cut_crossings
  assert_eq(rows.map(row => (row.up, row.down, row.net)), [(2, 1, 1), (2, 1, 1)])
}

///|
test "transition disagreement separates net exchange from paired swaps" {
  let summary = @lib.summarize_ndvi_transitions(four_transitions())
  assert_eq(
    (summary.quantity_disagreement, summary.allocation_disagreement),
    (1, 2),
  )
}

///|
test "transition empty middle band has zero retained gained and lost" {
  let band = @lib.summarize_ndvi_transitions(four_transitions()).bands[1]
  assert_eq(
    (band.retained, band.gained, band.lost, band.exchange),
    (0, 0, 0, 0),
  )
}

///|
test "transition moving to the middle band crosses only its lower cut" {
  let a = boundary_chip(1, 1)
  let b = { ..a, nir: [25000], }
  let cuts = @lib.summarize_ndvi_transitions(
      @lib.ndvi_transitions(a, b, [0.1, 0.3]),
    ).cut_crossings
  assert_eq(cuts.map(row => row.net), [1, 0])
}

///|
test "transition exact zero belongs to the higher band" {
  let a = boundary_chip(1, 1)
  assert_eq(@lib.ndvi_transitions(a, a, [0.0]).counts, [[0, 0], [0, 1]])
}

///|
test "transition with the largest supported cut array keeps all empty bands" {
  let a = boundary_chip(1, 1)
  let cuts = Array::makei(16, i => (i - 8).to_double() / 10.0)
  let out = @lib.ndvi_transitions(a, a, cuts)
  assert_eq(
    (out.counts.length(), out.counts[0].length(), out.counts[9][9]),
    (17, 17, 1),
  )
}

///|
test "transition output keeps a snapshot of mutable cut points" {
  let a = boundary_chip(1, 1)
  let cuts = [0.1]
  let out = @lib.ndvi_transitions(a, a, cuts)
  cuts[0] = -0.5
  assert_eq(out.cut_points, [0.1])
}

///|
test "transition bounds accept a coverage floor equal to the valid fraction" {
  let (a, b) = signed_window(2, 1, [1, -2])
  let out = @lib.ndvi_transitions(a, b, [0.1], min_coverage=0.5)
  assert_eq((out.valid, out.excluded, out.valid_fraction), (1, 1, 0.5))
}

///|
test "transition land policy counts QA rejection before counting excluded water" {
  let a = { ..boundary_chip(3, 1), qa: [128 + 8, 128, 0], }
  let out = @lib.ndvi_transitions(a, boundary_chip(3, 1), [0.1], land_only=true)
  assert_eq((out.valid, out.excluded, out.water_excluded), (1, 2, 1))
}

///|
test "transition crops displaced sources before applying normalized thresholds" {
  let a = { ..boundary_chip(2, 1), nir: [40000, 20000], }
  let b = { ..boundary_chip(1, 1), x: a.x + 30, nir: [40000], }
  assert_eq(@lib.ndvi_transitions(a, b, [0.2]).counts, [[0, 1], [0, 0]])
}

///|
test "transition summary rejects claims of more water than excluded cells" {
  let out = { ..four_transitions(), water_excluded: 1, }
  try {
    ignore(@lib.summarize_ndvi_transitions(out))
    fail("water exclusion must be bounded by total exclusions")
  } catch {
    @lib.Invalid(reason) => assert_true(reason.contains("totals"))
    err => raise err
  }
}

///|
test "transition summary rejects non-square matrices before calculating marginals" {
  let out = { ..four_transitions(), counts: [[1, 0, 2], [0, 0], [1, 0, 0]], }
  try {
    ignore(@lib.summarize_ndvi_transitions(out))
    fail("expected a square matrix")
  } catch {
    @lib.Invalid(reason) => assert_true(reason.contains("square"))
    err => raise err
  }
}

///|
test "transition rejects a repeated cut even when left and right neighbours differ" {
  let a = boundary_chip(1, 1)
  try {
    ignore(@lib.ndvi_transitions(a, a, [-0.2, 0.1, 0.1, 0.2]))
    fail("expected duplicate cut rejection")
  } catch {
    @lib.Invalid(reason) => assert_true(reason.contains("strictly increase"))
    err => raise err
  }
}

///|
test "alignment interior shrinks exactly one cell on each side" {
  let chip = boundary_chip(5, 4)
  let out = @lib.alignment_stress(chip, chip, 0.15)
  assert_eq((out.width, out.height, out.valid), (3, 2, 6))
  assert_eq((out.x, out.y), (chip.x + 30, chip.y - 30))
}

///|
test "alignment gives the same stable area at all offsets for a uniform pair" {
  let chip = boundary_chip(3, 3)
  let (out, _, _) = @lib.alignment_stress_with_direction(
    chip,
    chip,
    0.15,
    include_diagonals=true,
  )
  assert_eq(out.scenarios.map(row => row.stable), [1, 1, 1, 1, 1, 1, 1, 1, 1])
  assert_eq((out.min_change_m2, out.max_change_m2), (0L, 0L))
}

///|
test "alignment uniform gain has identical shared and pixelwise extrema" {
  let (a, b) = signed_window(3, 3, Array::make(9, 1))
  let (_, bounds, direction) = @lib.alignment_stress_with_direction(a, b, 0.15)
  assert_eq((bounds.certain_change_m2, bounds.possible_change_m2), (900L, 900L))
  assert_eq((direction.shared_minimum, direction.pixelwise_maximum), (1, 1))
}

///|
test "alignment swapping uniform gain dates flips the signed net but preserves area" {
  let (a, b) = signed_window(3, 3, Array::make(9, 1))
  let (_, bounds, direction) = @lib.alignment_stress_with_direction(b, a, 0.15)
  assert_eq((bounds.certain_change_m2, bounds.possible_change_m2), (900L, 900L))
  assert_eq(
    (
      direction.aligned_net,
      direction.shared_maximum,
      direction.pixelwise_minimum,
    ),
    (-1, -1, -1),
  )
}

///|
test "alignment center-only gain is possible and has no opposite direction" {
  let (a, b) = signed_window(3, 3, [0, 0, 0, 0, 1, 0, 0, 0, 0])
  let (out, bounds, direction) = @lib.alignment_stress_with_direction(
    a, b, 0.15,
  )
  assert_eq((out.unstable, bounds.opposite_direction), (1, 0))
  assert_eq((bounds.certain_change_m2, bounds.possible_change_m2), (0L, 900L))
  assert_eq(
    (direction.aligned_net, direction.shared_minimum, direction.shared_maximum),
    (1, 0, 1),
  )
}

///|
test "alignment cardinal offsets ignore a gain reachable only at a corner" {
  let (a, b) = signed_window(3, 3, [1, 0, 0, 0, 0, 0, 0, 0, 0])
  let (_, bounds, _) = @lib.alignment_stress_with_direction(a, b, 0.15)
  assert_eq(bounds.possible_change_m2, 0L)
  let (_, diagonal, net) = @lib.alignment_stress_with_direction(
    a,
    b,
    0.15,
    include_diagonals=true,
  )
  assert_eq((diagonal.possible_change_m2, net.shared_maximum), (900L, 1))
}

///|
test "alignment threshold equal to the change includes every uniform gain" {
  let (a, b) = signed_window(3, 3, Array::make(9, 1))
  let out = @lib.alignment_stress(a, b, 0.44)
  assert_true(out.scenarios.all(row => row.gain == 1))
}

///|
test "alignment maximum legal threshold yields no change for a moderate gain" {
  let (a, b) = signed_window(3, 3, Array::make(9, 1))
  let out = @lib.alignment_stress(a, b, 2.0)
  assert_true(out.scenarios.all(row => row.gain == 0 && row.stable == 1))
}

///|
test "alignment refuses an empty sweep before accessing raster data" {
  let a = boundary_chip(3, 3)
  try {
    ignore(@lib.alignment_threshold_sweep(a, a, []))
    fail("expected empty threshold rejection")
  } catch {
    @lib.Invalid(reason) =>
      assert_true(reason.contains("at least one threshold"))
    err => raise err
  }
}

///|
test "alignment diagonal QA touches both sides of a one-pixel footprint" {
  let (a, b) = signed_window(3, 3, [-2, 0, 0, 0, 0, 0, 0, 0, 0])
  let (out, _, _) = @lib.alignment_stress_with_direction(
    a,
    b,
    0.15,
    include_diagonals=true,
    screen_qa=false,
  )
  assert_eq((out.valid, out.qa_screened, out.scenarios.length()), (1, false, 9))
}

///|
test "alignment rejects two equally sized cells at the unsupported 60 metre scale" {
  let a = { ..boundary_chip(3, 3), cell: 60, }
  let rejected = try {
    ignore(@lib.alignment_stress(a, a, 0.15))
    false
  } catch {
    @lib.Invalid(_) => true
  }
  assert_true(rejected)
}
