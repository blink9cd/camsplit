import Foundation

/// One of an action's `pictures`, as the status document carries it: an image the pane
/// shows beside the item's current cover on the declaring action's finished rows, with
/// *action*'s button under it.
public struct PictureInfo: Decodable, Sendable, Equatable {
  /// The caption over the picture.
  public let label: String
  /// Paths relative to the item, tried in order; the first that exists is shown.
  public let files: [String]
  /// The action whose button sits under the picture.
  public let action: String
}

/// A shown picture and the file of it the strip reads.
public struct ShownFile: Sendable, Equatable {
  public let info: PictureInfo
  /// The picture's first existing file, inside the item.
  public let path: String

  public init(info: PictureInfo, path: String) {
    self.info = info
    self.path = path
  }
}

/// Which pictures a row shows, which file each shows, and the size line under it. Reading
/// the files is the live layer's; everything it decides from them is here.
public enum Pictures {
  /// A thousand: bytes in a kilobyte, and kilobytes in a megabyte, as the Finder counts.
  static let thousand = 1000
  /// The bytes from which a size reads in megabytes.
  static let megabyte = thousand * thousand
  /// The size line of a picture whose pixels or bytes are not known.
  public static let unreadable = "unreadable"
  /// The longer side, in pixels, a picture is decoded to at most: twice the strip's 160
  /// points, for a Retina screen. The cover beside a running run keeps its own cap.
  public static let maxPixelSize = 512

  /// The actions drawn under pictures on any row (every PictureInfo.action in *actions*).
  /// The fixed row leaves them out (``RunDetail/buttons``).
  public static func pictured(_ actions: [ActionInfo]) -> Set<String> {
    Set(actions.flatMap { $0.pictures.map(\.action) })
  }

  /// The pictures a finished row shows: the declaring action's pictures whose action is in
  /// *offered* (by name), in order. A picture shows only while its action is offered, which
  /// needs the row to be its item's newest, so an old row never shows a used picture.
  public static func shown(for detail: RunDetail) -> [PictureInfo] {
    let offered = Set(detail.offered.map(\.name))
    let declaring = detail.actions.first { $0.name == detail.row.action }
    return declaring?.pictures.filter { offered.contains($0.action) } ?? []
  }

  /// The job id of *item*'s newest finished job, the first the history lists, or nil.
  public static func newestFinished(item: String, in status: StatusDocument) -> String? {
    status.history.first { $0.item == item }?.jobID
  }

  /// The items whose newest finished job differs between *previous* and *current*: a job
  /// of each finished between the two reads, so its cover and pictures may have changed.
  /// None on the first read, when nothing was cached yet.
  public static func finishedItems(previous: StatusDocument?, current: StatusDocument) -> Set<
    String
  > {
    guard let previous else { return [] }
    let before = newestFinishedJobs(previous)
    let after = newestFinishedJobs(current)
    return Set(before.keys).union(after.keys).filter { before[$0] != after[$0] }
  }

  /// Each item's newest finished job id in *status*.
  static func newestFinishedJobs(_ status: StatusDocument) -> [String: String] {
    // The history lists newest first, so the first job of each item is kept.
    Dictionary(status.history.map { ($0.item, $0.jobID) }) { first, _ in first }
  }

  /// The first of *picture.files* that *exists* says is there, resolved inside *item* by
  /// RecordPath.resolve; nil when none. A path that could leave the item is never asked.
  public static func file(
    _ picture: PictureInfo, item: String, exists: (String) -> Bool
  ) -> String? {
    let paths = picture.files.compactMap { RecordPath.resolve(item: item, record: $0) }
    return paths.first(where: exists)
  }

  /// The strip's pictures: each of *shown* one of whose files *exists* says is there,
  /// with that file (``file(_:item:exists:)``), in order; nil when none is, since the strip
  /// is not drawn then.
  public static func strip(
    shown: [PictureInfo], item: String, exists: (String) -> Bool
  ) -> [ShownFile]? {
    let found = shown.compactMap { info in
      file(info, item: item, exists: exists).map { ShownFile(info: info, path: $0) }
    }
    return found.isEmpty ? nil : found
  }

  /// "1400 × 1400 · 412 KB": pixels from the header and bytes, KB below 1 MB (rounded),
  /// MB with one decimal at or above; "unreadable" when either is unknown. With
  /// *showSquareness*, ``squareness(width:height:)`` follows: "… · 1% off square".
  public static func caption(
    width: Int?, height: Int?, bytes: Int?, showSquareness: Bool = false
  ) -> String {
    guard let width, let height, let bytes else { return unreadable }
    let caption = "\(width) × \(height) · \(size(bytes))"
    return showSquareness
      ? "\(caption) · \(squareness(width: width, height: height))" : caption
  }

  /// How much longer one side is than the other, in whole percent of the shorter, a half
  /// rounded up: "square", "<1% off square" when that percent rounds to none, or "1% off
  /// square"; "unreadable" for a side not above 0.
  public static func squareness(width: Int, height: Int) -> String {
    let short = min(width, height)
    let long = max(width, height)
    guard short > 0 else { return unreadable }
    guard long > short else { return "square" }
    // Multiplied before it is divided, so an exact half stays exact; kept a Double, since
    // the percent of a side near Int.max is past any Int.
    let percent = (Double(long - short) * 100 / Double(short)).rounded()
    return percent < 1 ? "<1% off square" : String(format: "%.0f%% off square", percent)
  }

  /// *bytes* as the caption gives it: whole kilobytes, rounded, below a megabyte, and
  /// megabytes with one decimal from there.
  static func size(_ bytes: Int) -> String {
    guard bytes >= megabyte else { return "\((bytes + thousand / 2) / thousand) KB" }
    return String(format: "%.1f MB", Double(bytes) / Double(megabyte))
  }
}
