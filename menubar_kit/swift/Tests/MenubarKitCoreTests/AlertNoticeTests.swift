import Foundation
import MenubarKitCore
import Testing

@Suite("AlertNotice")
struct AlertNoticeTests {
  @Test("NotificationsPermissionFile paths derive from directory or sibling file")
  func permissionFilePaths() {
    #expect(
      NotificationsPermissionFile.path(in: "/tmp/state")
        == "/tmp/state/app-notifications.json"
    )
    #expect(
      NotificationsPermissionFile.path(beside: "/tmp/state/status.json")
        == "/tmp/state/app-notifications.json"
    )
  }

  @Test("NotificationsPermissionFile encodes allowed flag as JSON with trailing newline")
  func permissionFileEncode() throws {
    let allowedData = NotificationsPermissionFile.encode(allowed: true)
    #expect(String(bytes: allowedData, encoding: .utf8) == "{\"allowed\": true}\n")
    let allowedObj = try JSONSerialization.jsonObject(with: allowedData) as? [String: Any]
    #expect(allowedObj?["allowed"] as? Bool == true)

    let deniedData = NotificationsPermissionFile.encode(allowed: false)
    #expect(String(bytes: deniedData, encoding: .utf8) == "{\"allowed\": false}\n")
    let deniedObj = try JSONSerialization.jsonObject(with: deniedData) as? [String: Any]
    #expect(deniedObj?["allowed"] as? Bool == false)
  }

  @Test("AlertNotice paths derive from directory or sibling file")
  func noticePaths() {
    #expect(AlertNotice.path(in: "/tmp/state") == "/tmp/state/alert-notice.json")
    #expect(
      AlertNotice.path(beside: "/tmp/state/status.json") == "/tmp/state/alert-notice.json"
    )
  }

  @Test("AlertNotice parses valid JSON up to maxBytes")
  func parseValidNotice() {
    let raw = Data(#"{"id":"abc123","title":"example","message":"something happened"}"#.utf8)
    let notice = AlertNotice.parse(raw)
    #expect(notice == AlertNotice(id: "abc123", title: "example", message: "something happened"))

    let prefix = #"{"id":"1","title":"t","message":""#
    let suffix = #""}"#
    let exactMessage = String(
      repeating: "a", count: AlertNotice.maxBytes - prefix.utf8.count - suffix.utf8.count
    )
    let exact = Data((prefix + exactMessage + suffix).utf8)
    #expect(exact.count == AlertNotice.maxBytes)
    #expect(AlertNotice.parse(exact) == AlertNotice(id: "1", title: "t", message: exactMessage))
  }

  @Test("AlertNotice rejects oversized, malformed, or empty-field payloads")
  func rejectInvalidNotices() {
    let oversized = Data(repeating: UInt8(ascii: " "), count: AlertNotice.maxBytes + 1)
    #expect(AlertNotice.parse(oversized) == nil)
    #expect(AlertNotice.parse(Data("not json".utf8)) == nil)
    #expect(AlertNotice.parse(Data(#"{"id":"","title":"t","message":"m"}"#.utf8)) == nil)
    #expect(AlertNotice.parse(Data(#"{"id":"1","title":"","message":"m"}"#.utf8)) == nil)
    #expect(AlertNotice.parse(Data(#"{"id":"1","title":"t","message":""}"#.utf8)) == nil)
    #expect(AlertNotice.parse(Data(#"{"id":"1","title":"t"}"#.utf8)) == nil)
  }

  @Test("AlertURL matches exact scheme and alert host case-insensitively")
  func alertURLMatching() throws {
    let scheme = "sampleapp"
    #expect(AlertURL.isAlert(try #require(URL(string: "sampleapp://alert")), scheme: scheme))
    #expect(AlertURL.isAlert(try #require(URL(string: "SAMPLEAPP://ALERT/")), scheme: "SampleApp"))

    #expect(!AlertURL.isAlert(try #require(URL(string: "sampleapp://alert")), scheme: ""))
    #expect(!AlertURL.isAlert(try #require(URL(string: "https://alert")), scheme: scheme))
    #expect(!AlertURL.isAlert(try #require(URL(string: "sampleapp://other")), scheme: scheme))
    #expect(!AlertURL.isAlert(try #require(URL(string: "sampleapp://alert/extra")), scheme: scheme))
    #expect(!AlertURL.isAlert(try #require(URL(string: "sampleapp://alert?x=1")), scheme: scheme))
    #expect(!AlertURL.isAlert(try #require(URL(string: "sampleapp://alert#frag")), scheme: scheme))
    #expect(!AlertURL.isAlert(try #require(URL(string: "sampleapp://user@alert")), scheme: scheme))
    #expect(!AlertURL.isAlert(try #require(URL(string: "sampleapp://alert:80")), scheme: scheme))
  }

  @Test("AlertURL matches raw event text strictly")
  func alertURLMatchesEventText() {
    #expect(AlertURL.matchesAlert(eventText: "sampleapp://alert", scheme: "sampleapp"))
    #expect(AlertURL.matchesAlert(eventText: "SAMPLEAPP://alert/", scheme: "sampleapp"))
    #expect(!AlertURL.matchesAlert(eventText: nil, scheme: "sampleapp"))
    #expect(!AlertURL.matchesAlert(eventText: "not a url with spaces", scheme: "sampleapp"))
    #expect(!AlertURL.matchesAlert(eventText: "other://alert", scheme: "sampleapp"))
  }
}
