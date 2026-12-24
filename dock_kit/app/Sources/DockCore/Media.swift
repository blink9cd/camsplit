import Foundation

/// The manifest's `media`, top-level or an action's own, as the status document carries it:
/// where a run's record names the image the run started from and the one it left.
public struct MediaSpec: Decodable, Sendable, Equatable {
  /// Dotted paths from the record's top.
  public let before: String
  public let after: String
  /// The caption over each image.
  public let beforeLabel: String
  public let afterLabel: String
  /// The caption of the one image shown when the record names the same file on both sides,
  /// or nil to show both.
  public let unchangedLabel: String?

  enum CodingKeys: String, CodingKey {
    case before, after
    case beforeLabel = "before_label"
    case afterLabel = "after_label"
    case unchangedLabel = "unchanged_label"
  }
}

/// What a run's record holds for one side of its media.
public enum MediaSide: Equatable, Sendable {
  /// `null`: the item had no cover on this side.
  case noCover
  /// A file, relative to the record's own folder (``RunDetail/recordDir``), which its
  /// path cannot leave by its text; the reader still checks its links.
  case file(String)
  /// Anything else: another type, or a path that could leave that folder.
  case unreadable

  /// The side *value* holds.
  init(_ value: JSONValue) {
    switch value {
    case .null: self = .noCover
    case .string(let file) where RecordPath.resolve(item: "/", record: file) != nil:
      self = .file(file)
    default: self = .unreadable
    }
  }

  /// The file's path under *recordDir*, or nil when this side names none.
  public func path(in recordDir: String) -> String? {
    guard case .file(let file) = self else { return nil }
    return RecordPath.resolve(item: recordDir, record: file)
  }
}

/// A run's before and after, as its record names them: nil for a side it does not record.
public struct MediaPaths: Equatable, Sendable {
  public let before: MediaSide?
  public let after: MediaSide?
  /// The caption of the one image both sides name, where the manifest gives one: the run
  /// left the picture as it was. Nil for a run that changed it.
  public private(set) var unchangedLabel: String?

  /// The sides *record* names at *spec*'s paths; nil when it names neither, as an older
  /// run's record does, or when there is no record or no *spec*.
  public static func extract(from record: JSONValue?, spec: MediaSpec?) -> MediaPaths? {
    guard let record, let spec else { return nil }
    let before = record.value(at: spec.before).map(MediaSide.init)
    let after = record.value(at: spec.after).map(MediaSide.init)
    guard before != nil || after != nil else { return nil }
    var paths = MediaPaths(before: before, after: after)
    if case .file? = after, before == after { paths.unchangedLabel = spec.unchangedLabel }
    return paths
  }
}

/// What the cover panel of a finished row shows.
public enum CoverPanelMode: Equatable, Sendable {
  /// The item's current cover beside its pending *pictures*, after the run's own *before*
  /// when its record names that side: the run changed the cover and left a picture too.
  case strip(before: MediaSide?, pictures: [ShownFile])
  /// The run's before and after, side by side.
  case pair(MediaPaths)
  /// The one picture the run left as it was, under its *label*.
  case unchanged(MediaSide, label: String)
  /// The item's current cover alone.
  case current
  /// No panel.
  case none

  /// The first that holds: *pictures* with a file (``Pictures/strip(shown:item:exists:)``),
  /// the run's recorded *media*, and the current cover where *cover* asks for it on
  /// finished rows.
  public static func finished(
    pictures: [ShownFile]?, media: MediaPaths?, cover: CoverSpec?
  ) -> CoverPanelMode {
    if let pictures, !pictures.isEmpty {
      // An unchanged picture is the current cover, which the strip already shows.
      let before = media?.unchangedLabel == nil ? media?.before : nil
      return .strip(before: before, pictures: pictures)
    }
    if let label = media?.unchangedLabel, let side = media?.after {
      return .unchanged(side, label: label)
    }
    if let media { return .pair(media) }
    return cover?.showOnFinished == true ? .current : .none
  }
}
