// How the pane's button row breaks into lines: each button keeps its full width, and one
// that would run past the pane's edge starts a new line, so no label is cut off.

/// Line breaking for a row of fixed-width items.
public enum RowWrap {
  /// The indexes of *widths*, grouped into lines no wider than *available*, in order, with
  /// *spacing* between neighbors on a line. An item wider than *available* gets its own.
  public static func lines(widths: [Double], available: Double, spacing: Double) -> [[Int]] {
    var lines: [[Int]] = []
    var current: [Int] = []
    var used = 0.0
    for (index, width) in widths.enumerated() {
      let needed = current.isEmpty ? width : used + spacing + width
      if !current.isEmpty && needed > available {
        lines.append(current)
        current = [index]
        used = width
      } else {
        current.append(index)
        used = needed
      }
    }
    if !current.isEmpty { lines.append(current) }
    return lines
  }
}
