import Foundation

// The pane's fixed button row: every slot shows for every run, in one order,
// and a slot that does not apply is grayed with the reason its hover gives, rather than
// hidden, so the row never shifts as the selection changes. Notifications and Clear
// Checked still read ``RunDetail/offered``; only the pane reads this row.

/// What a pane button does.
public enum PaneIntent: Equatable, Sendable {
  /// Show the run's item in the Finder, which the window does itself.
  case reveal
  /// Run *intent* through the tool, as ``RunDetail/intents`` lists it.
  case perform(Intent)
}

/// One slot of the pane's fixed row.
public struct PaneButton: Equatable, Sendable {
  /// Show in Finder's symbol.
  public static let revealSymbol = "folder"
  /// Stop's symbol.
  public static let stopSymbol = "stop.fill"
  /// Remove's symbol.
  public static let removeSymbol = "xmark"
  /// The symbol of an action whose manifest names none.
  public static let actionSymbol = "circle"
  /// The run-again button's symbol, when the run action names none of its own.
  public static let againSymbol = "arrow.clockwise"
  /// Show in Finder's title.
  public static let revealTitle = "Show in Finder"

  /// What the button does; a disabled one still names what it would do.
  public let intent: PaneIntent
  /// Its label.
  public let title: String
  /// Its SF Symbol.
  public let symbol: String
  /// Why it is grayed, shown on hover, or nil when it is enabled.
  public let disabledReason: String?

  /// Whether the button can be pressed.
  public var isEnabled: Bool { disabledReason == nil }
}

/// The texts a grayed button gives on hover, worded for the person using the app.
public enum PaneReason {
  /// An action's offer rule failed and the manifest gives no reason of its own.
  public static let notOffered = "Not offered for this run"
  /// A finished run with no record left nothing to act on.
  public static let changedNothing = "This run changed nothing to act on"
  /// An action on a job still waiting or running.
  public static let untilFinished = "Available once the run finishes"
  /// Stop on a job that is not running.
  public static let nothingToStop = "Nothing running to stop"
  /// Remove on a job that is not waiting.
  public static let onlyWaiting = "Only a waiting job can be removed"
  /// Show in Finder on a global action row, which has no dropped item.
  public static let noItemToReveal = "Global actions have no file in Finder"

  /// The run-again button on a global action row, which has no dropped item.
  public static let noItemToRunAgain = "Global actions have no item to run again"

  /// An action on a finished row whose action is not in its `offered_on`: it applies only
  /// on a row of the actions labeled *labels*, in button order (`Only on a Process run`,
  /// `Only on a Fix album or Undo art run`, `Only on an Undo art, Fix album, or Undo tags
  /// run`), the article read from the first label (``article(before:)``).
  static func onlyOn(_ labels: [String]) -> String {
    // The joined labels start with the first label, with no fallback for an empty list.
    let lead = "Only on \(article(before: labels.joined()))"
    guard labels.count > 2 else { return "\(lead) \(labels.joined(separator: " or ")) run" }
    let last = labels[labels.count - 1]
    return "\(lead) \(labels.dropLast().joined(separator: ", ")), or \(last) run"
  }

  /// "an" before a *label* whose first letter is a vowel (a, e, i, o, or u, in either
  /// case), "a" otherwise: read from the spelling, so "an Undo run" but "a Process run".
  static func article(before label: String) -> String {
    guard let first = label.first, "aeiouAEIOU".contains(first) else { return "a" }
    return "an"
  }

  /// An action on a run some newer job of *itemName* replaced.
  public static func olderRun(_ itemName: String) -> String {
    "Only on the newest run of \(itemName)"
  }

  /// An action on the newest listed run of *itemName* after its newest run was cleared,
  /// naming the button *again* that runs it again, when there is one.
  public static func cleared(_ itemName: String, again: String?) -> String {
    again.map { "Choose \($0) first" } ?? "Drop \(itemName) again first"
  }
}

extension RunDetail {
  /// The pane's row: Show in Finder, the run-again button when the manifest names one, each
  /// action other than `run` in manifest order, Stop, and Remove, always all of them. An
  /// action some picture names is drawn under its picture instead (``Pictures``), so it is
  /// left out. The enabled ones are exactly ``intents``, less the pictured actions, and the
  /// run-again button.
  public var buttons: [PaneButton] {
    [revealButton] + [againButton].compactMap(\.self)
      + fixedItemActions.map(button(for:)) + [stopButton, removeButton]
  }

