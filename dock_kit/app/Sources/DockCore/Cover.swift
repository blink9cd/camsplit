import Foundation

/// The manifest's `app.cover`, as the status document carries it: the file names an item's
/// cover may have, in the order they are tried, whether the tracks' embedded pictures are
/// tried after them, and where else a cover shows.
public struct CoverSpec: Decodable, Sendable, Equatable {
  /// The largest cover file read; a larger one is not shown.
  public static let maxBytes = 20 * 1024 * 1024
  /// Plain file names, first listed wins.
  public let files: [String]
  /// Whether the tracks' embedded pictures are tried when no file matches.
  public let embedded: Bool
  /// Whether each Done row shows its item's cover.
  public let rowThumbnail: Bool
  /// Whether a finished row's pane shows the current cover when it has nothing else to show.
  public let showOnFinished: Bool
  /// Whether a cover's caption says how far from square it is.
  public let showSquareness: Bool

  enum CodingKeys: String, CodingKey {
    case files, embedded
    case rowThumbnail = "row_thumbnail"
    case showOnFinished = "show_on_finished"
    case showSquareness = "show_squareness"
  }

  /// Each flag is off when the status leaves it out, as it does unless a manifest sets it.
  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    files = try keyed.decode([String].self, forKey: .files)
    embedded = try keyed.decode(Bool.self, forKey: .embedded)
    rowThumbnail = try keyed.decodeIfPresent(Bool.self, forKey: .rowThumbnail) ?? false
    showOnFinished = try keyed.decodeIfPresent(Bool.self, forKey: .showOnFinished) ?? false
    showSquareness = try keyed.decodeIfPresent(Bool.self, forKey: .showSquareness) ?? false
  }

  /// Whether a picture of *byteCount* bytes is shown: something, and no more than
  /// ``maxBytes``. The reader reads one byte past the cap, so a larger file shows here.
  public static func admits(byteCount: Int) -> Bool {
    byteCount > 0 && byteCount <= maxBytes
  }

  /// The longest side, in pixels, a cover is decoded to. The pane shows it at 64 points,
  /// which a Retina screen draws at 128 pixels; twice that leaves room for a sharper
  /// screen. A small file may declare an enormous picture (a decompression bomb), so the
  /// decoder is never asked for more than this, whatever the file says.
  public static let maxPixelSize = 256

  /// The most pixels a cover may declare (width times height) and still be decoded. The
  /// thumbnail cap (``maxPixelSize``) bounds the picture kept, but a decoder may still
  /// expand the whole source raster to make it (PNG does), so a small file declaring an
  /// enormous raster is refused from its header first. 100 megapixels is a 10,000-pixel
  /// square: far above any real album cover (store artwork is 3,000 pixels square, and
  /// a 600 dpi scan of a 12-inch sleeve is under 7,500), yet a bound on what one decode
  /// may cost.
  public static let maxSourcePixels = 100_000_000

  /// Whether a cover declaring *width* by *height* pixels may be decoded: both declared,
  /// both above 0, and their product no more than ``maxSourcePixels``. A picture whose
  /// size its header does not give is refused, since nothing then bounds its decode.
  public static func admitsSource(width: Int?, height: Int?) -> Bool {
    guard let width, let height, width > 0, height > 0 else { return false }
    let (pixels, overflow) = width.multipliedReportingOverflow(by: height)
    return !overflow && pixels <= maxSourcePixels
  }

  /// The largest track file whose embedded picture is read. AVFoundation reads the track
  /// itself, and loads the whole picture before its size can be checked, so a track past
  /// this is never handed to it, which bounds what such a load can cost. An uncompressed
  /// 24-bit, 192 kHz stereo track runs about 1.15 GB an hour, so one of 50 minutes stays
  /// under; a longer one simply shows the app icon.
  public static let maxTrackBytes = 1024 * 1024 * 1024

  /// Whether a track of *byteCount* bytes may be handed to AVFoundation: something, and no
  /// more than ``maxTrackBytes``.
  public static func admitsTrack(byteCount: Int) -> Bool {
    byteCount > 0 && byteCount <= maxTrackBytes
  }
}

/// Picks an item's cover file from the names in its folder.
public enum CoverChoice {
  /// The first of spec.files present in *names*, compared without regard to case, returned
  /// as *names* spells it so it opens on a case-sensitive volume; nil when none is. A name
  /// holding "/" never matches, so a cover can never be a file outside the item's folder.
  public static func file(in names: [String], spec: CoverSpec) -> String? {
    let plain = names.filter { !$0.contains("/") }
    for wanted in spec.files where !wanted.contains("/") {
      let key = wanted.lowercased()
      if let found = plain.first(where: { $0.lowercased() == key }) { return found }
    }
    return nil
  }

  /// The files whose embedded pictures are tried, in order, for a missing cover: each row's
  /// name joined to *item*, by the rules a record path follows, so none can leave the item.
  /// A row whose name could not be read, or could leave the item, is passed over.
  public static func embeddedTracks(item: String, rows: [TrackRow]) -> [String] {
    rows.map(\.name).filter { $0 != TrackRecord.unavailable }
      .compactMap { RecordPath.resolve(item: item, record: $0) }
  }
}
