import Foundation

/// The cause of a problem whose source names none, made from the row's text.
public enum Cause {
  /// `text` without what changes by itself: an elapsed age or duration ("36 hours ago", "for
  /// 3 days", "3 h 5 min") and the time an answer was read ("As of 3:30 PM: "). Everything
  /// else is kept, a run id, a date, a clock time, an exit code, and a count among them, since
  /// those tell one failure from the next. What is left reads as one line, and may be empty.
  ///
  /// A fallback, not a first choice: a count that moves by itself ("2,921 of 3,000") or a day
  /// worded relative to today ("yesterday 2:15 PM") is kept too, so a row with one needs a
  /// cause of its own from its writer.
  public static func steady(_ text: String) -> String {
    let steps: [(pattern: String, replacement: String)] = [
      (Pattern.readAt, ""),
      (Pattern.elapsed, "$1"),
      // The marks an age leaves behind: an empty pair of brackets, then a gap before a mark.
      (#"\(\s*\)"#, ""),
      (#"\s+"#, " "),
      (#" (?=[,;:.)])"#, ""),
    ]
    let steadied = steps.reduce(text) { line, step in
      line.replacingOccurrences(
        of: step.pattern, with: step.replacement, options: [.regularExpression, .caseInsensitive])
    }
    return steadied.trimmingCharacters(in: .whitespaces)
  }

  /// What `steady` takes out, as ICU patterns matched without regard to case.
  private enum Pattern {
    /// A unit that is a word of its own, so an amount before it can only be a duration.
    private static let longUnit =
      "(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)"
    /// A one-letter unit, which reads as a duration only beside a word that says so: a
    /// "bucket 3d" is a name.
    private static let shortUnit = "[smhdw]"
    /// A number standing alone, not the end of a stamp, a version, or an id.
    private static let number = #"(?<![\w.,:/#$-])\d[\d,]*(?:\.\d+)?"#
    /// A number and its unit of either kind.
    private static let piece = #"\#(number)\s?(?:\#(longUnit)|\#(shortUnit))(?!\w)"#
    /// One or more of them, as "3 h 5 min" or "1 day, 2 hours".
    private static let chain = #"\#(piece)(?:(?:,\s*|\s+and\s+|\s+)\#(piece))*"#
    /// An amount in words, which is an age only with "ago" or "old" after it.
    private static let worded =
      #"(?<!\w)(?:(?:an?|one|a few|several)\s+\#(longUnit)|(?:a moment|moments))"#
    /// Words that only qualify an amount, and go with it.
    private static let qualifier =
      #"(?:(?<!\w)(?:for|about|around|roughly|nearly|almost|over|more than|less than|at least)\s+|[<>~]=?\s*)"#
    /// Words that say a duration follows, and stay.
    private static let lead = #"(?<!\w)(?:in|within|after|past|last|idle)\s+"#
    /// Words after an age that belong to it.
    private static let trail = #"\s+(?:ago|old)(?!\w)"#

    /// An elapsed time. Its one group is the lead word, which is kept.
    static let elapsed = [
      #"\#(qualifier)*(?:\#(chain)|\#(worded))\#(trail)"#,
      #"\#(number)-\#(longUnit)-old(?!\w)"#,
      #"(?<!\w)just now(?!\w)"#,
      #"\#(qualifier)*\#(chain)(?=\s+(?:since|after)(?!\w))"#,
      #"(\#(lead))\#(qualifier)*\#(chain)"#,
      #"\#(qualifier)+\#(chain)"#,
      #"(?:\#(piece)\s+)*\#(number)\s?\#(longUnit)(?!\w)(?:\s+\#(piece))*"#,
    ].joined(separator: "|")

    /// A clock time or a date and time, as `StatusTime.text` and the tools' stamps write one.
    private static let moment =
      #"(?:an earlier check|\d{4}-\d\d-\d\d[T ]\d\d:\d\d[\w:.+-]*(?: UTC)?"#
      + #"|(?:yesterday |[a-z]{3} \d{1,2} )?\d{1,2}:\d\d(?: ?[ap]m)?)(?!\w)"#
    /// When an answer was read, before the answer ("As of 3:30 PM: ") or after it (", as of
    /// 2:15 PM"). "As of build 12" is no time, and stays.
    static let readAt = #",?\s*(?<!\w)as of \#(moment)(?::\s)?"#
  }
}
