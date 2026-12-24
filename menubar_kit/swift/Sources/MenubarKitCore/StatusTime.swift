import Foundation

/// A status time's wording, in the 12-hour style and the same words in every locale:
/// `2:15 PM` the same day, `yesterday 2:15 PM` the day before, `Nov 22 2:15 PM` before
/// that. The days are Gregorian ones, in `calendar`'s time zone.
public enum StatusTime {
  /// The hours on a 12-hour clock's face.
  private static let hoursOnFace = 12
  /// The day before today, ahead of a status time's clock.
  private static let yesterday = "yesterday"
  /// The clock's mark before noon.
  private static let beforeNoon = "AM"
  /// The clock's mark from noon on.
  private static let afterNoon = "PM"
  /// Each month's short name, January first, so a time's wording needs no locale.
  private static let monthNames = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
  ]

  /// `date` worded at `now`. A date ahead of `now`, from a clock that moved, shows its
  /// clock alone, as for today, never a day that would read as long ago.
  ///
  /// Only `calendar`'s time zone is used: every day, month, and hour is read on the
  /// Gregorian calendar, since the month names are Gregorian, and a user's own calendar
  /// can be Hebrew, whose month 13 has no name among them, or Islamic, whose months would
  /// be named wrong.
  public static func text(_ date: Date, now: Date, calendar user: Calendar) -> String {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = user.timeZone
    let time = clock(date, calendar: calendar)
    if date >= now || calendar.isDate(date, inSameDayAs: now) { return time }
    if let dayBefore = calendar.date(byAdding: .day, value: -1, to: now),
      calendar.isDate(date, inSameDayAs: dayBefore)
    {
      return "\(yesterday) \(time)"
    }
    // A Gregorian month runs 1 to 12, the names' index plus one.
    let month = monthNames[calendar.component(.month, from: date) - 1]
    return "\(month) \(calendar.component(.day, from: date)) \(time)"
  }

  /// `date`'s clock: hour without a leading zero, two-digit minute, and the noon mark.
  private static func clock(_ date: Date, calendar: Calendar) -> String {
    let hour = calendar.component(.hour, from: date)
    let minute = calendar.component(.minute, from: date)
    let face = hour % hoursOnFace == 0 ? hoursOnFace : hour % hoursOnFace
    let mark = hour < hoursOnFace ? beforeNoon : afterNoon
    return String(format: "%d:%02d %@", face, minute, mark)
  }
}
