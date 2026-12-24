import Foundation
import Testing

@testable import MenubarKitCore

/// The instant `text`, an ISO 8601 time with its offset.
private func instant(_ text: String) -> Date {
  ISO8601DateFormatter().date(from: text) ?? .distantPast
}

/// A calendar of `identifier`, `seconds` east of UTC.
private func calendar(
  _ identifier: Calendar.Identifier = .gregorian, secondsFromGMT seconds: Int = 0
) -> Calendar {
  var calendar = Calendar(identifier: identifier)
  if let zone = TimeZone(secondsFromGMT: seconds) { calendar.timeZone = zone }
  return calendar
}

/// `date` as a status row shows it, read at `now` on `calendar` (UTC by default).
private func shown(_ date: String, now: String, calendar: Calendar = calendar()) -> String {
  StatusTime.text(instant(date), now: instant(now), calendar: calendar)
}

@Test(arguments: [
  ("2021-11-24T14:15:00Z", "2:15 PM"),
  ("2021-11-24T00:05:00Z", "12:05 AM"),
  ("2021-11-24T12:00:00Z", "12:00 PM"),
  ("2021-11-24T09:07:00Z", "9:07 AM"),
])
func aTimeTheSameDayShowsTheClockAlone(date: String, text: String) {
  #expect(shown(date, now: "2021-11-24T23:59:00Z") == text)
}

@Test func theDayBeforeSaysYesterday() {
  #expect(shown("2021-11-23T14:15:00Z", now: "2021-11-24T00:01:00Z") == "yesterday 2:15 PM")
}

@Test(arguments: [
  ("2021-11-22T14:15:00Z", "Nov 22 2:15 PM"),
  ("2021-01-02T03:04:00Z", "Jan 2 3:04 AM"),
  ("2020-12-31T23:59:00Z", "Dec 31 11:59 PM"),
])
func anOlderDayShowsItsMonthAndDay(date: String, text: String) {
  #expect(shown(date, now: "2021-11-24T08:00:00Z") == text)
}

@Test func aTimeInTheFutureShowsItsClockAsForToday() {
  #expect(shown("2021-11-26T14:15:00Z", now: "2021-11-24T08:00:00Z") == "2:15 PM")
}

@Test func theDayIsTheCalendarsOwn() {
  // 03:00 UTC is 22:00 the evening before, five hours west.
  let west = calendar(secondsFromGMT: -5 * 3600)
  #expect(
    shown("2021-11-24T03:00:00Z", now: "2021-11-24T08:00:00Z", calendar: west)
      == "yesterday 10:00 PM")
}

@Test func aHebrewThirteenthMonthShowsItsGregorianMonthAndDay() {
  // 2021-08-20 falls in Elul, the Hebrew calendar's month 13: the names have twelve.
  #expect(
    shown("2021-08-20T14:15:00Z", now: "2021-08-24T08:00:00Z", calendar: calendar(.hebrew))
      == "Aug 20 2:15 PM")
}

@Test(arguments: [Calendar.Identifier.islamic, .persian, .chinese, .ethiopicAmeteMihret])
func aNonGregorianCalendarShowsTheGregorianMonthAndDay(identifier: Calendar.Identifier) {
  #expect(
    shown("2021-11-22T14:15:00Z", now: "2021-11-24T08:00:00Z", calendar: calendar(identifier))
      == "Nov 22 2:15 PM")
}
