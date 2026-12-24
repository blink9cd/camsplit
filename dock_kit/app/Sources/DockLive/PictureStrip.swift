// The picture strip above a finished row's track table: the item's current cover, then
// each picture the row shows, with its action's button under it; or the images the run
// started from and left; or the current cover alone.
//
// Excluded from coverage as a real-host seam: a SwiftUI view over what the model read.
// Which pictures show, which file each shows, the caption under each, and every button's
// title, state and reason are DockCore's (`CoverPanelMode`, `Pictures`, `PaneButton`).
import AppKit
import DockCore
import SwiftUI

/// One tile of the strip: a picture under its label, or what stands in its place.
struct StripTile {
  /// The caption over the item's own cover.
  static let currentLabel = "Current"
  /// What stands in for a cover when there is none.
  static let noCover = "No cover"
  /// What stands in for a side of the run's images that its record does not name.
  static let notRecorded = "Not recorded"

  /// The caption over the picture.
  let label: String
  /// The picture, or nil when there is none or it could not be read.
  let image: NSImage?
  /// The words in the picture's place, or "" for a picture and for one that could not be
  /// read, which its caption says.
  var standIn = ""
  /// The size line under the picture, ``Pictures/unreadable`` when it was not read; nil
  /// when there is no picture to describe.
  let caption: String?
  /// The declared picture whose action's button sits under the tile, or nil.
  var info: PictureInfo?

  /// The tile as VoiceOver reads it.
  var spoken: String {
    let said = [standIn, caption ?? ""].filter { !$0.isEmpty }
    return "\(label): \(said.joined(separator: ", "))"
  }

  /// The item's *cover* as it is now, or `No cover` for nil.
  static func current(_ cover: CoverLoader.Cover?, showSquareness: Bool) -> StripTile {
    guard let cover else {
      return StripTile(label: currentLabel, image: nil, standIn: noCover, caption: nil)
    }
    let caption = Pictures.caption(
      width: cover.width, height: cover.height, bytes: cover.bytes,
      showSquareness: showSquareness)
    return StripTile(label: currentLabel, image: cover.image, caption: caption)
  }

  /// The *picture* that *info* declares, nil when its file could not be read.
  static func picture(
    _ info: PictureInfo, _ picture: LoadedPicture?, showSquareness: Bool
  ) -> StripTile {
    StripTile(
      label: info.label, image: picture?.image,
      caption: caption(picture, showSquareness: showSquareness), info: info)
  }

  /// One *side* of the images a run's record names, read by *pictures* from *recordDir*,
  /// under *label*.
  /// A side recorded as having no cover, one whose file is refused or missing, and one the
  /// record does not name (nil) each read differently.
  static func media(
    _ side: MediaSide?, label: String, from pictures: PictureLoader, recordDir: String?,
    showSquareness: Bool
  ) async -> StripTile {
    switch side {
    case nil:
      return StripTile(label: label, image: nil, standIn: notRecorded, caption: nil)
    case .noCover:
      return StripTile(label: label, image: nil, standIn: noCover, caption: nil)
    case .file, .unreadable:
      var picture: LoadedPicture?
      if let recordDir, let path = side?.path(in: recordDir) {
        picture = await pictures.recordPicture(path: path, recordDir: recordDir)
      }
      return StripTile(
        label: label, image: picture?.image,
        caption: caption(picture, showSquareness: showSquareness))
    }
  }

  /// The size line of *picture*: ``Pictures/unreadable`` when it was not read.
  private static func caption(_ picture: LoadedPicture?, showSquareness: Bool) -> String {
    Pictures.caption(
      width: picture?.width, height: picture?.height, bytes: picture?.bytes,
      showSquareness: showSquareness)
  }
}

/// What the strip shows, left to right: at least one tile. The model sets no content at all
/// when a row has nothing to show.
struct PictureStripContent {
  let tiles: [StripTile]
  /// Whether the captions hold the squareness, which can take one past its picture's width.
  let showsSquareness: Bool
}

/// The tiles side by side, scrolling sideways when the pane is narrow: each picture at
/// ``side`` points with its label above and its size line below, and under each picture an
/// action declares, that action's button, built as the fixed row builds one.
struct PictureStrip: View {
  /// A picture's side, in points.
  static let side: CGFloat = 160

  let content: PictureStripContent
  let detail: RunDetail
  /// What pressing a picture's button does: the pane's own press.
  let press: (PaneIntent) -> Void

  var body: some View {
    ScrollView(.horizontal) {
      HStack(alignment: .top, spacing: 16) {
        ForEach(Array(content.tiles.enumerated()), id: \.offset) { _, shown in
          VStack(spacing: 6) {
            tile(shown)
            if let info = shown.info, let button = detail.button(for: info) {
              PaneButtonView(button: button, press: press)
            }
          }
        }
      }
      .padding(.bottom, 4)
    }
  }

  /// *shown*'s label over its picture at ``side`` points, or what stands in there, over its
  /// caption when it has one.
  private func tile(_ shown: StripTile) -> some View {
    VStack(spacing: 4) {
      Text(shown.label).font(.headline).lineLimit(1)
      Group {
        if let image = shown.image {
          Image(nsImage: image).resizable().scaledToFit()
        } else {
          Text(shown.standIn).foregroundStyle(.secondary)
        }
      }
      .frame(width: Self.side, height: Self.side)
      .background(.quaternary.opacity(0.4))
      if let caption = shown.caption {
        if content.showsSquareness {
          size(Self.breaking(caption))
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
        } else {
          size(caption)
        }
      }
    }
    .frame(width: Self.side)
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(shown.spoken)
  }

  /// A caption's text.
  private func size(_ caption: String) -> Text {
    Text(caption).font(.caption).foregroundStyle(.secondary).monospacedDigit()
  }

  /// *caption* able to break only after one of its dots, so `1% off square` stays whole.
  private static func breaking(_ caption: String) -> String {
    caption.replacing(" ", with: "\u{A0}").replacing("·\u{A0}", with: "· ")
  }
}
