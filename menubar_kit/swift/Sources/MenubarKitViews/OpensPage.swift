// Rows that open a page: the click wrapper, the overflow note, the fold-out, and the page
// action.
//
// Excluded from coverage as a real-host seam: it only draws, and hands a click to
// `MenuActions.open`. The words are MenubarKitCore's `MenuWords`, tested there.
import MenubarKitCore
import SwiftUI

/// A click target around `content` that closes the menu and opens the file at `path`, a
/// status page or a log, or runs `onOpen`. With neither it is inert: the content alone, no
/// button and no highlight, so a row reads the same whether or not it opens anything.
public struct OpensPage<Content: View>: View {
  private let onOpen: (@MainActor () -> Void)?
  private let content: Content
  @Environment(\.closeMenu) private var closeMenu

  /// `content`, opening `path` on a click while there is one.
  public init(path: String?, @ViewBuilder content: () -> Content) {
    if let path {
      self.onOpen = { MenuActions.open(path) }
    } else {
      self.onOpen = nil
    }
    self.content = content()
  }

  /// `content`, closing the menu and running `onOpen` on a click while there is one.
  public init(onOpen: (@MainActor () -> Void)?, @ViewBuilder content: () -> Content) {
    self.onOpen = onOpen
    self.content = content()
  }

  public var body: some View {
    if let onOpen {
      Button {
        closeMenu()
        onOpen()
      } label: {
        // The whole row answers the click, its gaps included, not only its text.
        content.contentShape(Rectangle())
      }
      .buttonStyle(.plain)
    } else {
      content
    }
  }
}

/// The gray note under a section's rows counting the rows only the page shows, as "3 more
/// on the page"; a click opens the page while there is one.
public struct MoreOnPage: View {
  private let count: Int
  private let path: String?

  /// The note for `count` rows cut, opening `path`.
  public init(count: Int, path: String?) {
    self.count = count
    self.path = path
  }

  public var body: some View {
    OpensPage(path: path) {
      NoteLine(text: MenuWords.moreOnPage(count))
    }
  }
}

/// A fold-out: a disclosure row titled "3 more", or "3 more healthy" with a `noun`, that
/// shows `content`'s rows under it while expanded, scrolling past `MenuFit.foldHeight`, and
/// keeps the menu open. It starts folded each time the menu draws it afresh. A section's own
/// rows go in `CappedRows`, which draws this fold when it needs one.
public struct FoldDisclosure<Content: View>: View {
  private let count: Int
  private let noun: String?
  private let content: Content
  @State private var expanded = false

  /// A fold of `count` rows, titled with the optional `noun`, holding `content`.
  public init(count: Int, noun: String? = nil, @ViewBuilder content: () -> Content) {
    self.count = count
    self.noun = noun
    self.content = content()
  }

  public var body: some View {
    MenuItem(
      title: MenuWords.more(count, noun: noun), symbol: nil, disclosure: expanded,
      closes: false
    ) { expanded.toggle() }
    if expanded { FoldScroll { content } }
  }
}

/// An action opening a page, such as Open status page. While the page does not exist yet it
/// shows disabled with "no page yet" as its trailing text, never hidden.
public struct PageAction: View {
  private let title: String
  private let symbol: String?
  private let path: String?
  private let shortcut: Character?

  /// The action titled `title` with the SF Symbol `symbol`, opening `path`; a nil `path`
  /// means there is no page yet. `shortcut`, when given, binds a Command-key equivalent.
  public init(
    title: String, symbol: String?, path: String?, shortcut: Character? = nil
  ) {
    self.title = title
    self.symbol = symbol
    self.path = path
    self.shortcut = shortcut
  }

  public var body: some View {
    MenuItem(
      title: title, symbol: symbol, trailingText: MenuWords.pageTrailing(hasPage: path != nil),
      enabled: path != nil, shortcut: shortcut
    ) {
      if let path { MenuActions.open(path) }
    }
  }
}
