import Foundation

/// The notification for a finished job: worded as the runner's own fallback is, the item's
/// name over its summary, with a button for each action the run offers.
public struct Announcement: Sendable {
  /// The category of a notification with no buttons.
  public static let plainCategory = "dock.plain"
  /// The key under which a notification carries its job id.
  public static let jobIDKey = "job_id"
  /// What starts a button's identifier; the action's name follows it.
  static let actionPrefix = "action."
  /// What starts the category of a notification with buttons.
  static let actionsCategoryPrefix = "dock.actions."

  public let jobID: String
  /// The item's folder name.
  public let title: String
  /// The run's summary.
  public let body: String
  /// One button per offered action, in button order.
  public let actions: [ActionInfo]

  /// The category naming this set of buttons, so each set is registered once.
  public var categoryID: String {
    guard !actions.isEmpty else { return Self.plainCategory }
    return Self.actionsCategoryPrefix + actions.map(\.name).joined(separator: ".")
  }

  /// The announcement of the finished job *jobID*, or nil when the history does not list
  /// it (it is not finished, or is older than the rows read). Grouped secondary actions
  /// and file-picker actions are excluded so notifications stay focused on primary actions.
  public static func make(jobID: String, status: StatusDocument) -> Announcement? {
    guard let detail = RunDetails.detail(jobID: jobID, in: status), let record = detail.record
    else { return nil }
    let buttons = detail.offered.filter { $0.group == nil && $0.pickFile == nil }
    return Announcement(
      jobID: jobID, title: detail.row.title, body: record.summary, actions: buttons)
  }

  /// The identifier of the button for action *name*.
  public static func identifier(ofAction name: String) -> String {
    actionPrefix + name
  }

  /// The action a button's *identifier* names, or nil for any other response.
  public static func action(fromIdentifier identifier: String) -> String? {
    guard identifier.hasPrefix(actionPrefix) else { return nil }
    return String(identifier.dropFirst(actionPrefix.count))
  }
}

/// What a click on a notification asks the app to do, read against a fresh status so a
/// button no longer offered (a newer run on the item since) only opens the run.
public enum NotificationReply: Equatable, Sendable {
  /// Show the window on the run.
  case open(jobID: String)
  /// Show the window on the run, with the sheet for *intent*.
  case confirm(jobID: String, Intent)
  /// Run *intent* now: it has no sheet.
  case perform(Intent)
  /// Nothing: no well-formed job id, no status, or a job the status does not list.
  case nothing

  /// The reply to the response *identifier* on the notification for *jobID*.
  public static func classify(
    identifier: String, jobID: String?, status: StatusDocument?
  ) -> NotificationReply {
    guard let jobID, JobID.isValid(jobID), let status,
      let detail = RunDetails.detail(jobID: jobID, in: status)
    else { return .nothing }
    guard let name = Announcement.action(fromIdentifier: identifier),
      let info = detail.offered.first(where: { $0.name == name })
    else { return .open(jobID: jobID) }
    let intent = Intent.action(info, item: detail.item)
    return (detail.confirmation(for: intent) == nil && info.pickFile == nil)
      ? .perform(intent) : .confirm(jobID: jobID, intent)
  }
}
