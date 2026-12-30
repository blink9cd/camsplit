import Foundation

/// The permission file through which a menu-bar app tells a background producer whether
/// it may post native notifications: the producer hands off an alert only when it reads
/// `{"allowed": true}`.
public enum NotificationsPermissionFile {
  /// The file's name inside the app's state directory.
  public static let fileName = "app-notifications.json"

  /// The permission file's path inside `directory`.
  public static func path(in directory: String) -> String {
    URL(fileURLWithPath: directory, isDirectory: true)
      .appendingPathComponent(fileName)
      .path
  }

  /// The permission file's path beside another state `file`.
  public static func path(beside file: String) -> String {
    path(in: URL(fileURLWithPath: file).deletingLastPathComponent().path)
  }

  /// The file's encoded JSON bytes for `allowed`.
  public static func encode(allowed: Bool) -> Data {
    Data("{\"allowed\": \(allowed)}\n".utf8)
  }
}

/// One alert notice written by a background producer for the app to post as a native
/// notification.
public struct AlertNotice: Equatable, Sendable, Decodable {
  /// The file's name inside the app's state directory.
  public static let fileName = "alert-notice.json"
  /// The largest notice file read; an alert message is at most a few hundred bytes.
  public static let maxBytes = 16 * 1024

  /// Unique identifier for this notice, used as the notification request identifier.
  public let id: String
  /// Notification title.
  public let title: String
  /// Notification body text.
  public let message: String

  /// A notice from its parts.
  public init(id: String, title: String, message: String) {
    self.id = id
    self.title = title
    self.message = message
  }

  /// The notice file's path inside `directory`.
  public static func path(in directory: String) -> String {
    URL(fileURLWithPath: directory, isDirectory: true)
      .appendingPathComponent(fileName)
      .path
  }

  /// The notice file's path beside another state `file`.
  public static func path(beside file: String) -> String {
    path(in: URL(fileURLWithPath: file).deletingLastPathComponent().path)
  }

  /// Decode `data` into a notice, or nil when oversized, malformed, or missing non-empty
  /// required fields.
  public static func parse(_ data: Data) -> AlertNotice? {
    guard data.count <= maxBytes else { return nil }
    guard let notice = try? JSONDecoder().decode(AlertNotice.self, from: data) else {
      return nil
    }
    guard !notice.id.isEmpty, !notice.title.isEmpty, !notice.message.isEmpty else {
      return nil
    }
    return notice
  }
}

/// Pure URL route matcher for `<scheme>://alert` notification hand-off URLs.
public enum AlertURL {
  /// The host of the alert hand-off URL.
  public static let alertHost = "alert"

  /// Whether `url` is exactly `<scheme>://alert` (optionally with a trailing slash),
  /// matching scheme and host case-insensitively with no user, port, query, fragment,
  /// or extra path.
  public static func isAlert(_ url: URL, scheme: String) -> Bool {
    guard !scheme.isEmpty,
      url.scheme?.lowercased() == scheme.lowercased(),
      url.host(percentEncoded: true)?.lowercased() == alertHost,
      url.user == nil, url.password == nil, url.port == nil, url.query == nil,
      url.fragment == nil
    else { return false }
    let path = url.path(percentEncoded: true)
    return path.isEmpty || path == "/"
  }

  /// Whether raw URL event text `text` parses strictly as the `<scheme>://alert`
  /// hand-off URL.
  public static func matchesAlert(eventText text: String?, scheme: String) -> Bool {
    guard let text, let url = URL(string: text, encodingInvalidCharacters: false) else {
      return false
    }
    return isAlert(url, scheme: scheme)
  }
}
