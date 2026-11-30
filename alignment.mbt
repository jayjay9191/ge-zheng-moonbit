///|
#derive(ToJson)
pub(all) struct ShiftScenario {
  dc : Int32
  dr : Int32
  gain : Int32
  loss : Int32
  stable : Int32
  different_from_base : Int32
}

///|
#derive(ToJson)
pub(all) struct AlignmentStress {
  first_scene : String
  second_scene : String
  epsg : Int32
  x : Int32
  y : Int32
  width : Int32
  height : Int32
  cell : Int32
  threshold : Double
  qa_screened : Bool
  valid : Int32
  valid_fraction : Double
  unstable : Int32
  min_change_m2 : Int64
  max_change_m2 : Int64
  scenarios : Array[ShiftScenario]
  stability : Array[Int32]
}

///|
#derive(ToJson)
pub(all) struct AlignmentChangeBounds {
  certain_change_m2 : Int64
  possible_change_m2 : Int64
  opposite_direction : Int32
}

///|
/// Signed gain minus loss, measured in pixels on the common valid footprint.
#derive(ToJson)
pub(all) struct AlignmentDirectionBounds {
  aligned_net : Int32
  shared_minimum : Int32
  shared_maximum : Int32
  pixelwise_minimum : Int32
  pixelwise_maximum : Int32
}

///|
/// Sample the second chip at the aligned location and its four immediate
/// neighbours. All scenarios share the same footprint and valid population.
/// The stability raster uses -2 for masked cells, -1/0/1 for unanimous
/// classifications and 2 for cells whose classification depends on the offset.
pub fn alignment_stress(
  before : Chip,
  after : Chip,
  threshold : Double,
  screen_qa~ : Bool = true,
  min_coverage~ : Double = 0.0,
) -> AlignmentStress raise AuditError {
  let (stress, _) = alignment_stress_with_bounds(
    before,
    after,
    threshold,
    screen_qa~,
    min_coverage~,
  )
  stress
}

///|
/// Intersect and union the per-pixel change sets across the tested offsets.
/// Optionally include the four diagonal neighbours in the same valid footprint.
/// The lower and upper bounds allow each pixel to take a different offset.
/// Opposite-direction pixels meet both the gain and the loss criterion.
pub fn alignment_stress_with_bounds(
  before : Chip,
  after : Chip,
  threshold : Double,
  screen_qa~ : Bool = true,
  min_coverage~ : Double = 0.0,
  include_diagonals~ : Bool = false,
) -> (AlignmentStress, AlignmentChangeBounds) raise AuditError {
  let (stress, bounds, _) = alignment_stress_with_direction(
    before,
    after,
    threshold,
    screen_qa~,
    min_coverage~,
    include_diagonals~,
  )
  (stress, bounds)
}

