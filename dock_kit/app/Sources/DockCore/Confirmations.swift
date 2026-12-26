import Foundation

/// The texts of the window's confirmation sheets. An action's own text comes from its
/// manifest; stopping and removing are the kit's, worded for any tool.
public enum Confirmations {
  /// The item-name field a manifest's confirmation may name.
  static let itemField = "{item_name}"
  /// The picked-file basename field a `pick_file` action's confirmation may name.
  static let fileField = "{file_name}"

  /// The manifest's confirmation for *info*, filled with *itemName* and optional
  /// *fileName*, or nil when the action runs without one. `{{` and `}}` read as single
  /// braces, as the manifest writes them.
  public static func action(
    _ info: ActionInfo, itemName: String, fileName: String? = nil
  ) -> String? {
    guard let template = info.confirm else { return nil }
    return fill(template, itemName: itemName, fileName: fileName)
  }

  /// The sheet before a running job is stopped.
  public static func stop(itemName: String, label: String) -> String {
    "Stop \(label) on \(itemName)? It is asked to stop, and given time to finish the step in hand."
  }

  /// The sheet before a waiting job is removed from the queue.
  public static func remove(itemName: String, label: String) -> String {
    "Remove \(label) on \(itemName) from the queue? It has not started, so nothing has changed."
  }

  /// *template* with its fields filled, in one pass from the left, so a brace in the item's
  /// or file's name is never read as a field. A brace that starts no field passes through
  /// as written.
  static func fill(_ template: String, itemName: String, fileName: String? = nil) -> String {
    var out = ""
    var rest = Substring(template)
    while let first = rest.first {
      if rest.hasPrefix("{{") || rest.hasPrefix("}}") {
        out.append(first)
        rest = rest.dropFirst(2)
      } else if rest.hasPrefix(itemField) {
        out += itemName
        rest = rest.dropFirst(itemField.count)
      } else if let fileName, rest.hasPrefix(fileField) {
        out += fileName
        rest = rest.dropFirst(fileField.count)
      } else {
        out.append(first)
        rest = rest.dropFirst()
      }
    }
    return out
  }
}

/// Which actions a finished job offers.
public enum Offer {
  /// The actions offered after *record*: nothing unless the row is its item's newest, since
  /// the tool acts on an item's newest run (an undo reverses the newest run, not the one on
  /// an older row), and nothing for an action without `offer_without_record` unless the row
  /// left a record, since a job with none changed nothing a follow-up could act on (a
  /// stopped run with a record keeps its actions). Then, in button order, every other action
  /// that lists the row's action in its `offered_on` (`run` alone by default) and whose
  /// offer rule holds: an action with no rule is always offered, and one with a rule only
  /// when the row's value is a whole number above it.
  public static func actions(
    for record: HistoryRecord, isNewestForItem: Bool, in actions: [ActionInfo]
  ) -> [ActionInfo] {
    guard isNewestForItem else { return [] }
    return actions.filter {
      !$0.isGlobal
        && (record.record != nil || $0.offerWithoutRecord)
        && $0.offeredOn.contains(record.action)
        && offers($0, after: record)
    }
  }

  /// Whether *action*'s rule holds on *record*, a row it is offered on: never the run
  /// itself, always one with no rule, and otherwise only when the row's value is a whole
  /// number above it.
  static func offers(_ action: ActionInfo, after record: HistoryRecord) -> Bool {
    guard action.name != ActionInfo.run else { return false }
    guard let rule = action.offerWhen else { return true }
    return exceeds(record, field: rule.field, above: rule.above)
  }

  /// The hover reason when *action*'s rule fails on *record*: the first `because` whose
  /// field is a whole number above its bound, else the rule's reason, else notOffered.
  static func grayedReason(_ action: ActionInfo, after record: HistoryRecord) -> String {
    let rule = action.offerWhen
    let cause = rule?.because.first { exceeds(record, field: $0.field, above: $0.above) }
    return cause?.reason ?? rule?.reason ?? PaneReason.notOffered
  }

  /// Whether *record*'s value *field* is a whole number above *above*.
  static func exceeds(_ record: HistoryRecord, field: String, above: Int) -> Bool {
    guard let value = record.values[field].flatMap({ Int($0) }) else { return false }
    return value > above
  }
}
