// The problem rows drawn to pixels at the kit's menu width, and the confirm alert built but
// never shown. Offscreen bitmaps only; nothing here opens a window or runs an action.
import AppKit
import MenubarKitCore
import SwiftUI
import Testing

@testable import MenubarKitViews

/// The width a row gets inside the menu's frame, in points and here in pixels.
private let rowWidth = MenuLayout.width - 2 * MenuLayout.stackHorizontalPadding

/// `view` at the row width, drawn at one pixel per point.
@MainActor private func bitmap(of view: some View) throws -> NSBitmapImageRep {
  let renderer = ImageRenderer(content: view.frame(width: rowWidth))
  renderer.scale = 1
  return NSBitmapImageRep(cgImage: try #require(renderer.cgImage))
}

/// The height of a row's first line, which its light, name, time, and icon button share.
@MainActor private let firstLine = Int(ProblemRow.lineHeight)
/// Where the icon buttons' column starts.
@MainActor private let iconStart = Int(rowWidth - ProblemRow.trailingPadding - ProblemRow.iconWidth)
/// A reason too long for one line of the menu, and one too long for two.
private let longReason = "exit 1: two folders failed their type check, and the read map is stale"
private let endlessReason = Array(repeating: longReason, count: 6).joined(separator: "; ")

/// The columns of `rep` holding any ink in `rows`, or in every row.
private func inked(_ rep: NSBitmapImageRep, rows: Range<Int>? = nil) -> Set<Int> {
  let rows = rows ?? 0..<rep.pixelsHigh
  return Set(
    (0..<rep.pixelsWide).filter { column in
      rows.contains { (rep.colorAt(x: column, y: $0)?.alphaComponent ?? 0) > 0 }
    })
}

/// A row lit `light` with a time, with `control` and `actions`.
@MainActor private func row(
  _ detail: String = "exit 1", light: Light = .failed, _ control: AcknowledgeControl = .none,
  _ actions: [RowAction] = []
) -> ProblemRow {
  ProblemRow(
    light: light, name: "Gate tree sweep", detail: detail, time: "yesterday 2:15 PM",
    path: "/nowhere.log", control: control, actions: actions)
}

/// A Run again action that does nothing.
@MainActor private func runAgain(pending: Bool = false) -> RowAction {
  RowAction(title: "Run again", help: "Runs it.", pending: pending) {}
}

@Test @MainActor func aProblemsFirstLineStaysInLineWithAHealthyRows() throws {
  let healthy = try bitmap(of: row("", light: .good))
  let problem = try bitmap(of: row(longReason, .acknowledge {}, [runAgain()]))
  let ink = inked(healthy)
  #expect(healthy.pixelsHigh == firstLine)
  #expect(!ink.isEmpty && ink.allSatisfy { $0 < iconStart })
  let first = inked(problem, rows: 0..<firstLine)
  #expect(first.filter { $0 < iconStart } == ink)
  #expect(first.contains { $0 >= iconStart })
}

@Test(arguments: [Light.good, .waiting, .off])
@MainActor func aRowThatIsNoProblemStaysOneLine(light: Light) throws {
  #expect(try bitmap(of: row(longReason, light: light)).pixelsHigh == firstLine)
}

@Test @MainActor func aTwoColumnHealthyRowRightAlignsItsDetail() throws {
  let noTime = ProblemRow(light: .good, name: "Relay", detail: "healthy")
  let rep = try bitmap(of: noTime)
  let detailStart = Int(10 + LeadingColumn.width + LeadingColumn.spacing + HealthRow.nameWidth)
  let detailInk = inked(rep).filter { $0 >= detailStart }
  let minX = try #require(detailInk.min())
  let maxX = try #require(detailInk.max())
  #expect(maxX >= iconStart - 20)
  #expect(minX > detailStart + 40)
}

@Test @MainActor func aCompactProblemRowStaysOneLineAndKeepsFullTooltip() throws {
  let multiLine = "Build failed (exit 2)\n" + endlessReason
  let compact = ProblemRow(
    light: .failed, name: "Sweep", detail: multiLine, time: "2:15 PM", compact: true,
    control: .acknowledge {})
  #expect(try bitmap(of: compact).pixelsHigh == firstLine)
  #expect(compact.tooltip == multiLine + "  2:15 PM")
}

@Test @MainActor func aReasonTakesTheLinesItNeedsUpToTwo() throws {
  let none = try bitmap(of: row("")).pixelsHigh
  let short = try bitmap(of: row("exit 1")).pixelsHigh
  let long = try bitmap(of: row(longReason)).pixelsHigh
  let endless = try bitmap(of: row(endlessReason)).pixelsHigh
  #expect(none == firstLine && none < short && short < long && long == endless)
}

@Test @MainActor func theReasonStartsUnderTheName() throws {
  let rep = try bitmap(of: row(longReason))
  let start = Int(10 + LeadingColumn.width + LeadingColumn.spacing)
  let first = try #require(inked(rep, rows: firstLine..<rep.pixelsHigh).min())
  #expect((start...(start + 2)).contains(first))
}

@Test @MainActor func actionsShareTheReasonsLineOnlyWhenTheyFit() throws {
  let two = [runAgain(), RowAction(title: "Clean up", help: "Removes it.") {}]
  let short = try bitmap(of: row("exit 1", .none, two)).pixelsHigh
  let alone = try bitmap(of: row("", .none, two)).pixelsHigh
  let long = try bitmap(of: row(longReason, .none, two)).pixelsHigh
  let reason = try bitmap(of: row(longReason)).pixelsHigh
  #expect(short == alone && reason < long)
}

@Test @MainActor func aPendingRowKeepsItsReason() throws {
  let idle = try bitmap(of: row("exit 1", .none, [runAgain()]))
  let pending = try bitmap(of: row("exit 1", .none, [runAgain(pending: true)]))
  #expect(idle.size == pending.size)
  let left = { (rep: NSBitmapImageRep) in
    inked(rep, rows: firstLine..<rep.pixelsHigh).filter { $0 < Int(rowWidth / 2) }
  }
  #expect(!left(idle).isEmpty && left(idle) == left(pending))
}

@Test @MainActor func theTooltipHoldsTheWholeReason() {
  func tooltip(_ detail: String, _ help: String?) -> String {
    ProblemRow(light: .failed, name: "Sweep", detail: detail, time: "2:15 PM", help: help).tooltip
  }
  #expect(tooltip(endlessReason, nil) == endlessReason + "  2:15 PM")
  #expect(tooltip("exit 1", "See the log.") == "exit 1\nSee the log.")
  #expect(tooltip("exit 1", "It ended with exit 1.") == "It ended with exit 1.")
  #expect(tooltip("", "See the log.") == "See the log.")
}

@Test @MainActor func anAcknowledgedRowIsQuietAndInPlace() throws {
  let loud = try bitmap(of: row())
  let quiet = try bitmap(of: row("exit 1", .undo {}))
  #expect(loud.size == quiet.size)
  let dot = Int(10 + LeadingColumn.width / 2)
  let before = try #require(loud.colorAt(x: dot, y: firstLine / 2)).alphaComponent
  let after = try #require(quiet.colorAt(x: dot, y: firstLine / 2)).alphaComponent
  #expect(before > 0.9 && after > 0.3 && after < 0.7)
}

@Test @MainActor func theAcknowledgedGroupIsNothingAtZero() {
  func height(_ count: Int) -> CGFloat {
    let group = VStack(spacing: 0) { AcknowledgedGroup(count: count) { Text(verbatim: "row") } }
    return NSHostingView(rootView: group).fittingSize.height
  }
  #expect(height(0) == 0 && height(1) > 0)
}

@Test @MainActor func aDialogPutsItsActionFirstAndCancelSecond() {
  let alert = MenuActions.alert(for: .switchOn("Rotation", detail: "Starts fuzzing."))
  #expect(alert.messageText == "Rotation" && alert.informativeText == "Starts fuzzing.")
  #expect(alert.buttons.map(\.title) == ["Switch on", "Cancel"])
  #expect(alert.buttons.map(\.keyEquivalent) == ["\r", "\u{1b}"])
  #expect(!alert.buttons[0].hasDestructiveAction)
}

@Test @MainActor func returnNeverPressesADestructiveAction() {
  let alert = MenuActions.alert(
    for: ConfirmDialog(title: "Kept", text: "Removes 2.", action: "Clean up", destructive: true))
  #expect(alert.buttons[0].title == "Clean up" && alert.buttons[0].hasDestructiveAction)
  #expect(!alert.buttons.contains { $0.keyEquivalent == "\r" })
}