///|
/// Bound the signed net when the offset is shared by the entire footprint
/// and when each pixel can choose independently from the same tested offsets.
pub fn alignment_stress_with_direction(
  before : Chip,
  after : Chip,
  threshold : Double,
  screen_qa~ : Bool = true,
  min_coverage~ : Double = 0.0,
  include_diagonals~ : Bool = false,
) -> (AlignmentStress, AlignmentChangeBounds, AlignmentDirectionBounds) raise AuditError {
  validate_threshold(threshold)
  validate_coverage(min_coverage)
  let window = alignment_window(before, after)
  let { col0, row0, col1, row1, .. } = window
  let width = col1 - col0
  let height = row1 - row0
  let offsets = alignment_offsets(include_diagonals)
  let gain = Array::make(offsets.length(), 0)
  let loss = Array::make(offsets.length(), 0)
  let differences = Array::make(offsets.length(), 0)
  let stability = Array::make(width * height, -2)
  let mut unstable = 0
  let mut certain = 0
  let mut possible = 0
  let mut opposite = 0
  let mut pixelwise_minimum = 0
  let mut pixelwise_maximum = 0
  let valid = scan_alignment(before, after, window, offsets, screen_qa, (
    index,
    deltas,
  ) => {
    let base = classify_change(deltas[0], threshold)
    // Bits from low to high represent loss, stable and gain.
    let mut votes = 0
    for i in 0..<offsets.length() {
      let code = if i == 0 {
        base
      } else {
        classify_change(deltas[i], threshold)
      }
      votes = votes | (1 << (code + 1))
      if code == 1 {
        gain[i] += 1
      } else if code == -1 {
        loss[i] += 1
      }
      if code != base {
        differences[i] += 1
      }
    }
    if (votes & 2) == 0 {
      certain += 1
    }
    if (votes & 5) != 0 {
      possible += 1
    }
    if (votes & 5) == 5 {
      opposite += 1
    }
    pixelwise_minimum += if (votes & 1) != 0 {
      -1
    } else if (votes & 2) != 0 {
      0
    } else {
      1
    }
    pixelwise_maximum += if (votes & 4) != 0 {
      1
    } else if (votes & 2) != 0 {
      0
    } else {
      -1
    }
    stability[index] = if votes == 1 << (base + 1) {
      base
    } else {
      unstable += 1
      2
    }
  })
  let valid_fraction = shared_coverage(valid, width * height, min_coverage)
  let mut min_change = valid
  let mut max_change = 0
  let aligned_net = gain[0] - loss[0]
  let mut shared_minimum = aligned_net
  let mut shared_maximum = aligned_net
  let scenarios : Array[ShiftScenario] = []
  for i in 0..<offsets.length() {
    let (dc, dr) = offsets[i]
    let changed = gain[i] + loss[i]
    let net = gain[i] - loss[i]
    min_change = min_change.min(changed)
    max_change = max_change.max(changed)
    shared_minimum = shared_minimum.min(net)
    shared_maximum = shared_maximum.max(net)
    scenarios.push({
      dc,
      dr,
      gain: gain[i],
      loss: loss[i],
      stable: valid - changed,
      different_from_base: differences[i],
    })
  }
  let stress = {
    first_scene: before.scene,
    second_scene: after.scene,
    epsg: before.epsg,
    x: before.x + col0 * before.cell,
    y: before.y - row0 * before.cell,
    width,
    height,
    cell: before.cell,
    threshold,
    qa_screened: screen_qa,
    valid,
    valid_fraction,
    unstable,
    min_change_m2: min_change.to_int64() * 900L,
    max_change_m2: max_change.to_int64() * 900L,
    scenarios,
    stability,
  }
  let bounds = {
    certain_change_m2: certain.to_int64() * 900L,
    possible_change_m2: possible.to_int64() * 900L,
    opposite_direction: opposite,
  }
  let direction = {
    aligned_net,
    shared_minimum,
    shared_maximum,
    pixelwise_minimum,
    pixelwise_maximum,
  }
  (stress, bounds, direction)
}

///|
fn alignment_window(
  before : Chip,
  after : Chip,
) -> CommonWindow raise AuditError {
  let window = common_window(before, after)
  let col0 = window.col0.max(window.dx + 1)
  let row0 = window.row0.max(window.dy + 1)
  let col1 = window.col1.min(window.dx + after.width - 1)
  let row1 = window.row1.min(window.dy + after.height - 1)
  if col1 <= col0 || row1 <= row0 {
    raise Invalid("no common footprint for the one-pixel offsets")
  }
  { ..window, col0, row0, col1, row1, }
}

///|
fn alignment_offsets(include_diagonals : Bool) -> Array[(Int32, Int32)] {
  let offsets = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)]
  if include_diagonals {
    offsets.push((1, 1))
    offsets.push((1, -1))
    offsets.push((-1, 1))
    offsets.push((-1, -1))
  }
  offsets
}