  /// Show in Finder, disabled on global rows which have no dropped item.
  var revealButton: PaneButton {
    PaneButton(
      intent: .reveal, title: PaneButton.revealTitle, symbol: PaneButton.revealSymbol,
      disabledReason: item.isEmpty ? PaneReason.noItemToReveal : nil)
  }

  /// Non-pictured item actions other than `run`, in manifest order.
  var fixedItemActions: [ActionInfo] {
    let pictured = Pictures.pictured(actions)
    return actions.filter {
      $0.name != ActionInfo.run && !$0.isGlobal && !pictured.contains($0.name)
    }
  }

  /// Stop the running job, or disabled when the row is not running.
  var stopButton: PaneButton {
    PaneButton(
      intent: .perform(.stop(jobID: row.id, graceSeconds: graceSeconds)), title: "Stop",
      symbol: PaneButton.stopSymbol, disabledReason: row.canStop ? nil : PaneReason.nothingToStop)
  }

  /// Remove a waiting job, or disabled when the row is not waiting.
  var removeButton: PaneButton {
    PaneButton(
      intent: .perform(.remove(jobID: row.id)), title: "Remove", symbol: PaneButton.removeSymbol,
      disabledReason: row.canRemove ? nil : PaneReason.onlyWaiting)
  }

  /// The button that runs this item again, just as dropping it does, or nil when the
  /// manifest names none. It needs only a finished job that is its item's newest: whatever
  /// that job was, and whether or not it changed anything or was cleared.
  var againButton: PaneButton? {
    guard let run, let title = run.againLabel else { return nil }
    let reason: String? =
      if item.isEmpty {
        PaneReason.noItemToRunAgain
      } else if hasNewerJob {
        PaneReason.olderRun(row.title)
      } else {
        record == nil ? PaneReason.untilFinished : nil
      }
    return PaneButton(
      intent: .perform(.action(run, item: item)), title: title,
      symbol: run.symbol ?? PaneButton.againSymbol, disabledReason: reason)
  }

  /// The action a drop runs.
  private var run: ActionInfo? { actions.first { $0.name == ActionInfo.run } }

  /// *info*'s slot: its label and symbol (``PaneButton/actionSymbol`` when it names none),
  /// queuing it on this run's item, grayed with ``reason(for:)``. The fixed row and the
  /// button under each picture are built alike.
  public func button(for info: ActionInfo) -> PaneButton {
    PaneButton(
      intent: .perform(.action(info, item: item)), title: info.label,
      symbol: info.symbol ?? PaneButton.actionSymbol, disabledReason: reason(for: info))
  }

  /// The button under *picture*: its action's slot, or nil when the manifest no longer
  /// lists that action.
  public func button(for picture: PictureInfo) -> PaneButton? {
    actions.first { $0.name == picture.action }.map(button(for:))
  }

  /// Why *action*'s slot is grayed, or nil when this run offers it. Where several reasons
  /// hold, the first in this order wins: an older run, then on a row whose action
  /// *action* is not offered on the labels of those it is, then the offer rule's cause or
  /// reason, nothing to act on, a clear; a waiting or running job, which has no record yet,
  /// says it waits.
  func reason(for action: ActionInfo) -> String? {
    if hasNewerJob { return PaneReason.olderRun(row.title) }
    guard let record else { return PaneReason.untilFinished }
    // An offer rule reads the values of a row it is offered on, so never another's.
    guard action.offeredOn.contains(record.action) else {
      return PaneReason.onlyOn(labels(of: action.offeredOn))
    }
    if !Offer.offers(action, after: record) { return Offer.grayedReason(action, after: record) }
    if record.record == nil && !action.offerWithoutRecord { return PaneReason.changedNothing }
    return itemCleared ? PaneReason.cleared(row.title, again: run?.againLabel) : nil
  }

  /// The labels of the actions *names*, in button order, then any the manifest does not
  /// list, by name.
  func labels(of names: [String]) -> [String] {
    let listed = actions.map(\.name)
    let ordered = listed.filter(names.contains) + names.filter { !listed.contains($0) }
    return ordered.map { RunDetails.label(ofAction: $0, in: actions) }
  }
}
