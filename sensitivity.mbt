///|
#derive(ToJson)
pub(all) struct ChangeCounts {
  gain : Int32
  loss : Int32
  stable : Int32
  valid : Int32
  excluded : Int32
}

///|
#derive(ToJson)
pub(all) struct ThresholdCounts {
  threshold : Double
  counts : ChangeCounts
}

///|
#derive(ToJson)
pub(all) struct Sensitivity {
  rows : Array[ThresholdCounts]
  gain_relative_range : Double
  loss_relative_range : Double
  sensitive : Bool
  conclusion : String
}

///|
/// Relative range is (maximum - minimum) / maximum. All-zero counts give zero.
fn relative_range(values : Array[Int32]) -> Double {
  let mut lowest = values[0]
  let mut highest = values[0]
  for value in values {
    lowest = if value < lowest { value } else { lowest }
    highest = if value > highest { value } else { highest }
  }
  if highest == 0 {
    0.0
  } else {
    (highest - lowest).to_double() / highest.to_double()
  }
}

///|
/// Compare the same source pair at every threshold under the same QA policy.
pub fn sensitivity(
  before : Chip,
  after : Chip,
  thresholds : Array[Double],
  screen_qa~ : Bool = true,
  min_coverage~ : Double = 0.0,
) -> Sensitivity raise AuditError {
  if thresholds.is_empty() {
    raise Invalid("threshold sweep requires at least one threshold")
  }
  for threshold in thresholds {
    validate_threshold(threshold)
  }
  validate_coverage(min_coverage)
  let window = common_window(before, after)
  let rows = count_thresholds(before, after, window, thresholds, screen_qa)
  let counts = rows[0].counts
  ignore(
    shared_coverage(counts.valid, counts.valid + counts.excluded, min_coverage),
  )
  let gain_relative_range = relative_range(rows.map(row => row.counts.gain))
  let loss_relative_range = relative_range(rows.map(row => row.counts.loss))
  let sensitive = gain_relative_range > 0.5 || loss_relative_range > 0.5
  {
    rows,
    gain_relative_range,
    loss_relative_range,
    sensitive,
    conclusion: if sensitive {
      "阈值敏感，须报告各档结果"
    } else {
      "在本次阈值集合内稳健"
    },
  }
}

///|
// Count-only comparisons can represent an empty window after screening.
fn count_thresholds(
  before : Chip,
  after : Chip,
  window : CommonWindow,
  thresholds : Array[Double],
  screen_qa : Bool,
) -> Array[ThresholdCounts] {
  let { dx, dy, col0, row0, col1, row1, } = window
  let (cuts, ranks) = unique_thresholds(thresholds)
  let size = cuts.length()
  let gain_bins = Array::make(size + 1, 0)
  let loss_bins = Array::make(size + 1, 0)
  let mut valid = 0
  for row in row0..<row1 {
    for col in col0..<col1 {
      let (reason_a, before_num, before_den) = pixel(
        before,
        row * before.width + col,
        screen_qa,
      )
      let (reason_b, after_num, after_den) = pixel(
        after,
        (row - dy) * after.width + col - dx,
        screen_qa,
      )
      if reason_a != 0 || reason_b != 0 {
        continue
      }
      valid += 1
      let delta = ndvi_difference(before_num, before_den, after_num, after_den)
      let magnitude = if delta < 0.0 { -delta } else { delta }
      let lo = thresholds_met(cuts, magnitude)
      if lo > 0 {
        if delta > 0.0 {
          gain_bins[lo] += 1
        } else {
          loss_bins[lo] += 1
        }
      }
    }
  }
  let gains = accumulate_threshold_bins(gain_bins)
  let losses = accumulate_threshold_bins(loss_bins)
  let overlap = (row1 - row0) * (col1 - col0)
  Array::makei(thresholds.length(), i => {
    let gain = gains[ranks[i]]
    let loss = losses[ranks[i]]
    {
      threshold: thresholds[i],
      counts: {
        gain,
        loss,
        stable: valid - gain - loss,
        valid,
        excluded: overlap - valid,
      },
    }
  })
}

///|
fn unique_thresholds(
  thresholds : Array[Double],
) -> (Array[Double], Array[Int32]) {
  let ordered = Array::makei(thresholds.length(), i => i)
  ordered.sort_by((a, b) => thresholds[a].compare(thresholds[b]))
  let cuts = []
  let ranks = Array::make(thresholds.length(), 0)
  for i in ordered {
    let cut = thresholds[i]
    let count = cuts.length()
    if count == 0 || cuts[count - 1] != cut {
      cuts.push(cut)
    }
    ranks[i] = cuts.length() - 1
  }
  (cuts, ranks)
}

///|
fn thresholds_met(cuts : Array[Double], magnitude : Double) -> Int32 {
  let mut lo = 0
  let mut hi = cuts.length()
  while lo < hi {
    let mid = lo + (hi - lo) / 2
    if cuts[mid] <= magnitude {
      lo = mid + 1
    } else {
      hi = mid
    }
  }
  lo
}

///|
// Sum the bins above each distinct threshold in ascending threshold order.
fn accumulate_threshold_bins(bins : Array[Int32]) -> Array[Int32] {
  let size = bins.length() - 1
  let result = Array::make(size, 0)
  let mut count = 0
  for offset in 0..<size {
    let i = size - offset - 1
    count += bins[i + 1]
    result[i] = count
  }
  result
}
