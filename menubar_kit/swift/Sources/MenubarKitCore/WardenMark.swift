import CoreGraphics

/// One step of a warden shape's outline: a line to a point, or a cubic curve through two
/// control points to its end.
public enum WardenStep: Equatable, Sendable {
  case line(CGPoint)
  case curve(CGPoint, CGPoint, CGPoint)
}

/// A closed outline on the warden grid: a start point, then its steps.
public struct WardenShape: Equatable, Sendable {
  public let start: CGPoint
  public let steps: [WardenStep]

  /// A shape from its start and steps.
  public init(start: CGPoint, steps: [WardenStep]) {
    self.start = start
    self.steps = steps
  }

  /// The outline as a path, closed back to the start.
  public var path: CGPath {
    let path = CGMutablePath()
    path.move(to: start)
    for step in steps {
      switch step {
      case .line(let end): path.addLine(to: end)
      case .curve(let first, let second, let end):
        path.addCurve(to: end, control1: first, control2: second)
      }
    }
    path.closeSubpath()
    return path
  }
}

/// The warden family's frame: the cracked shield every warden's mark shares, on a 24-unit
/// grid with y running down. Each warden passes only its own sign (`WardenSign`), drawn
/// between the cracks.
///
/// `WardenMarkTests` pins each constant, so changing one without its pin fails there.
/// The shield is filled and both cracks (strokes) are cut out of it; `WardenMarkDrawing`
/// draws it as a template.
public enum WardenMark {
  /// The grid's side.
  public static let grid: CGFloat = 24
  /// The family's shield: a peaked top, straight sides, curving to a point below.
  public static let shield = WardenShape(
    start: CGPoint(x: 12, y: 1.5),
    steps: [
      .line(CGPoint(x: 20.5, y: 4.6)),
      .line(CGPoint(x: 20.5, y: 11)),
      .curve(CGPoint(x: 20.5, y: 16.2), CGPoint(x: 17, y: 20.1), CGPoint(x: 12, y: 22.5)),
      .curve(CGPoint(x: 7, y: 20.1), CGPoint(x: 3.5, y: 16.2), CGPoint(x: 3.5, y: 11)),
      .line(CGPoint(x: 3.5, y: 4.6)),
    ])
  /// The family's cracks, short enough to stop at the sign: open polylines cut out of the
  /// shield, the upper one first.
  public static let cracks: [[CGPoint]] = [
    [CGPoint(x: 13.2, y: 0.5), CGPoint(x: 10.8, y: 4.0), CGPoint(x: 12.2, y: 5.9)],
    [CGPoint(x: 11.8, y: 16.3), CGPoint(x: 13.4, y: 18.6), CGPoint(x: 11.8, y: 23.5)],
  ]
  /// The width of each crack's cut, and of every stroke a sign cuts.
  public static let crackWidth: CGFloat = 1.7
  /// A crack's ends: round.
  public static let crackCap: CGLineCap = .round
  /// A crack's bends: round.
  public static let crackJoin: CGLineJoin = .round

  /// `points` as an open path: a crack is a stroke, never an area.
  public static func crackPath(_ points: [CGPoint]) -> CGPath {
    let path = CGMutablePath()
    path.addLines(between: points)
    return path
  }
}

/// A warden's own sign, drawn between the frame's cracks, such as a die or code brackets.
/// Paths are on the frame's grid. Every cut is made after the shield is filled, and every
/// fill-back after every cut.
public protocol WardenSign: Sendable {
  /// Open paths cut out of the shield as strokes in the cracks' width, caps and joins.
  var cutStrokes: [CGPath] { get }
  /// Closed paths cut out of the shield.
  var cutAreas: [CGPath] { get }
  /// Closed paths filled back after every cut, such as a die's pips.
  var fillBacks: [CGPath] { get }
}