///|
// Reuse the temporary delta array between visits. A visit must consume it immediately.
fn scan_alignment(
  before : Chip,
  after : Chip,
  window : CommonWindow,
  offsets : Array[(Int32, Int32)],
  screen_qa : Bool,
  visit : (Int32, Array[Double]) -> Unit,
) -> Int32 {
  let { dx, dy, col0, row0, col1, row1, } = window
  let width = col1 - col0
  let deltas = Array::make(offsets.length(), 0.0)
  // Cache the second image's NDVI components and QA for the three live scan rows.
  // The one-pixel halo is already proven to fit by alignment_window.
  let after_columns = width + 2
  let scan_start_col = col0 - dx - 1
  let after_rows = Array::makei(3, _ => {
    Array::make(after_columns, (0, 0.0, 1.0))
  })
  let load_after_row = (image_row, slot) => {
    let row_start = image_row * after.width + scan_start_col
    for col in 0..<after_columns {
      after_rows[slot][col] = pixel(after, row_start + col, screen_qa)
    }
  }
  load_after_row(row0 - dy - 1, 0)
  load_after_row(row0 - dy, 1)
  let mut valid = 0
  for row in row0..<row1 {
    let scan_row = row - row0
    load_after_row(row - dy + 1, (scan_row + 2) % 3)
    for col in col0..<col1 {
      let (reason, before_num, before_den) = pixel(
        before,
        row * before.width + col,
        screen_qa,
      )
      if reason != 0 {
        continue
      }
      let mut available = true
      for i in 0..<offsets.length() {
        let (dc, dr) = offsets[i]
        let (reason, after_num, after_den) = after_rows[(scan_row + dr + 1) % 3][col -
          col0 +
          dc +
          1]
        if reason != 0 {
          available = false
          break
        }
        deltas[i] = ndvi_difference(
          before_num, before_den, after_num, after_den,
        )
      }
      if available {
        valid += 1
        visit((row - row0) * width + col - col0, deltas)
      }
    }
  }
  valid
}

///|
#derive(ToJson)
pub(all) struct AlignmentThresholdRow {
  threshold : Double
  bounds : AlignmentChangeBounds
}

///|
#derive(ToJson)
pub(all) struct AlignmentThresholdSweep {
  first_scene : String
  second_scene : String
  epsg : Int32
  x : Int32
  y : Int32
  width : Int32
  height : Int32
  cell : Int32
  offsets : Int32
  qa_screened : Bool
  valid : Int32
  valid_fraction : Double
  rows : Array[AlignmentThresholdRow]
}

///|
/// In one footprint scan, compute the certain, possible and opposing changes
/// for all requested thresholds. The rows retain the caller's order and repeats.
pub fn alignment_threshold_sweep(
  before : Chip,
  after : Chip,
  thresholds : Array[Double],
  include_diagonals~ : Bool = false,
  screen_qa~ : Bool = true,
  min_coverage~ : Double = 0.0,
) -> AlignmentThresholdSweep raise AuditError {
  let (sweep, _) = alignment_threshold_sweep_analysis(
    before, after, thresholds, include_diagonals, screen_qa, min_coverage, false,
  )
  sweep
}

///|
/// Also compute signed net bounds in the same row order as the area sweep.
pub fn alignment_threshold_sweep_with_direction(
  before : Chip,
  after : Chip,
  thresholds : Array[Double],
  include_diagonals~ : Bool = false,
  screen_qa~ : Bool = true,
  min_coverage~ : Double = 0.0,
) -> (AlignmentThresholdSweep, Array[AlignmentDirectionBounds]) raise AuditError {
  alignment_threshold_sweep_analysis(
    before, after, thresholds, include_diagonals, screen_qa, min_coverage, true,
  )
}

