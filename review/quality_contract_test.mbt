///|
fn quality_after(
  qa : Int32,
  saturation : Int32,
  direct~ : Bool = false,
) -> @lib.Audit raise @lib.AuditError {
  let chip = boundary_chip(2, 1)
  @lib.compare(
    chip,
    { ..chip, qa: [qa, 0], saturation: [saturation, 0], },
    0.15,
    screen_qa=!direct,
  )
}

///|
test "quality flags Landsat dilated cloud without requiring the cloud bit" {
  let report = quality_after(2, 0)
  assert_eq((report.after_reason, report.second_qa.cloud), ([2, 0], 1))
}

///|
test "quality flags high-confidence cirrus as cloud without shadow" {
  let report = quality_after(4, 0)
  assert_eq(
    (report.second_qa.cloud, report.second_qa.shadow, report.valid),
    (1, 0, 1),
  )
}

///|
test "quality clear indicator alone does not mark a pixel as water" {
  let report = quality_after(64, 0)
  assert_eq(
    (report.after_reason, report.water_code, report.both_nonwater_valid),
    ([0, 0], [0, 0], 2),
  )
}

///|
test "quality confidence fields alone do not trigger the primary cloud filter" {
  let report = quality_after(0x300, 0)
  assert_eq((report.classes, report.second_qa.cloud), ([0, 0], 0))
}

///|
test "quality recognizes saturation in the Landsat red band" {
  let report = quality_after(0, 8)
  assert_eq((report.second_qa.saturated, report.after_reason), (1, [5, 0]))
}

///|
test "quality recognizes saturation in the Landsat near infrared band" {
  let report = quality_after(0, 16)
  assert_eq((report.valid, report.after_reason), (1, [5, 0]))
}

///|
test "quality records terrain occlusion separately from sensor saturation" {
  let report = quality_after(0, 2048)
  assert_eq(
    (report.classes, report.after_reason, report.second_qa.saturated),
    ([-2, 0], [7, 0], 0),
  )
  guard Json(report.second_qa) is Object(fields) else {
    abort("expected a JSON quality breakdown")
  }
  assert_eq(fields.get("terrain_occluded"), Some(Json(1)))
}

///|
test "quality preserves pixels with saturation outside the audited bands" {
  let report = quality_after(0, 32)
  assert_eq((report.valid, report.second_qa.saturated), (2, 0))
}

///|
test "quality charges fill before cloud and before snow" {
  let report = quality_after(41, 8)
  assert_eq(
    (report.second_qa.fill, report.second_qa.cloud, report.second_qa.snow),
    (1, 0, 0),
  )
}

///|
test "quality charges cloud before shadow on a dual flagged cell" {
  let report = quality_after(24, 0)
  assert_eq((report.second_qa.cloud, report.second_qa.shadow), (1, 0))
}

///|
test "quality charges shadow before snow on a dual flagged cell" {
  let report = quality_after(48, 0)
  assert_eq((report.second_qa.shadow, report.second_qa.snow), (1, 0))
}

///|
test "quality charges snow before saturation on a dual flagged cell" {
  let report = quality_after(32, 2048)
  assert_eq((report.second_qa.snow, report.second_qa.saturated), (1, 0))
}

///|
test "quality declines a water transition through an excluded cloud cell" {
  let report = quality_after(136, 0)
  assert_eq((report.water_code, report.after_only_water), ([-1, 0], 0))
}

///|
test "quality direct policy still identifies a water transition" {
  let report = quality_after(136, 2048, direct=true)
  assert_eq(
    (report.water_code, report.after_only_water, report.valid),
    ([2, 0], 1, 2),
  )
}

///|
test "quality direct policy still excludes a zero digital number" {
  let chip = boundary_chip(2, 1)
  let result = @lib.compare(
    chip,
    { ..chip, red: [0, 20000], },
    0.15,
    screen_qa=false,
  )
  assert_eq(
    (result.after_reason[0], result.second_qa.fill, result.excluded),
    (1, 1, 1),
  )
}

