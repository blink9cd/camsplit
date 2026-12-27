import Foundation

/// How a tray's menu fits the screen it opens on: how many rows each section shows before the
/// rest fold, how tall an open fold may grow, and how tall the whole menu may, past which
/// each scrolls. The heights are the screen's usable ones, in points, without its menu bar
/// and Dock.
public struct MenuFit: Sendable, Equatable {
  /// The rows a section shows on a screen less tall than `mediumHeight`, or not known yet.
  private static let smallRows = 3
  /// The rows it shows up to `largeHeight`.
  private static let mediumRows = 5
  /// The rows it shows past that.
  private static let largeRows = 8
  /// A scrollable section's max height on a small or unknown screen, in points.
  private static let smallSectionHeight = 130.0
  /// A scrollable section's max height on a medium screen, in points.
  private static let mediumSectionHeight = 150.0
  /// A scrollable section's max height on a large screen, in points.
  private static let largeSectionHeight = 180.0
  /// Where a screen stops being a small one.
  private static let mediumHeight = 800.0
  /// The tallest a medium screen is.
  private static let largeHeight = 1100.0
  /// The share of the screen an open fold may take.
  private static let foldShare = 0.35
  /// An open fold's greatest height while the screen is not known.
  private static let unknownFoldHeight = 240.0
  /// The gap kept between the longest menu and the bottom of the screen.
  private static let bottomGap = 8.0

  /// The most rows a section shows before the rest fold.
  public let rowsShown: Int
  /// The most a scrollable section grows before it scrolls, in points.
  public let sectionScrollHeight: Double
  /// The most an open fold grows before it scrolls.
  public let foldHeight: Double
  /// The most the menu grows before it scrolls.
  private let maxHeight: Double

  /// The fit before the menu is on any screen: the fewest rows, and no limit on its height.
  public static let unknown = MenuFit(screenHeight: nil)

  /// The fit for a screen with `screenHeight` usable points, nil or 0 when not known.
  public init(screenHeight: Double?) {
    guard let height = screenHeight, height > 0 else {
      (rowsShown, sectionScrollHeight, foldHeight, maxHeight) = (
        Self.smallRows, Self.smallSectionHeight, Self.unknownFoldHeight, .infinity
      )
      return
    }
    if height < Self.mediumHeight {
      rowsShown = Self.smallRows
      sectionScrollHeight = Self.smallSectionHeight
    } else {
      let isMedium = height <= Self.largeHeight
      rowsShown = isMedium ? Self.mediumRows : Self.largeRows
      sectionScrollHeight = isMedium ? Self.mediumSectionHeight : Self.largeSectionHeight
    }
    foldHeight = height * Self.foldShare
    maxHeight = height - Self.bottomGap
  }

  /// The menu's height when its content is `content` points tall.
  public func menuHeight(content: Double) -> Double { min(content, maxHeight) }

  /// Whether a menu with `content` points of content is cut, and so must scroll.
  public func scrolls(content: Double) -> Bool { content > maxHeight }

  /// A bounded sub-list's height when its content is `content` points tall, capped at `limit`
  /// (defaulting to `foldHeight`).
  public func boundedHeight(content: Double, limit: Double? = nil) -> Double {
    min(content, limit ?? foldHeight)
  }

  /// Whether a bounded sub-list with `content` points of content exceeds `limit` (defaulting
  /// to `foldHeight`), and so must scroll.
  public func boundedScrolls(content: Double, limit: Double? = nil) -> Bool {
    content > (limit ?? foldHeight)
  }
}

/// Which edges of a bounded scroll box have off-screen rows beyond them.
public struct ScrollEdges: Sendable, Equatable {
  /// Tolerance in points so sub-pixel rounding at the ends does not leave a stray indicator.
  private static let tolerance = 1.0

  /// Whether rows sit above the top of the viewport.
  public let above: Bool
  /// Whether rows sit below the bottom of the viewport.
  public let below: Bool

  /// Edges for a scroll box whose content starts at `contentMinY` in the scroll view's
  /// coordinate space (0 at rest, negative when scrolled down), with `contentHeight` in a
  /// `viewportHeight`-tall box.
  public init(contentMinY: Double, contentHeight: Double, viewportHeight: Double) {
    guard contentHeight > viewportHeight + Self.tolerance else {
      (above, below) = (false, false)
      return
    }
    above = contentMinY < -Self.tolerance
    below = contentMinY + contentHeight > viewportHeight + Self.tolerance
  }
}

/// A section's rows, split into those shown and those behind its "N more" fold.
public struct CappedSplit<Row> {
  /// The rows shown, in the order given.
  public let shown: [Row]
  /// The rows folded, in the order given, then those always folded.
  public let folded: [Row]

  /// The worst `limit` of `rows` by the rank of their `light`, earlier rows first among
  /// equals, and so the first ones when `light` is nil. A row that is `quiet`, an
  /// acknowledged problem drawn in place, ranks as a healthy one whatever its light, so it
  /// never takes a live problem's room. The rest fold, before
  /// `alwaysFolded`. A lone row past the limit is shown when nothing else folds, since the
  /// line saying "1 more" would take its room.
  public init(
    _ rows: [Row], alwaysFolded: [Row] = [], limit: Int, light: ((Row) -> Light)? = nil,
    quiet: (Row) -> Bool = { _ in false }
  ) {
    let limit = alwaysFolded.isEmpty && rows.count == limit + 1 ? rows.count : limit
    let ranks = rows.map { row in (quiet(row) ? .good : light?(row))?.rank ?? 0 }
    let ranked = rows.indices.map { (rank: ranks[$0], index: $0) }.sorted { $0 < $1 }
    let kept = Set(ranked.prefix(limit).map(\.index))
    shown = rows.indices.filter(kept.contains).map { rows[$0] }
    folded = rows.indices.filter { !kept.contains($0) }.map { rows[$0] } + alwaysFolded
  }
}

extension CappedSplit: Sendable where Row: Sendable {}
extension CappedSplit: Equatable where Row: Equatable {}
