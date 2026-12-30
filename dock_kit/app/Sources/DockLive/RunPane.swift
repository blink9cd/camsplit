// The selected run: its cover and progress while it runs, its pictures once it finished,
// its tracks, and its buttons.
//
// Excluded from coverage as a real-host seam: a SwiftUI pane over DockCore's detail and
// track rows. Which buttons show, what each runs and asks first, which pictures show, what
// a row and its reason lines say, and how far a run has come are DockCore's.
import AppKit
import DockCore
import SwiftUI

/// The selected run's title and subtitle (beside its cover while it runs), a waiting job's
/// line under them, its progress bar, a finished row's picture strip (each pictured action's
/// button under its picture), its track table (read through its action's own guide when it
/// has one) or why it has none, under what the run left to review and its notes, and
/// its fixed row of buttons: Show in Finder, run again where the manifest names it, each
/// follow-up action no picture shows, Stop, and Remove, those that do not apply grayed.
struct RunPane: View {
  /// The cover's side, in points.
  static let coverSide: CGFloat = 64

  let model: StatusModel

  var body: some View {
    if let shown = model.shown {
      let detail = shown.detail
      VStack(alignment: .leading, spacing: 12) {
        header(shown)
        progress(shown.progress)
        if let strip = shown.strip {
          PictureStrip(content: strip, detail: detail) { press($0, on: detail) }
        }
        CalloutBlock(callouts: shown.callouts)
        RunNotes(notes: shown.notes)
        if let text = shown.noTrackListText {
          Text(text).foregroundStyle(.secondary)
          Spacer()
        } else {
          TrackTable(
            pane: shown.tracks, columns: detail.tracks?.detailFields ?? [], model: model)
        }
        buttons(detail)
      }
      .padding(16)
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    } else {
      VStack(spacing: 12) {
        Image(nsImage: NSApp.applicationIconImage)
          .resizable()
          .frame(width: 96, height: 96)
        Text(model.rows.isEmpty ? "Nothing has run yet." : "Choose a run.")
          .foregroundStyle(.secondary)
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }

  /// The title and summary, with the cover beside them when there is one.
  private func header(_ shown: ShownPane) -> some View {
    let detail = shown.detail
    return HStack(spacing: 12) {
      if let cover = shown.cover {
        Image(nsImage: cover.image)
          .resizable()
          .scaledToFit()
          .frame(width: Self.coverSide, height: Self.coverSide)
      }
      VStack(alignment: .leading, spacing: 2) {
        Text(detail.row.title).font(.title2)
        Text(detail.row.subtitle).foregroundStyle(.secondary)
        if let note = detail.waitNote {
          Text(note).foregroundStyle(.secondary)
        }
      }
    }
  }

  /// The running run's progress bar, once its own record lists its tracks: filled as far as
  /// DockCore's ``PaneProgress`` says, or moving during a stage that counts nothing.
  @ViewBuilder
  private func progress(_ progress: PaneProgress?) -> some View {
    switch progress {
    case .share(let share)?: ProgressView(value: share)
    case .working?: ProgressView().progressViewStyle(.linear)
    case nil: EmptyView()
    }
  }

  /// The pane's fixed row of buttons and grouped menus, in DockCore's order, wrapping to a
  /// new line when the pane is narrow.
  private func buttons(_ detail: RunDetail) -> some View {
    WrappingRow {
      ForEach(detail.buttonEntries) { entry in
        switch entry {
        case .button(let button):
          PaneButtonView(button: button) { press($0, on: detail) }
        case .menu(let group):
          paneMenu(group, on: detail)
        }
      }
    }
  }

  /// One grouped item-action menu in the pane's button row, disabled with its first child's
  /// reason when every child is disabled.
  private func paneMenu(_ group: PaneButtonGroup, on detail: RunDetail) -> some View {
    Menu {
      ForEach(group.sections) { section in
        if let title = section.title {
          Section(title) {
            paneMenuButtons(section.buttons, on: detail)
          }
        } else {
          paneMenuButtons(section.buttons, on: detail)
        }
      }
    } label: {
      if let symbol = group.symbol {
        Label(group.label, systemImage: symbol)
      } else {
        Text(group.label)
      }
    }
    .fixedSize()
    .disabled(!group.isEnabled)
    .overlay {
      if !group.isEnabled, let reason = group.buttons.compactMap(\.disabledReason).first {
        ToolTipArea(text: reason)
      }
    }
  }

  /// Menu buttons for one section of a ``PaneButtonGroup``.
  private func paneMenuButtons(_ buttons: [PaneButton], on detail: RunDetail) -> some View {
    ForEach(Array(buttons.enumerated()), id: \.offset) { _, child in
      Button {
        press(child.intent, on: detail)
      } label: {
        Label(child.title, systemImage: child.symbol)
      }
      .disabled(!child.isEnabled)
    }
  }

  /// What pressing a button with *intent* does: reveal the item, or ask the model to run it;
  /// nothing while the pane still shows the run selected before (``StatusModel/takesPress(on:)``).
  private func press(_ intent: PaneIntent, on detail: RunDetail) {
    guard model.takesPress(on: detail) else { return }
    switch intent {
    case .reveal: model.reveal(detail)
    case .perform(let action): model.request(action, on: detail)
    }
  }
}

/// What the run left to review: a line each, one to review with an orange mark, a hint in
/// gray. Nothing, not even a gap, when there is none.
struct CalloutBlock: View {
  let callouts: [ShownCallout]

  var body: some View {
    if !callouts.isEmpty {
      VStack(alignment: .leading, spacing: 4) {
        ForEach(Array(callouts.enumerated()), id: \.offset) { line($0.element) }
      }
    }
  }

  /// One callout, its tone in its symbol, its color, and what VoiceOver reads first.
  private func line(_ callout: ShownCallout) -> some View {
    let review = callout.tone == .review
    return HStack(alignment: .firstTextBaseline, spacing: 6) {
      Image(systemName: review ? "exclamationmark.circle.fill" : "info.circle")
        .foregroundStyle(review ? Color.orange : Color.secondary)
      Text(callout.text)
        .foregroundStyle(review ? Color.primary : Color.secondary)
        .lineLimit(RunNotes.maxTextLines)
    }
    .accessibilityElement(children: .ignore)
    .accessibilityLabel("\(review ? "To review" : "Hint"): \(callout.text)")
  }
}

/// The run's notes about the whole item, a line each, directly above its tracks: at most
/// ``TrackReasons/maxLines`` of them, the last then counting the rest.
struct RunNotes: View {
  /// The most lines one note or callout may wrap to, so a long one, whose words come from
  /// the run's record, cannot push the tracks out of view.
  static let maxTextLines = 3

  let notes: [String]

  var body: some View {
    if !notes.isEmpty {
      VStack(alignment: .leading, spacing: 1) {
        ForEach(Array(notes.enumerated()), id: \.offset) {
          Text($0.element).lineLimit(Self.maxTextLines)
        }
      }
      .font(.callout)
      .foregroundStyle(.secondary)
    }
  }
}

/// The track table: a name, an outcome drawn in its tone, and one column per detail, with
/// each row's reason lines, or what the run changed in it, under it in gray, across every
/// column.
struct TrackTable: View {
  let pane: TrackPane
  let columns: [DetailField]
  let model: StatusModel

  var body: some View {
    switch pane {
    case .none:
      Spacer()
    case .unavailable(let text):
      Text(text).foregroundStyle(.secondary)
      Spacer()
    case .global(let record):
      GlobalRecordView(record: record, model: model)
    case .rows(let rows):
      ScrollView {
        Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 4) {
          GridRow {
            Text("Track").bold()
            Text("Outcome").bold()
            ForEach(columns, id: \.title) { Text($0.title).bold() }
          }
          Divider()
          ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
            GridRow {
              Text(row.name).lineLimit(1)
              Text(row.outcome).foregroundStyle(Self.color(row.tone))
              ForEach(Array(row.details.enumerated()), id: \.offset) { Text($0.element) }
            }
            // A row has one or the other: reasons on a look, changes when done.
            let lines = row.reasons + row.changes
            if !lines.isEmpty {
              GridRow {
                reasons(lines)
                  .gridCellColumns(2 + columns.count)
              }
            }
          }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
      }
    }
  }

  /// A row's reason or change lines, in the caption font and gray.
  private func reasons(_ lines: [String]) -> some View {
    VStack(alignment: .leading, spacing: 1) {
      ForEach(Array(lines.enumerated()), id: \.offset) { Text($0.element) }
    }
    .font(.caption)
    .foregroundStyle(.secondary)
    .padding(.leading, 12)
  }

  /// The color an outcome's tone is drawn in.
  static func color(_ tone: TrackRow.Tone) -> Color {
    switch tone {
    case .done: return .green
    case .quiet: return .secondary
    case .look: return .orange
    case .neutral: return .primary
    case .unavailable: return .red
    }
  }
}

/// Structured schema-1 record view for global actions, with allowlisted inline fix buttons.
struct GlobalRecordView: View {
  let record: GlobalRecord
  let model: StatusModel

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 10) {
        if let title = record.title {
          Text(title).font(.headline)
        }
        if let summary = record.summary {
          Text(summary).font(.callout).foregroundStyle(.secondary)
        }
        ForEach(record.items) { item in
          row(item)
          Divider()
        }
      }
      .frame(maxWidth: .infinity, alignment: .leading)
    }
  }

  /// One item row with status icon, optional badge, detail lines, and optional fix action.
  private func row(_ item: GlobalRecordItem) -> some View {
    let style = Self.statusStyle(item.status)
    return VStack(alignment: .leading, spacing: 4) {
      HStack(alignment: .firstTextBaseline, spacing: 8) {
        Image(systemName: style.symbol)
          .foregroundStyle(style.color)
          .accessibilityLabel(item.status.rawValue)
        Text(item.name).fontWeight(.medium)
        if let badge = item.badge {
          Text(badge)
            .font(.caption2)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(.quaternary, in: Capsule())
        }
        Spacer(minLength: 8)
        if let action = item.action {
          let enabled = action.resolve(in: model.status, secrets: model.secretSpecs) != nil
          Button(action.label) { model.performGlobalRecordAction(action) }
            .controlSize(.small)
            .disabled(!enabled)
        }
      }
      if !item.detail.isEmpty {
        Text(item.detail)
          .font(.caption)
          .foregroundStyle(.secondary)
          .textSelection(.enabled)
          .padding(.leading, 22)
      }
    }
  }

  /// SF Symbol and tint color for one global-record item status.
  static func statusStyle(_ status: GlobalRecordStatus) -> (symbol: String, color: Color) {
    switch status {
    case .ok: return ("checkmark.circle.fill", .green)
    case .warn: return ("exclamationmark.triangle.fill", .orange)
    case .fail: return ("xmark.octagon.fill", .red)
    case .info: return ("info.circle", .secondary)
    }
  }
}
