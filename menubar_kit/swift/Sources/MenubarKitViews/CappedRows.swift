// A section's rows, as many as the screen has room for, with the rest behind "N more".
//
// Excluded from coverage as a real-host seam: it only draws. How many rows show, and which, is
// MenubarKitCore's `MenuFit` and `CappedSplit`, tested there; the scrolling is checked by
// MenubarKitViewsSmokeTests.
import MenubarKitCore
import SwiftUI

/// The environment key behind `menuFit`.
private struct MenuFitKey: EnvironmentKey {
  static let defaultValue = MenuFit.unknown
}

extension EnvironmentValues {
  /// How the menu fits the screen it is open on. `menuBarWindow()` sets it.
  var menuFit: MenuFit {
    get { self[MenuFitKey.self] }
    set { self[MenuFitKey.self] = newValue }
  }
}

/// The rows of a section that can grow: as many as `MenuFit.rowsShown` allows on the screen
/// the menu is open on, the worst ones when they have a light, and the rest in a
/// `FoldDisclosure`, drawn alike, so a folded problem keeps its buttons. Put it in a
/// `MenuSection`, with the section's Acknowledge all after it.
public struct CappedRows<Row, ID: Hashable, Content: View>: View {
  private let rows: [Row]
  private let alwaysFolded: [Row]
  private let id: KeyPath<Row, ID>
  private let noun: String?
  private let light: ((Row) -> Light)?
  private let quiet: (Row) -> Bool
  private let content: (Row) -> Content
  @Environment(\.menuFit) private var fit

  /// `rows`, each known by `id` and drawn by `content`. `light` ranks them, so the worst
  /// show; without it the first do. Say which rows are `quiet` where acknowledged problems
  /// stay in place, so they fold before a live one. `alwaysFolded` rows join the fold whatever the room, and
  /// `noun` words it, as "3 more healthy".
  public init(
    _ rows: [Row], alwaysFolded: [Row] = [], id: KeyPath<Row, ID>, noun: String? = nil,
    light: ((Row) -> Light)? = nil, quiet: @escaping (Row) -> Bool = { _ in false },
    @ViewBuilder content: @escaping (Row) -> Content
  ) {
    self.rows = rows
    self.alwaysFolded = alwaysFolded
    self.id = id
    self.noun = noun
    self.light = light
    self.quiet = quiet
    self.content = content
  }

  public var body: some View {
    let split = CappedSplit(rows, limit: fit.rowsShown, light: light, quiet: quiet)
    FoldScroll(maxHeight: fit.sectionScrollHeight) {
      ForEach(split.shown + split.folded, id: id, content: content)
    }
    if !alwaysFolded.isEmpty {
      FoldDisclosure(count: alwaysFolded.count, noun: noun) {
        ForEach(alwaysFolded, id: id, content: content)
      }
    }
  }
}

/// All of a section's rows in a bounded vertical `ScrollView` rather than behind a `"N more"`
/// fold. It sizes to its rows while they fit within `maxHeight` (defaulting to
/// `MenuFit.sectionScrollHeight`) and scrolls once they exceed it.
public struct ScrollableRows<Row, ID: Hashable, Content: View>: View {
  private let rows: [Row]
  private let id: KeyPath<Row, ID>
  private let maxHeight: Double?
  private let content: (Row) -> Content
  @Environment(\.menuFit) private var fit

  /// `rows`, each known by `id` and drawn by `content`, scrolling past `maxHeight` (or
  /// `MenuFit.sectionScrollHeight` when `maxHeight` is nil).
  public init(
    _ rows: [Row], id: KeyPath<Row, ID>, maxHeight: Double? = nil,
    @ViewBuilder content: @escaping (Row) -> Content
  ) {
    self.rows = rows
    self.id = id
    self.maxHeight = maxHeight
    self.content = content
  }

  public var body: some View {
    FoldScroll(maxHeight: maxHeight ?? fit.sectionScrollHeight) {
      ForEach(rows, id: id, content: content)
    }
  }
}

/// Visual constants for `FoldScroll`'s dynamic edge fades.
private enum FoldScrollStyle {
  static let scrollSpace = "MenubarKit.FoldScroll"
  static let topFadeHeight: CGFloat = 12
  static let bottomFadeHeight: CGFloat = 18
}

/// An open fold's or scrollable section's rows, set as a section's are, scrolling once they
/// are taller than `maxHeight` (defaulting to `MenuFit.foldHeight`). When overflowing, it
/// adds dynamic top/bottom edge fades and a subtle bottom chevron while more rows sit
/// off-screen, staying borderless so it blends into the flat menu.
struct FoldScroll<Content: View>: View {
  private let maxHeight: Double?
  private let content: Content
  /// The rows' measured height, in points; 0 until measured.
  @State private var height: CGFloat = 0
  /// The content's top edge in `FoldScrollStyle.scrollSpace` (0 at rest, negative when scrolled).
  @State private var contentMinY: CGFloat = 0
  @Environment(\.menuFit) private var fit

  /// The bounded list holding `content`'s rows, scrolling past `maxHeight` or `MenuFit.foldHeight`.
  init(maxHeight: Double? = nil, @ViewBuilder content: () -> Content) {
    self.maxHeight = maxHeight
    self.content = content()
  }

  var body: some View {
    let viewport = height > 0 ? fit.boundedHeight(content: height, limit: maxHeight) : 0
    let scrollable = fit.boundedScrolls(content: height, limit: maxHeight)
    let edges = ScrollEdges(
      contentMinY: contentMinY, contentHeight: height, viewportHeight: viewport)

    ScrollView(.vertical) {
      VStack(alignment: .leading, spacing: MenuLayout.sectionRowSpacing) { content }
        .frame(maxWidth: .infinity, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .onGeometryChange(for: CGRect.self) { proxy in
          proxy.frame(in: .named(FoldScrollStyle.scrollSpace))
        } action: { frame in
          height = frame.height
          contentMinY = frame.minY
        }
    }
    .coordinateSpace(name: FoldScrollStyle.scrollSpace)
    .scrollBounceBehavior(.basedOnSize)
    .scrollIndicators(scrollable ? .visible : .never)
    .mask { edgeMask(edges: edges) }
    .frame(height: height > 0 ? viewport : nil)
    .overlay(alignment: .bottom) {
      if edges.below {
        Image(systemName: "chevron.compact.down")
          .font(.caption2.weight(.semibold))
          .foregroundStyle(.secondary)
          .padding(.bottom, 1)
          .allowsHitTesting(false)
          .accessibilityHidden(true)
      }
    }
  }

  /// Soft top/bottom fade mask when off-screen rows exist beyond an edge.
  @ViewBuilder private func edgeMask(edges: ScrollEdges) -> some View {
    if !edges.above && !edges.below {
      Color.black
    } else {
      VStack(spacing: 0) {
        if edges.above {
          LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom)
            .frame(height: FoldScrollStyle.topFadeHeight)
        }
        Color.black
        if edges.below {
          LinearGradient(colors: [.black, .clear], startPoint: .top, endPoint: .bottom)
            .frame(height: FoldScrollStyle.bottomFadeHeight)
        }
      }
    }
  }
}
