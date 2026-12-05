///|
#derive(ToJson)
pub(all) struct RegionStats {
  regions : Int32
  pixels : Int32
  isolated_pixels : Int32
  discarded_regions : Int32
  discarded_pixels : Int32
  water_excluded_pixels : Int32
  largest_pixels : Int32
  largest_area_m2 : Int64
}

///|
#derive(ToJson)
pub(all) struct ChangeRegions {
  connectivity : Int32
  min_pixels : Int32
  land_only : Bool
  gain : RegionStats
  loss : RegionStats
}

///|
/// Count contiguous gain and loss patches separately. Stable and masked cells never join patches.
pub fn change_regions(
  audit : Audit,
  connectivity~ : Int32 = 4,
  min_pixels~ : Int32 = 1,
  land_only~ : Bool = false,
  min_coverage~ : Double = 0.0,
) -> ChangeRegions raise AuditError {
  if connectivity != 4 && connectivity != 8 {
    raise Invalid("region connectivity must be 4 or 8")
  }
  if min_pixels < 1 {
    raise Invalid("minimum region size must be at least one pixel")
  }
  if audit.cell != 30 {
    raise Invalid("region area requires 30 m pixels")
  }
  validate_coverage(min_coverage)
  let size = complete_class_grid(audit)
  if land_only && audit.water_code.length() != size {
    raise Invalid("land-only regions require complete water flags")
  }
  let wet = Array::make(4, 0)
  let seen = Array::make(size, false)
  let totals = Array::make(4, 0)
  let regions = Array::make(4, 0)
  let isolated = Array::make(4, 0)
  let small_regions = Array::make(4, 0)
  let small_pixels = Array::make(4, 0)
  let largest = Array::make(4, 0)
  let width = audit.width
  let halo = if connectivity == 8 { 1 } else { 0 }
  let adjacent_rows = [-1, 1]
  let runs : Array[(Int32, Int32, Int32)] = []
  let available = (index, code) => {
    !seen[index] &&
    audit.classes[index] == code &&
    (!land_only || audit.water_code[index] == 0)
  }
  // A frontier entry is one maximal horizontal run. Claim its pixels at
  // discovery so two adjacent runs cannot enqueue or count it twice.
  let push_run = (row, seed, code) => {
    let start = row * width
    let mut left = seed
    let mut right = seed
    while left > 0 && available(start + left - 1, code) {
      left -= 1
    }
    while right + 1 < width && available(start + right + 1, code) {
      right += 1
    }
    for col in left..<=right {
      seen[start + col] = true
    }
    runs.push((row, left, right))
    right + 1
  }
  for i in 0..<size {
    let code = audit.classes[i]
    let slot = class_slot(code)
    totals[slot] += 1
    if land_only {
      let water = audit.water_code[i]
      if (code == -2 && water != -1) || (code != -2 && (water < 0 || water > 3)) {
        raise Invalid("water flags disagree with the classification grid")
      }
      if water > 0 {
        wet[slot] += 1
        continue
      }
    }
    if seen[i] || (code != 1 && code != -1) {
      continue
    }
    let mut pixels = 0
    ignore(push_run(i / width, i % width, code))
    while runs.pop() is Some((row, left, right)) {
      pixels += right - left + 1
      for step in adjacent_rows {
        let neighbor = row + step
        if neighbor < 0 || neighbor >= audit.height {
          continue
        }
        let start = neighbor * width
        let hi = (right + halo).min(width - 1)
        let mut col = (left - halo).max(0)
        while col <= hi {
          if available(start + col, code) {
            col = push_run(neighbor, col, code)
          } else {
            col += 1
          }
        }
      }
    }
    if pixels < min_pixels {
      small_regions[slot] += 1
      small_pixels[slot] += pixels
      continue
    }
    regions[slot] += 1
    if pixels == 1 {
      isolated[slot] += 1
    }
    if pixels > largest[slot] {
      largest[slot] = pixels
    }
  }
  check_class_totals(audit, size, totals)
  if land_only &&
    [
      audit.both_nonwater_loss,
      audit.both_nonwater_gain,
      audit.both_nonwater_valid,
    ] !=
    [
      totals[1] - wet[1],
      totals[3] - wet[3],
      audit.valid - wet[1] - wet[2] - wet[3],
    ] {
    raise Invalid("water flags disagree with land-only counts")
  }
  if min_coverage > 0.0 {
    let count = if land_only { audit.both_nonwater_valid } else { audit.valid }
    ignore(shared_coverage(count, size, min_coverage))
  }
  let stats = slot => {
    regions: regions[slot],
    pixels: totals[slot] - small_pixels[slot] - wet[slot],
    isolated_pixels: isolated[slot],
    discarded_regions: small_regions[slot],
    discarded_pixels: small_pixels[slot],
    water_excluded_pixels: wet[slot],
    largest_pixels: largest[slot],
    largest_area_m2: largest[slot].to_int64() * 900L,
  }
  { connectivity, min_pixels, land_only, gain: stats(3), loss: stats(1), }
}
