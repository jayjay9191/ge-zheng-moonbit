///|
test "land region threshold uses the overlap rather than all QA-valid pixels" {
  let before : Chip = {
    scene: "first",
    date: "2024-01-10",
    epsg: 32650,
    x: 300000,
    y: 3500000,
    cell: 30,
    width: 2,
    height: 2,
    red: [10000, 10000, 10000, 10000],
    nir: [10000, 10000, 10000, 10000],
    qa: [0, 128, 128, 128],
    saturation: [0, 0, 0, 0],
  }
  let after = {
    ..before,
    scene: "second",
    date: "2024-02-10",
    nir: [15000, 15000, 15000, 15000],
  }
  let result = compare_classification(before, after, 0.15)
  assert_eq(
    change_regions(result, land_only=true, min_coverage=0.25).gain.pixels,
    1,
  )
  let failure = try {
    ignore(change_regions(result, land_only=true, min_coverage=0.5))
    ""
  } catch {
    Invalid(message) => message
  }
  assert_true(failure.contains("1/4"))
}

///|
test "transition summaries reject contradictory input evidence" {
  let matrix : NdviTransitions = {
    cut_points: [0.25],
    counts: [[1, 0], [0, 0]],
    valid: 1,
    excluded: 1,
    water_excluded: 0,
    qa_screened: true,
    land_only: false,
    valid_fraction: 0.5,
  }
  assert_eq(summarize_ndvi_transitions(matrix).same, 1)
  for
    inconsistent in [
      { ..matrix, valid_fraction: 0.99, },
      { ..matrix, water_excluded: 1, },
    ] {
    let result = Ok(summarize_ndvi_transitions(inconsistent)) catch {
      e => Err(e)
    }
    assert_true(result is Err(_))
  }
}
