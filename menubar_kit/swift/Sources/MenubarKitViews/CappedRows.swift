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
    let split = CappedSplit(
      rows, alwaysFolded: alwaysFolded, limit: fit.rowsShown, light: light,
      quiet: quiet)
    ForEach(split.shown, id: id, content: content)
    if !split.folded.isEmpty {
      FoldDisclosure(count: split.folded.count, noun: noun) {
        ForEach(split.folded, id: id, content: content)
      }
    }
  }
}

/// An open fold's rows, set as a section's are, scrolling once they are taller than
/// `MenuFit.foldHeight`.
struct FoldScroll<Content: View>: View {
  private let content: Content
  /// The rows' measured height, in points; 0 until measured.
  @State private var height: CGFloat = 0
  @Environment(\.menuFit) private var fit

  /// The fold holding `content`'s rows.
  init(@ViewBuilder content: () -> Content) {
    self.content = content()
  }

  var body: some View {
    ScrollView(.vertical) {
      VStack(alignment: .leading, spacing: MenuLayout.sectionRowSpacing) { content }
        .frame(maxWidth: .infinity, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .onGeometryChange(for: CGFloat.self) { proxy in
          proxy.size.height
        } action: {
          height = $0
        }
    }
    .scrollBounceBehavior(.basedOnSize)
    .scrollIndicators(height > fit.foldHeight ? .automatic : .never)
    .frame(height: height > 0 ? min(height, fit.foldHeight) : nil)
  }
}
