///|
fn exact_gain_cell() -> (@lib.Chip, @lib.Chip) {
  let flat = boundary_chip(1, 1)
  (flat, { ..flat, nir: [40000], })
}

///|
fn threshold_rejected(cut : Double) -> Bool {
  let (a, b) = exact_gain_cell()
  try {
    ignore(@lib.compare(a, b, cut))
    false
  } catch {
    @lib.Invalid(message) => message.contains("NDVI threshold")
  }
}

///|
fn coverage_rejected(floor : Double, expected : String) -> Bool {
  let chip = boundary_chip(2, 1)
  try {
    ignore(
      @lib.compare(chip, { ..chip, qa: [0, 8], }, 0.15, min_coverage=floor),
    )
    false
  } catch {
    @lib.Invalid(message) => message.contains(expected)
  }
}

///|
test "threshold gain includes a Landsat difference exactly equal to 0.44" {
  let (a, b) = exact_gain_cell()
  let result = @lib.compare(a, b, 0.44)
  assert_eq(
    (result.delta[0], result.gain, result.gain_m2),
    (Some(0.44), 1, 900L),
  )
}

///|
test "threshold loss includes the exact negative of a gain cutoff" {
  let (a, b) = exact_gain_cell()
  let result = @lib.compare(b, a, 0.44)
  assert_eq(
    (result.delta[0], result.loss, result.loss_m2),
    (Some(-0.44), 1, 900L),
  )
}

///|
test "threshold neighboring double above a gain cutoff reports stable" {
  let (a, b) = exact_gain_cell()
  let next = (0.44.reinterpret_as_int64() + 1L).reinterpret_as_double()
  assert_eq(@lib.compare(a, b, next).classes, [0])
}

///|
test "threshold neighboring double below the magnitude retains loss" {
  let (a, b) = exact_gain_cell()
  let prior = (0.44.reinterpret_as_int64() - 1L).reinterpret_as_double()
  assert_eq(@lib.compare(b, a, prior).classes, [-1])
}

///|
test "threshold signed positive and negative zero do not qualify" {
  assert_true(threshold_rejected(0.0))
  assert_true(threshold_rejected(-0.0))
}

///|
test "threshold negative cutoff is refused before classifying a valid pair" {
  assert_true(threshold_rejected(-0.15))
}

///|
test "threshold NaN cannot silently classify every pixel as stable" {
  assert_true(threshold_rejected(0x7ff8000000000000L.reinterpret_as_double()))
}

///|
test "threshold infinity is rejected even though it is greater than zero" {
  assert_true(threshold_rejected(0x7ff0000000000000L.reinterpret_as_double()))
}

///|
test "threshold 2 is an accepted upper bound with no changes in this pair" {
  let (a, b) = exact_gain_cell()
  assert_eq(@lib.compare(a, b, 2.0).stable, 1)
}

///|
test "threshold next visible value after 2 is refused" {
  let next = (2.0.reinterpret_as_int64() + 1L).reinterpret_as_double()
  assert_true(threshold_rejected(next))
}

///|
test "threshold smallest positive double does not count a true zero as change" {
  let chip = boundary_chip(1, 1)
  assert_eq(@lib.compare(chip, chip, 1L.reinterpret_as_double()).classes, [0])
}

///|
test "threshold audit averages exact opposite differences to zero" {
  let a = { ..boundary_chip(2, 1), nir: [20000, 40000], }
  let b = { ..a, nir: [40000, 20000], }
  let result = @lib.compare(a, b, 0.44)
  assert_eq(
    (result.mean_delta, result.max_abs_delta, result.gain, result.loss),
    (0.0, 0.44, 1, 1),
  )
}

///|
test "threshold area totals stay separate when positive change is offset by loss" {
  let a = { ..boundary_chip(3, 1), nir: [20000, 40000, 20000], }
  let b = { ..a, nir: [40000, 20000, 40000], }
  let result = @lib.compare(a, b, 0.15)
  assert_eq((result.gain_m2, result.loss_m2), (1800L, 900L))
}

///|
test "threshold sweep with one bin reports zero gain and loss spread" {
  let (a, b) = exact_gain_cell()
  let sweep = @lib.sensitivity(a, b, [0.44])
  assert_eq(
    (sweep.gain_relative_range, sweep.loss_relative_range, sweep.sensitive),
    (0.0, 0.0, false),
  )
}

///|
test "threshold spread at exactly one half is inside the chosen sensitivity limit" {
  let a = boundary_chip(2, 1)
  let b = { ..a, nir: [40000, 30000], }
  let sweep = @lib.sensitivity(a, b, [0.15, 0.44])
  assert_eq(sweep.rows.map(row => row.counts.gain), [2, 1])
  assert_eq((sweep.gain_relative_range, sweep.sensitive), (0.5, false))
}

///|
test "threshold sensitivity can be triggered by losses alone" {
  let (a, b) = exact_gain_cell()
  let sweep = @lib.sensitivity(b, a, [0.15, 0.45])
  assert_eq(
    (sweep.gain_relative_range, sweep.loss_relative_range, sweep.sensitive),
    (0.0, 1.0, true),
  )
}

///|
test "threshold invalid tail cutoff invalidates the whole sweep request" {
  let (a, b) = exact_gain_cell()
  let rejected = try {
    ignore(@lib.sensitivity(a, b, [0.44, 0.15, 0.0]))
    false
  } catch {
    @lib.Invalid(reason) => reason.contains("NDVI threshold")
  }
  assert_true(rejected)
}

///|
test "threshold sweep repeated values keep both row positions and valid counts" {
  let a = boundary_chip(2, 1)
  let b = { ..a, nir: [40000, 40000], qa: [0, 8], }
  let rows = @lib.sensitivity(a, b, [0.45, 0.44, 0.15, 0.44]).rows
  assert_eq(rows.map(row => row.counts.gain), [0, 1, 1, 1])
  assert_eq(rows.map(row => row.counts.excluded), [1, 1, 1, 1])
}

///|
test "coverage inclusive half accepts one of two valid pixels" {
  let chip = boundary_chip(2, 1)
  let report = @lib.compare(
    chip,
    { ..chip, qa: [8, 0], },
    0.15,
    min_coverage=0.5,
  )
  assert_eq((report.valid_fraction, report.valid, report.overlap), (0.5, 1, 2))
}

///|
test "coverage double immediately above half fails the floor" {
  let next = (0.5.reinterpret_as_int64() + 1L).reinterpret_as_double()
  assert_true(coverage_rejected(next, "1/2"))
}

///|
test "coverage rejects an impossible floor above one before reading pixel masks" {
  assert_true(coverage_rejected(1.01, "[0, 1]"))
}

///|
test "coverage rejects negative requested minimum" {
  assert_true(coverage_rejected(-0.01, "[0, 1]"))
}

///|
test "coverage denominator is the overlap rather than the larger input area" {
  let large = boundary_chip(3, 2)
  let one = { ..boundary_chip(1, 1), x: large.x + 60, y: large.y - 30, }
  let audit = @lib.compare(large, one, 0.15, min_coverage=1.0)
  assert_eq((audit.overlap, audit.valid_fraction), (1, 1.0))
}

///|
test "coverage direct mode can meet full support where screening fails" {
  let a = boundary_chip(2, 1)
  let b = { ..a, qa: [0, 8], }
  assert_true(coverage_rejected(1.0, "below minimum"))
  let audit = @lib.compare(a, b, 0.15, screen_qa=false, min_coverage=1.0)
  assert_eq((audit.valid, audit.valid_fraction), (2, 1.0))
}
