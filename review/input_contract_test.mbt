///|
fn boundary_chip(width : Int32, height : Int32) -> @lib.Chip {
  let size = width * height
  {
    scene: "input-contract",
    date: "2024-06-01",
    epsg: 32650,
    x: 300000,
    y: 3500000,
    width,
    height,
    cell: 30,
    red: Array::make(size, 20000),
    nir: Array::make(size, 20000),
    qa: Array::make(size, 0),
    saturation: Array::make(size, 0),
  }
}

///|
fn reject_pair(
  before : @lib.Chip,
  after : @lib.Chip,
  expected : String,
) -> Unit raise {
  let reason = try {
    ignore(@lib.compare(before, after, 0.15))
    ""
  } catch {
    @lib.Invalid(detail) => detail
  }
  assert_true(reason.contains(expected))
}

///|
fn one_cell_json() -> String {
  let raw =
    #|{"scene":"one","date":"2024-06-01","epsg":32650,"x":300000,"y":3500000,"width":1,"height":1,"cell":30,"red":[20000],"nir":[20000],"qa":[0],"saturation":[0]}
  raw
}

///|
fn rejects_chip_json(raw : String) -> Bool {
  try {
    ignore(@lib.parse_chip(raw))
    false
  } catch {
    _ => true
  }
}

///|
test "analysis rejects empty and whitespace-only scene identifiers" {
  let chip = boundary_chip(1, 1)
  for scene in ["", " \t "] {
    reject_pair({ ..chip, scene, }, chip, "scene")
  }
}

///|
test "analysis requires real Gregorian dates and accepts a leap day" {
  let chip = boundary_chip(1, 1)
  for
    date in [
      "2024-02-30", "2023-02-29", "1900-02-29", "2024-13-01", "2024-02-00",
    ] {
    reject_pair(chip, { ..chip, date, }, "date")
  }
  let report = @lib.compare({ ..chip, date: "2000-02-29", }, chip, 0.15)
  assert_eq(report.first_date, "2000-02-29")
}

///|
test "input preserves all four bands when decoding one cell" {
  let row = @lib.parse_chip(one_cell_json())
  assert_eq(
    (row.scene, row.date, row.width, row.height),
    ("one", "2024-06-01", 1, 1),
  )
  assert_eq([row.red, row.nir, row.qa, row.saturation], [
    [20000],
    [20000],
    [0],
    [0],
  ])
}

///|
test "input rejects a missing red band" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(old="\"red\":[20000],", new=""),
    ),
  )
}

///|
test "input rejects missing near infrared despite a present red band" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(old="\"nir\":[20000],", new=""),
    ),
  )
}

///|
test "input refuses to infer a missing quality mask" {
  assert_true(
    rejects_chip_json(one_cell_json().replace_all(old="\"qa\":[0],", new="")),
  )
}

///|
test "input refuses a missing saturation mask" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(old=",\"saturation\":[0]", new=""),
    ),
  )
}

///|
test "input will not infer a missing coordinate system" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(old="\"epsg\":32650,", new=""),
    ),
  )
}

///|
test "input rejects null where an integer coordinate is expected" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(old="\"x\":300000", new="\"x\":null"),
    ),
  )
}

///|
test "input rejects a fractional digital number" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(
        old="\"nir\":[20000]",
        new="\"nir\":[20000.25]",
      ),
    ),
  )
}

///|
test "input rejects a numeric string in place of a band sample" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(old="\"qa\":[0]", new="\"qa\":[\"0\"]"),
    ),
  )
}

///|
test "input rejects a duplicate CRS before interpreting any dimensions" {
  assert_true(
    rejects_chip_json(
      one_cell_json().replace_all(
        old="\"epsg\":32650",
        new="\"epsg\":32650,\"epsg\":32750",
      ),
    ),
  )
}

///|
test "input rejects a JSON array even if it contains one valid chip" {
  assert_true(rejects_chip_json("[" + one_cell_json() + "]"))
}

///|
test "input rejects trailing second JSON records" {
  assert_true(rejects_chip_json(one_cell_json() + one_cell_json()))
}

