/// How the pane moves to the selected run: whole, once everything it draws is read, so a
/// click never shows one run's header over another's tracks, or a pane with parts missing.
public enum PaneSwap: Equatable, Sendable {
  /// Leave the pane as it is.
  case keep
  /// Show the selected run's header and buttons, leaving the rest of the pane.
  case header
  /// Show everything read of the selected run.
  case all

  /// What to do for *selection* while the pane shows the run *shown*, or nothing for nil.
  ///
  /// Another run is waited for until its record and its pictures are read, or *late*: past
  /// that it is shown with what it has, so a slow disk never leaves the last run's pane under
  /// the new selection. The run already on show keeps its rows while its record is read
  /// again, and never waits for pictures, so a running run's table fills in as it goes. An
  /// empty pane has nothing to keep, so it shows the header at once.
  public static func next(
    shown: String?, selection: String, recordRead: Bool, picturesRead: Bool, late: Bool
  ) -> PaneSwap {
    if shown == nil || shown == selection { return recordRead ? .all : .header }
    return (recordRead && picturesRead) || late ? .all : .keep
  }
}
