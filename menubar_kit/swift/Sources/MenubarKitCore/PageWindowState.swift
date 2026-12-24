// Pure lifecycle state machine for the tray's single status window and its Dock icon policy,
// plus window title formatting.
import Foundation

/// Whether the tray app currently appears in the Dock and Command-Tab switcher.
public enum DockPolicy: Equatable, Sendable {
  case accessory
  case regular
}

/// What the tray's status window is currently showing.
public enum PageWindowPhase: Equatable, Sendable {
  case closed
  case showing(path: String)
  case missing(path: String)
}

/// Result of an open or close transition.
public struct PageWindowTransition: Equatable, Sendable {
  /// Non-nil only when the app's activation policy must change.
  public let dockPolicyChanged: DockPolicy?
  /// The window's new phase.
  public let phase: PageWindowPhase

  public init(dockPolicyChanged: DockPolicy?, phase: PageWindowPhase) {
    self.dockPolicyChanged = dockPolicyChanged
    self.phase = phase
  }
}

/// Tracks the single status window's open/missing/closed phase and Dock activation policy.
public struct PageWindowState: Equatable, Sendable {
  public private(set) var phase: PageWindowPhase = .closed
  public private(set) var dockPolicy: DockPolicy = .accessory

  public init() {}

  /// Open or navigate the window to `path`.
  public mutating func open(path: String, fileExists: Bool) -> PageWindowTransition {
    let nextPhase: PageWindowPhase = fileExists ? .showing(path: path) : .missing(path: path)
    phase = nextPhase
    if dockPolicy != .regular {
      dockPolicy = .regular
      return PageWindowTransition(dockPolicyChanged: .regular, phase: nextPhase)
    }
    return PageWindowTransition(dockPolicyChanged: nil, phase: nextPhase)
  }

  /// Update the phase when the watched file appears or disappears while the window is open.
  public mutating func fileAvailabilityChanged(exists: Bool) -> PageWindowPhase {
    switch phase {
    case .closed:
      return .closed
    case .showing(let path), .missing(let path):
      let next: PageWindowPhase = exists ? .showing(path: path) : .missing(path: path)
      phase = next
      return next
    }
  }

  /// Close the window and return the app to menu-bar-only mode.
  public mutating func close() -> PageWindowTransition {
    phase = .closed
    if dockPolicy != .accessory {
      dockPolicy = .accessory
      return PageWindowTransition(dockPolicyChanged: .accessory, phase: .closed)
    }
    return PageWindowTransition(dockPolicyChanged: nil, phase: .closed)
  }
}

/// Formats the status window's title bar text.
public enum PageWindowTitle {
  /// Returns `<appName>: <pageTitle>` (or `<appName>` alone when they match), falling back
  /// to the file's basename when `pageTitle` is nil or blank.
  public static func format(appName: String, pageTitle: String?, filePath: String) -> String {
    let trimmed = pageTitle?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    let detail = trimmed.isEmpty ? URL(fileURLWithPath: filePath).lastPathComponent : trimmed
    if detail == appName {
      return appName
    }
    return "\(appName): \(detail)"
  }
}
