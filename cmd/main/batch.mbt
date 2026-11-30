///|
#derive(FromJson)
priv struct BatchPair {
  id : String
  before : String
  after : String
}

///|
fn sweep_json(
  before : @audit.Chip,
  after : @audit.Chip,
  cuts : Array[Double],
  include_diagonals : Bool,
  screen_qa : Bool,
  min_coverage : Double,
) -> Json raise @audit.AuditError {
  let (result, directions) = @audit.alignment_threshold_sweep_with_direction(
    before,
    after,
    cuts,
    include_diagonals~,
    screen_qa~,
    min_coverage~,
  )
  let response = Json(result)
  if response is Object(fields) && fields.get("rows") is Some(Array(rows)) {
    for i, row in rows {
      if row is Object(values) {
        values["directional_net"] = Json(directions[i])
      }
    }
  }
  response
}

///|
fn run_batch(args : Array[String], start : Int32) -> Unit {
  try {
    if args.length() != start + 3 {
      fail("usage: --batch <pairs.json> <comma-separated thresholds>")
    }
    let cuts = parse_thresholds(args[start + 2])
    if cuts.is_empty() || cuts.any(cut => !(cut > 0.0 && cut <= 2.0)) {
      fail("NDVI thresholds must be finite and in (0, 2]")
    }
    let requests : Array[Json] = @json.from_json(
      @json.parse(read_utf8(args[start + 1]), reject_duplicate_keys=true),
    )
    if requests.is_empty() {
      fail("batch requires at least one pair")
    }
    let ids : Map[String, Bool] = Map([])
    let rows : Array[Json] = []
    let mut succeeded = 0
    for i, request in requests {
      let id = if request is Object(fields) &&
        fields.get("id") is Some(String(id)) {
        id
      } else {
        "row " + (i + 1).to_string()
      }
      let row = try {
        let pair : BatchPair = @json.from_json(request)
        if pair.id.trim().is_empty() {
          fail("pair id must not be empty")
        }
        if ids.contains(pair.id) {
          fail("duplicate pair id: " + pair.id)
        }
        ids[pair.id] = true
        let result = sweep_json(
          load_chip(pair.before),
          load_chip(pair.after),
          cuts,
          true,
          true,
          0.0,
        )
        succeeded += 1
        Json::object({ "index": Json(i + 1), "id": Json(id), "result": result })
      } catch {
        err =>
          Json::object({
            "index": Json(i + 1),
            "id": Json(id),
            "error": Json(err.to_string()),
          })
      }
      rows.push(row)
    }
    let failed = rows.length() - succeeded
    println(
      Json::object({
        "succeeded": Json(succeeded),
        "failed": Json(failed),
        "rows": Json(rows),
      }).stringify(),
    )
    if failed > 0 {
      @env.exit(1)
    }
  } catch {
    err => {
      println("INPUT ERROR: " + err.to_string())
      @env.exit(2)
    }
  }
}