///|
test "quality first valid reflectance DN remains in the common population" {
  let chip = boundary_chip(2, 1)
  let result = @lib.compare(chip, { ..chip, red: [7273, 7272], }, 0.15)
  assert_eq((result.after_reason, result.valid), ([0, 6], 1))
}

///|
test "quality upper physical reflectance boundary separates adjacent DNs" {
  let chip = boundary_chip(2, 1)
  let result = @lib.compare(chip, { ..chip, nir: [43636, 43637], }, 0.15)
  assert_eq(
    (result.after_reason, result.second_qa.unusable_signal, result.gain),
    ([0, 6], 1, 1),
  )
}

///|
test "quality identical near-zero valid reflectance preserves zero NDVI difference" {
  let chip = { ..boundary_chip(1, 1), red: [7273], nir: [7273], }
  let row = @lib.compare(chip, chip, 0.15)
  assert_eq(
    (row.ndvi_before[0], row.ndvi_after[0], row.delta[0]),
    (Some(0.0), Some(0.0), Some(0.0)),
  )
}

///|
test "quality full NoData rejects a net-change claim" {
  let chip = boundary_chip(2, 1)
  reject_pair(chip, { ..chip, nir: [0, 0], }, "no pixels are valid")
}

///|
test "quality two individually valid masks can have no common valid pixels" {
  let chip = boundary_chip(2, 1)
  reject_pair(
    { ..chip, qa: [8, 0], },
    { ..chip, qa: [0, 8], },
    "no pixels are valid",
  )
}

///|
test "quality comparison reports both causes when each date masks the same cell" {
  let chip = boundary_chip(2, 1)
  let result = @lib.compare(
    { ..chip, qa: [8, 0], },
    { ..chip, qa: [32, 0], },
    0.15,
  )
  assert_eq(
    (result.excluded, result.first_qa.cloud, result.second_qa.snow),
    (1, 1, 1),
  )
}

///|
test "quality impact compares an empty screened intersection with usable direct data" {
  let chip = boundary_chip(1, 1)
  let report = @lib.qa_impact({ ..chip, qa: [32], }, chip, 0.15)
  assert_eq(
    (report.unscreened.valid, report.screened.valid, report.qa_added_exclusions),
    (1, 0, 1),
  )
}

///|
test "quality impact counts an unusable signal in both modes only once" {
  let chip = boundary_chip(2, 1)
  let result = @lib.qa_impact({ ..chip, nir: [0, 20000], }, chip, 0.15)
  assert_eq(
    (
      result.unscreened.excluded,
      result.screened.excluded,
      result.qa_added_exclusions,
    ),
    (1, 1, 0),
  )
}

///|
test "quality water-only gain remains visible outside land-only counts" {
  let chip = boundary_chip(2, 1)
  let water_gain = { ..chip, nir: [40000, 20000], qa: [128, 0], }
  let result = @lib.compare(chip, water_gain, 0.15)
  assert_eq(
    (result.gain, result.both_nonwater_gain, result.after_only_water),
    (1, 0, 1),
  )
}

///|
test "quality reversing the dates exchanges before-only and after-only water" {
  let dry = boundary_chip(2, 1)
  let wet = { ..dry, qa: [128, 0], }
  assert_eq(@lib.compare(wet, dry, 0.15).water_code, [1, 0])
  assert_eq(@lib.compare(dry, wet, 0.15).water_code, [2, 0])
}

///|
test "quality common water is counted without affecting shared coverage" {
  let wet = { ..boundary_chip(1, 1), qa: [128], }
  let result = @lib.compare(wet, wet, 0.15, min_coverage=1.0)
  assert_eq(
    (result.valid, result.both_water, result.both_nonwater_valid),
    (1, 1, 0),
  )
}