///|
test "input accepts whitespace around a complete chip object" {
  assert_eq(@lib.parse_chip("\t\r\n " + one_cell_json() + "\n").epsg, 32650)
}

///|
test "input rejects a zero-column raster before reading sample values" {
  let chip = boundary_chip(1, 1)
  reject_pair(
    { ..chip, width: 0, red: [], nir: [], qa: [], saturation: [], },
    chip,
    "north-up",
  )
}

///|
test "input rejects a negative height before allocating a result grid" {
  let chip = boundary_chip(1, 1)
  reject_pair(chip, { ..chip, height: -1, }, "north-up")
}

///|
test "input accepts the declared maximum width with one row" {
  let chip = boundary_chip(2048, 1)
  let audit = @lib.compare(chip, chip, 0.15, pixel_grids=false)
  assert_eq((audit.width, audit.stable), (2048, 2048))
}

///|
test "input rejects width one pixel over the declared limit" {
  let chip = boundary_chip(1, 1)
  reject_pair(chip, boundary_chip(2049, 1), "2048")
}

///|
test "input rejects a malformed tall grid even with a width of one" {
  let chip = boundary_chip(1, 1)
  reject_pair(boundary_chip(1, 2049), chip, "2048")
}

///|
test "input diagnoses a truncated after-date saturation band" {
  let chip = boundary_chip(2, 1)
  reject_pair(chip, { ..chip, saturation: [0], }, "bands must match")
}

///|
test "input diagnoses an overlong before-date QA band" {
  let chip = boundary_chip(1, 1)
  reject_pair({ ..chip, qa: [0, 0], }, chip, "bands must match")
}

///|
test "input refuses signed samples in a QA bit mask" {
  let chip = boundary_chip(1, 1)
  reject_pair(chip, { ..chip, qa: [-1], }, "UInt16")
}

///|
test "input refuses the value above the unsigned digital-number limit" {
  let chip = boundary_chip(1, 1)
  reject_pair(chip, { ..chip, nir: [65536], }, "UInt16")
}

///|
test "input treats maximum unsigned reflectance as unusable rather than overflow" {
  let a = boundary_chip(2, 1)
  let result = @lib.compare(a, { ..a, nir: [65535, 20000], }, 0.15)
  assert_eq((result.after_reason, result.valid), ([6, 0], 1))
}

///|
test "input distinguishes valid southern UTM from a mismatched hemisphere" {
  let north = boundary_chip(1, 1)
  let south = { ..north, epsg: 32750, }
  assert_eq(@lib.compare(south, south, 0.15).epsg, 32750)
  reject_pair(north, south, "CRS mismatch")
}

///|
test "input rejects EPSG codes with zone zero" {
  let chip = boundary_chip(1, 1)
  reject_pair(chip, { ..chip, epsg: 32600, }, "WGS84 UTM")
}

///|
test "input rejects a UTM zone outside the upper boundary" {
  let chip = boundary_chip(1, 1)
  reject_pair(chip, { ..chip, epsg: 32761, }, "WGS84 UTM")
}

///|
test "input refuses a resampling-sensitive 15 metre source grid" {
  let chip = boundary_chip(2, 2)
  reject_pair(chip, { ..chip, cell: 15, }, "30 m WGS84 UTM")
}

///|
test "input diagnoses a northward half-pixel mismatch" {
  let chip = boundary_chip(2, 2)
  reject_pair(chip, { ..chip, y: chip.y + 15, }, "south -15 m")
}

///|
test "input distinguishes edge contact from a one-pixel intersection" {
  let chip = boundary_chip(2, 2)
  let adjacent = { ..chip, x: chip.x + 60, }
  reject_pair(chip, adjacent, "do not overlap")
  let diagonal = { ..chip, x: chip.x + 30, y: chip.y - 30, }
  assert_eq(@lib.compare(chip, diagonal, 0.15).overlap, 1)
}

///|
test "input crops unequal dimensions without comparing padded pixels" {
  let narrow = boundary_chip(1, 3)
  let wide = boundary_chip(3, 2)
  let result = @lib.compare(narrow, wide, 0.15)
  assert_eq(
    (result.width, result.height, result.overlap, result.valid),
    (1, 2, 2, 2),
  )
}
