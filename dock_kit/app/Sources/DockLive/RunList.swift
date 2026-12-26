// The window's left column: the strip, the Done list with its Clear Checked button, the
// notice while a tool setting needs attention, the drop area, and the help line.
//
// Excluded from coverage as a real-host seam: a SwiftUI list over DockCore's rows.
import AppKit
import DockCore
import SwiftUI

/// The running and waiting jobs in the fixed strip, finished ones under Done, then the
/// notice while a tool setting fails its check, the drop area, and the manifest's help line.
struct RunList: View {
  @Bindable var model: StatusModel

  var body: some View {
    VStack(spacing: 0) {
      // No divider: the strip is a list under its own heading, so the two read as one.
      RunStrip(model: model)
      List(selection: doneSelection) {
        section("Done", rows: model.doneRows)
      }
      if let restoreLabel = model.restoreHistoryLabel {
        HStack {
          Button(restoreLabel) { model.togglePriorHistory() }
            .buttonStyle(.borderless)
            .font(.callout)
            .foregroundStyle(.secondary)
            .accessibilityIdentifier("history.restore-toggle")
          Spacer()
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
      }
      if let notice = model.settingNotice {
        SettingNoticeView(model: model, notice: notice)
      }
      DropArea(model: model)
      if let help = model.status?.helpLine {
        Text(help)
          .font(.footnote)
          .foregroundStyle(.secondary)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding([.horizontal, .bottom], 10)
      }
    }
  }

  /// The Done list's selection: the model's when it is a Done row, else none; and only a
  /// Done row's id, a click on it, is written back (``DoneSelection``). The model's
  /// selection may be the running or a waiting job, which this list does not hold, and a
  /// nil the list writes for a selection it cannot show must not clear it. A click is a
  /// hand selection, which pins the pane.
  private var doneSelection: Binding<String?> {
    Binding(
      get: { DoneSelection.shown(model.selection, doneIDs: model.doneRows.map(\.id)) },
      set: {
        guard let clicked = DoneSelection.clicked($0, doneIDs: model.doneRows.map(\.id))
        else { return }
        model.select(clicked, origin: .hand)
      })
  }

  /// One titled section, left out when empty; its heading holds Clear Checked.
  @ViewBuilder
  private func section(_ title: String, rows: [RunRow]) -> some View {
    if !rows.isEmpty {
      let items = model.thumbnailItems
      Section {
        ForEach(rows) { row in
          HStack(spacing: Self.thumbnailGap) {
            if let item = items[row.id] {
              RowThumbnail(model: model, item: item)
            }
            rowText(row)
            Spacer(minLength: 4)
            let canClear = JobID.isValid(row.id)
            Button {
              model.askForgetRow(row.id)
            } label: {
              Image(systemName: "xmark.circle")
            }
            .buttonStyle(.borderless)
            .foregroundStyle(.secondary)
            .disabled(!canClear)
            .help("Clear from Done list")
            .accessibilityLabel("Clear \(row.title)")
            .accessibilityIdentifier("done.clear.\(row.id)")
          }
          // Inside the row, so the selection highlight and the click area cover it.
          .padding(.vertical, Self.rowPadding)
          .pinsOnClick(row.id, model: model)
          .contextMenu {
            Button("Clear") { model.askForgetRow(row.id) }
              .disabled(!JobID.isValid(row.id))
          }
          .tag(row.id)
          // A thin full-width line between rows, the Mail and Finder list look.
          .listRowSeparator(.visible)
        }
      } header: {
        HStack {
          Text(title)
          Spacer()
          // Every checked run goes, each item's newest included, after one confirmation;
          // disabled while none is checked.
          Button(StatusModel.clearTitle) { model.askClearChecked() }
            .buttonStyle(.borderless)
            .disabled(model.checkedJobs.isEmpty)
        }
      }
    }
  }

  /// A Done row's mark and name, over its subtitle.
  private func rowText(_ row: RunRow) -> some View {
    VStack(alignment: .leading, spacing: 2) {
      // The dot is centered on the name's line; the subtitle starts under the name.
      HStack(spacing: Self.markGap) {
        CheckMark(shown: row.needsCheck)
        Text(row.title).bold(row.needsCheck).lineLimit(1)
      }
      Text(row.subtitle)
        .font(.caption)
        .foregroundStyle(.secondary)
        .lineLimit(1)
        .padding(.leading, CheckMark.size + Self.markGap)
    }
  }

  /// Points between a Done row's thumbnail, when it shows one, and its text.
  private static let thumbnailGap: CGFloat = 6
  /// Points between a Done row's mark and its name.
  private static let markGap: CGFloat = 5
  /// Points above and below a Done row's text, so divided rows do not crowd.
  private static let rowPadding: CGFloat = 3
}

extension View {
  /// Make a click anywhere on this row a hand selection of *jobID*, which pins the pane,
  /// even when the row is already selected: the list's selection binding is written
  /// only when its value changes, so a click on the selected row would not pin it. The tap
  /// is simultaneous, so the list still selects the row and the arrow keys still move the
  /// selection through the binding. A click on another row pins it twice, which changes
  /// nothing the second time.
  func pinsOnClick(_ jobID: String, model: StatusModel) -> some View {
    frame(maxWidth: .infinity, alignment: .leading)
      .contentShape(Rectangle())
      .simultaneousGesture(TapGesture().onEnded { model.select(jobID, origin: .hand) })
  }
}

/// The cover of a Done row's item, read as the row appears and dropped from the queue of
/// reads when it scrolls away first; a quiet square until then, and for an item with none,
/// so the names stay in line.
struct RowThumbnail: View {
  /// The square's side, in points.
  static let side: CGFloat = 28

