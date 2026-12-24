// The window: runs on the left, the selected run on the right.
//
// Excluded from coverage as a real-host seam: a SwiftUI layout over StatusModel. What
// each row, cell, button, and sheet says is DockCore's, tested there.
import DockCore
import SwiftUI

/// The one window: the left column of runs, the selected run's pane, the Choose button,
/// the status line, and the confirmation sheet.
struct MainWindow: View {
  /// The window's scene id.
  static let id = "main"

  @Bindable var model: StatusModel
  @Environment(\.openWindow) private var openWindow
  @Environment(\.openSettings) private var openSettings

  var body: some View {
    // The bar sits under the split view, never over it, so it cannot cover a button.
    VStack(spacing: 0) {
      HSplitView {
        RunList(model: model)
          .frame(minWidth: 240, idealWidth: 300)
        RunPane(model: model)
          .frame(minWidth: 420, idealWidth: 560)
      }
      StatusBar(model: model)
    }
    .frame(minHeight: 360)
    .toolbar {
      ToolbarItemGroup {
        ForEach(model.status?.globalActions ?? [], id: \.name) { action in
          Button {
            model.requestGlobal(action)
          } label: {
            if let symbol = action.symbol {
              Label(action.label, systemImage: symbol)
            } else {
              Text(action.label)
            }
          }
        }
        Button(StatusDocument.chooseLabel(for: model.status)) { model.choose() }
      }
    }
    .sheet(item: $model.sheet) { pending in
      ConfirmSheet(pending: pending) { confirmed in
        model.sheet = nil
        if confirmed { model.perform(pending.answer) }
      }
    }
    .onAppear {
      // The live proof for a Dock drop: one line per appear, so a second one at a drop means
      // SwiftUI rebuilt the scene (the blank) rather than the model redrawing it.
      Log.window.notice("window appeared")
      let open = openWindow
      model.openWindow = { open(id: Self.id) }
      let settings = openSettings
      model.openSettings = { settings() }
      model.openPendingSettings()
    }
  }
}

/// The bar under the window: the status line (why the status could not be read, else the
/// last command's problem), then the note while notifications are off. Absent when both
/// are.
struct StatusBar: View {
  let model: StatusModel

  var body: some View {
    let line = model.statusProblem ?? model.statusLine
    let note = model.notificationNote
    if line != nil || note != nil {
      VStack(alignment: .leading, spacing: 2) {
        if let line {
          Text(line).font(.callout).lineLimit(2)
        }
        if let note {
          Text(note).font(.footnote)
        }
      }
      .foregroundStyle(.secondary)
      .frame(maxWidth: .infinity, alignment: .leading)
      .padding(.horizontal, 12)
      .padding(.vertical, 6)
      .background(.bar)
    }
  }
}

/// A confirmation: the text from ``Confirmations``, Cancel, and the action's own button.
struct ConfirmSheet: View {
  let pending: PendingSheet
  /// Called once, with whether the action was confirmed.
  let answer: (Bool) -> Void

  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      Text(pending.text)
        .fixedSize(horizontal: false, vertical: true)
      HStack {
        Spacer()
        Button("Cancel", role: .cancel) { answer(false) }
          .keyboardShortcut(.cancelAction)
        Button(pending.title) { answer(true) }
          .keyboardShortcut(.defaultAction)
      }
    }
    .padding(20)
    .frame(width: 420)
  }
}
