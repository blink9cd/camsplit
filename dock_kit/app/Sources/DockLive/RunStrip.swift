// The strip above the Done list: the running job, and the line that opens the waiting jobs.
//
// Excluded from coverage as a real-host seam: a SwiftUI view over DockCore's `Strip`. What
// each line says, how far the running job has come, and which jobs wait are DockCore's,
// tested there.
import DockCore
import SwiftUI

/// The strip, a list of its own under a `Now` heading, so its heading, fonts, left edge,
/// and selection highlight are the Done list's (Q1): the running job, drawn as a Done row
/// with a thin bar under its line while its progress values give a count, which a click
/// selects; or `Nothing running`. Then the waiting line, a button at body size that opens
/// the waiting jobs, each with Remove (Q2). Its height is fixed whatever it holds, so the
/// Done list under it stays where it is as jobs start, finish, or are removed.
struct RunStrip: View {
  /// The strip's height, in points: room for the heading, the running job's two lines and
  /// bar, and the waiting line, held even when idle.
  static let height: CGFloat = 118

  @Bindable var model: StatusModel
  /// Whether the waiting jobs' popover shows.
  @State private var showingWaiting = false
  /// The waiting job whose Remove was clicked, held until the popover has closed.
  @State private var removing: String?

  var body: some View {
    let strip = model.strip
    List(selection: selection(strip)) {
      Section(Strip.heading) {
        running(strip)
        waiting(strip)
      }
    }
    .scrollDisabled(true)
    .frame(height: Self.height)
    .onChange(of: strip.waiting.isEmpty) { _, empty in
      // The last waiting job started or was removed: an empty list has nothing to offer.
      if empty { showingWaiting = false }
    }
    .onChange(of: showingWaiting) { _, showing in
      guard !showing, let jobID = removing else { return }
      removing = nil
      // This runs in the update that turns the popover's binding false, which starts its
      // dismissal. The sheet is asked for one main-queue turn later, after that update has
      // been applied, so its presentation and the popover's dismissal are never in the
      // same update.
      DispatchQueue.main.async { requestRemove(jobID) }
    }
  }

  /// The strip's selection: the running job when the model selects it, else none; and only
  /// a click on the running job is written back, as a hand selection that pins the pane.
  /// The rule is the Done list's (``DoneSelection``), with the running job as the one
  /// row this list holds.
  private func selection(_ strip: Strip) -> Binding<String?> {
    let ids = strip.running.map { [$0.id] } ?? []
    return Binding(
      get: { DoneSelection.shown(model.selection, doneIDs: ids) },
      set: {
        guard let clicked = DoneSelection.clicked($0, doneIDs: ids) else { return }
        model.select(clicked, origin: .hand)
      }
    )
  }

  /// The running job as a Done row is drawn, with its bar; or `Nothing running`.
  @ViewBuilder
  private func running(_ strip: Strip) -> some View {
    if let job = strip.running {
      VStack(alignment: .leading, spacing: 2) {
        Text(job.title).lineLimit(1)
        // Live text, set apart from the Done rows' caption subtitles, and legible over the
        // selection highlight, where a secondary style fades.
        Text(job.line)
          .font(.callout)
          .foregroundStyle(.primary)
          .lineLimit(1)
        if let progress = job.progress {
          ProgressView(value: progress.fraction)
            .progressViewStyle(.linear)
            .controlSize(.mini)
        }
      }
      .pinsOnClick(job.id, model: model)
      .tag(job.id)
    } else {
      Text(strip.runningText)
        .foregroundStyle(.secondary)
        .lineLimit(1)
    }
  }

  /// The waiting line, which opens the waiting jobs; nothing while none waits.
  @ViewBuilder
  private func waiting(_ strip: Strip) -> some View {
    if let text = strip.waitingText {
      Button {
        showingWaiting = true
      } label: {
        Label(text, systemImage: "chevron.down")
          .labelStyle(TrailingIcon())
          .lineLimit(1)
      }
      .buttonStyle(.borderless)
      .popover(isPresented: $showingWaiting, arrowEdge: .bottom) {
        WaitingList(jobs: strip.waiting) { remove($0) }
      }
    }
  }

  /// Remove's click in the popover: hold *jobID* and close the popover. The request is sent
  /// one main-queue turn after the popover's binding turns false (the `showingWaiting`
  /// change above), so the sheet is never asked for in the update that dismisses it.
  private func remove(_ jobID: String) {
    removing = jobID
    showingWaiting = false
  }

  /// Ask to remove the waiting job *jobID* through Remove's own confirmation, read against
  /// the latest status; nothing when the job is gone by then.
  private func requestRemove(_ jobID: String) {
    guard let status = model.status, let detail = RunDetails.detail(jobID: jobID, in: status)
    else { return }
    model.request(.remove(jobID: jobID), on: detail)
  }
}

/// The waiting jobs in queue order, each with its action's label and Remove.
struct WaitingList: View {
  let jobs: [Strip.Waiting]
  /// Called with the job id whose Remove was clicked.
  let remove: (String) -> Void

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      ForEach(jobs) { job in
        HStack {
          VStack(alignment: .leading, spacing: 1) {
            Text(job.title).lineLimit(1)
            Text(job.label)
              .font(.caption)
              .foregroundStyle(.secondary)
              .lineLimit(1)
          }
          Spacer(minLength: 16)
          Button("Remove") { remove(job.id) }
        }
      }
    }
    .padding(12)
    .frame(minWidth: 260)
  }
}

/// A label with its icon after its title.
struct TrailingIcon: LabelStyle {
  func makeBody(configuration: Configuration) -> some View {
    HStack(spacing: 4) {
      configuration.title
      configuration.icon
    }
  }
}