  let model: StatusModel
  /// The row's item, or "" for a global action's run, which has no cover.
  let item: String
  @State private var image: NSImage?

  var body: some View {
    Group {
      if let image {
        Image(nsImage: image).resizable().scaledToFit()
          .accessibilityLabel("Cover")
      } else {
        Color.clear.accessibilityHidden(true)
      }
    }
    .frame(width: Self.side, height: Self.side)
    .background(.quaternary.opacity(0.4))
    .clipShape(RoundedRectangle(cornerRadius: 3))
    // A finished job of the item bumps its epoch, and the cover is read again.
    .task(id: model.thumbnailEpochs.current(item)) {
      let found = await model.rowThumbnail(item: item)
      if (try? Task.checkCancellation()) != nil { image = found }
    }
  }
}

/// The mark before a Done row's name while its run needs a check: an accent dot, or a
/// clear one of the same size, so names never shift as marks clear.
struct CheckMark: View {
  /// The dot's diameter, in points.
  static let size: CGFloat = 7
  let shown: Bool

  var body: some View {
    Circle()
      .fill(shown ? Color.accentColor : Color.clear)
      .frame(width: Self.size, height: Self.size)
      .accessibilityHidden(!shown)
      .accessibilityLabel("Needs a check")
  }
}

/// Where items are dropped in the window: file URLs only, handed over as a Dock drop is.
struct DropArea: View {
  let model: StatusModel
  @State private var targeted = false

  var body: some View {
    VStack(spacing: 6) {
      Image(nsImage: NSApp.applicationIconImage)
        .resizable()
        .frame(width: 40, height: 40)
      Text("Drop here")
        .font(.callout)
        .foregroundStyle(.secondary)
    }
    .frame(maxWidth: .infinity, minHeight: 84)
    .background(
      RoundedRectangle(cornerRadius: 8)
        .strokeBorder(style: StrokeStyle(lineWidth: 1.5, dash: [5]))
        .foregroundStyle(targeted ? Color.accentColor : Color.secondary.opacity(0.5))
    )
    .padding(10)
    .dropDestination(for: URL.self) { urls, _ in
      model.receive(urls.filter(\.isFileURL))
      return true
    } isTargeted: {
      targeted = $0
    }
  }
}

/// Above the drop area while a tool setting fails its check: the notice's words
/// (``SettingNotice``) and the button that opens the Settings window at that setting.
struct SettingNoticeView: View {
  let model: StatusModel
  let notice: SettingNotice

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      Label(notice.text, systemImage: "exclamationmark.triangle.fill")
        .font(.callout)
        .fixedSize(horizontal: false, vertical: true)
        .accessibilityIdentifier("setting-notice.text")
      Button(SettingNotice.buttonTitle) { model.openSettingsWindow(at: notice) }
        .accessibilityIdentifier("setting-notice.open")
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .padding(.horizontal, 10)
    .padding(.top, 10)
  }
}