///|
fn alignment_threshold_sweep_analysis(
  before : Chip,
  after : Chip,
  thresholds : Array[Double],
  include_diagonals : Bool,
  screen_qa : Bool,
  min_coverage : Double,
  include_direction : Bool,
) -> (AlignmentThresholdSweep, Array[AlignmentDirectionBounds]) raise AuditError {
  let size = thresholds.length()
  if size == 0 {
    raise Invalid("alignment sweep requires at least one threshold")
  }
  for threshold in thresholds {
    validate_threshold(threshold)
  }
  validate_coverage(min_coverage)
  let window = alignment_window(before, after)
  let offsets = alignment_offsets(include_diagonals)
  let ordered = Array::makei(size, i => i)
  ordered.sort_by((a, b) => thresholds[a].compare(thresholds[b]))
  let certain = Array::make(size + 1, 0)
  let possible = Array::make(size + 1, 0)
  let opposite = Array::make(size + 1, 0)
  let offsets_count = offsets.length()
  let signed_bins : Array[Array[Int32]] = if include_direction {
    // One histogram per rigid offset, then one each for pixelwise min and max.
    Array::makei(offsets_count + 2, _ => Array::make(size + 1, 0))
  } else {
    []
  }
  let valid = scan_alignment(before, after, window, offsets, screen_qa, (
    _,
    deltas,
  ) => {
    if include_direction {
      // Signed ranks are monotone in delta and encode all positive thresholds.
      // Bin zero is never read when taking the suffix sums.
      let mut smallest_rank = size
      let mut largest_rank = -size
      let mut weakest = size
      for i, delta in deltas {
        let bin = thresholds_met(thresholds, ordered, delta.abs())
        let sign = if delta < 0.0 { -1 } else { 1 }
        let rank = bin * sign
        signed_bins[i][bin] += sign
        weakest = weakest.min(bin)
        smallest_rank = smallest_rank.min(rank)
        largest_rank = largest_rank.max(rank)
      }
      certain[weakest] += 1
      possible[smallest_rank.abs().max(largest_rank.abs())] += 1
      opposite[largest_rank.min(-smallest_rank).max(0)] += 1
      signed_bins[offsets_count][smallest_rank.abs()] += if smallest_rank < 0 {
        -1
      } else {
        1
      }
      signed_bins[offsets_count + 1][largest_rank.abs()] += if largest_rank < 0 {
        -1
      } else {
        1
      }
      return
    }
    let mut minimum_magnitude = deltas[0].abs()
    let mut smallest_delta = deltas[0]
    let mut largest_delta = deltas[0]
    for delta in deltas {
      minimum_magnitude = minimum_magnitude.min(delta.abs())
      smallest_delta = smallest_delta.min(delta)
      largest_delta = largest_delta.max(delta)
    }
    certain[thresholds_met(thresholds, ordered, minimum_magnitude)] += 1
    possible[thresholds_met(
      thresholds,
      ordered,
      smallest_delta.abs().max(largest_delta.abs()),
    )] += 1
    opposite[thresholds_met(
      thresholds,
      ordered,
      largest_delta.min(-smallest_delta).max(0.0),
    )] += 1
  })
  let width = window.col1 - window.col0
  let height = window.row1 - window.row0
  let valid_fraction = shared_coverage(valid, width * height, min_coverage)
  let lower = accumulate_threshold_bins(ordered, certain)
  let upper = accumulate_threshold_bins(ordered, possible)
  let reversals = accumulate_threshold_bins(ordered, opposite)
  let sweep = {
    first_scene: before.scene,
    second_scene: after.scene,
    epsg: before.epsg,
    x: before.x + window.col0 * before.cell,
    y: before.y - window.row0 * before.cell,
    width,
    height,
    cell: before.cell,
    offsets: offsets_count,
    qa_screened: screen_qa,
    valid,
    valid_fraction,
    rows: Array::makei(size, i => {
      threshold: thresholds[i],
      bounds: {
        certain_change_m2: lower[i].to_int64() * 900L,
        possible_change_m2: upper[i].to_int64() * 900L,
        opposite_direction: reversals[i],
      },
    }),
  }
  let directions = if include_direction {
    let totals = signed_bins.map(bins => {
      accumulate_threshold_bins(ordered, bins)
    })
    Array::makei(size, cut => {
      let aligned_net = totals[0][cut]
      let mut shared_minimum = aligned_net
      let mut shared_maximum = aligned_net
      for offset in 1..<offsets_count {
        let net = totals[offset][cut]
        shared_minimum = shared_minimum.min(net)
        shared_maximum = shared_maximum.max(net)
      }
      {
        aligned_net,
        shared_minimum,
        shared_maximum,
        pixelwise_minimum: totals[offsets_count][cut],
        pixelwise_maximum: totals[offsets_count + 1][cut],
      }
    })
  } else {
    []
  }
  (sweep, directions)
}
