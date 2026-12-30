// The app itself: its delegate, its one window, and its settings.
//
// Excluded from coverage as a real-host seam: it reads the settings file and wires AppKit's
// events to StatusModel. Which settings file, and what an incoming URL means, are
// DockCore's (`SettingsTrust`, `LaunchOptions`, `IncomingURL`), tested there; the
// signature check behind the settings is `CodeSeal`'s.
import AppKit
import CryptoKit
import DockCore
import SwiftUI

/// The Dock app: one window, titled by the settings, over the delegate's model, and the
/// Settings window.
public struct DockApp: App {
  @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

  public init() {}

  public var body: some Scene {
    Window(delegate.title, id: MainWindow.id) {
      if let model = delegate.model {
        MainWindow(model: model)
      } else {
        Text(delegate.problem ?? "")
          .padding(24)
          .frame(minWidth: 420, minHeight: 120)
      }
    }
    // The standard Settings scene: the app menu's Settings item and Command-comma.
    Settings {
      if let model = delegate.model {
        SettingsView(model: model)
      }
    }
  }
}

/// The app's delegate: the activation policy, items dropped on the Dock icon, the runner's
/// hand-off URLs, and the notification permission's re-check on each activation.
@MainActor
public final class AppDelegate: NSObject, NSApplicationDelegate {
  /// The model, or nil when the settings could not be read.
  let model: StatusModel?
  /// Why the settings could not be read, or nil.
  let problem: String?

  override public convenience init() {
    self.init(loaded: SettingsFile.load())
  }

  /// A delegate over *loaded*, the settings or why they could not be read; DockLiveTests
  /// hand it settings of their own.
  init(loaded: Result<AppSettings, SettingsFile.Failure>) {
    switch loaded {
    case .success(let settings):
      model = StatusModel(settings: settings)
      problem = nil
    case .failure(let failure):
      model = nil
      problem = failure.message
    }
    super.init()
  }

  /// The window's title: the tool's display name.
  var title: String { model?.settings.displayName ?? "" }

  /// A regular app, with a Dock icon and a menu bar, even when started outside a bundle;
  /// its shorter tooltip delay; and the handlers for URL and open-documents Apple events,
  /// installed before launch ends so the event that launched the app is not missed.
  public func applicationWillFinishLaunching(_ notification: Notification) {
    NSApp.setActivationPolicy(.regular)
    // Registered before any window draws, so AppKit's tooltips read it.
    UserDefaults.standard.register(defaults: ToolTipDelay.registeredDefaults)
    // Both replace NSApplication's own handlers. Under SwiftUI's lifecycle those also route
    // the event to the one `Window` scene, which "opens" it, and opening an open `Window`
    // blanks and redraws it (see `WindowFront`). Here each event arrives exactly once.
    let events = NSAppleEventManager.shared()
    events.setEventHandler(
      self, andSelector: #selector(handleGetURL(_:withReplyEvent:)),
      forEventClass: AEEventClass(kInternetEventClass), andEventID: AEEventID(kAEGetURL))
    events.setEventHandler(
      self, andSelector: #selector(handleOpenDocuments(_:withReplyEvent:)),
      forEventClass: AEEventClass(kCoreEventClass), andEventID: AEEventID(kAEOpenDocuments))
  }

  public func applicationDidFinishLaunching(_ notification: Notification) {
    model?.start()
  }

  /// The runner's `<scheme>://finished/<job id>`, or the Quick Action's
  /// `<scheme>://show/<job id>`, as a URL Apple event. What its text means
  /// is DockCore's; each event and its class are logged, the text itself privately.
  @objc func handleGetURL(
    _ event: NSAppleEventDescriptor, withReplyEvent reply: NSAppleEventDescriptor
  ) {
    let text = event.paramDescriptor(forKeyword: AEKeyword(keyDirectObject))?.stringValue
    let urls = IncomingURL.urls(fromEventText: text)
    let rawHost = urls.first?.host(percentEncoded: true)
    let host: String =
      switch rawHost {
      case IncomingURL.finishedHost, IncomingURL.showHost: rawHost ?? "none"
      case nil: "none"
      default: "other"
      }
    Log.window.notice(
      "URL event arrived: host \(host, privacy: .public), app hidden \(NSApp.isHidden), active \(NSApp.isActive)"
    )
    Log.handoff.info(
      "URL event received: host \(host, privacy: .public), \(text ?? "", privacy: .private)")
    guard let model else {
      Log.handoff.error("URL event dropped: the settings could not be read")
      return
    }
    let kind = Self.describe(urls, settings: model.settings)
    Log.handoff.info("URL event is \(kind, privacy: .public)")
    model.receiveURLEvent(urls)
  }

  /// The class of an incoming URL event, for the log: a job id, never a path.
  private static func describe(_ urls: [URL], settings: AppSettings) -> String {
    switch IncomingURL.classifyURLEvent(urls, settings: settings) {
    case .items(let items): return "items (\(items.count))"
    case .finished(let jobID): return "finished \(jobID)"
    case .show(let jobID): return "show \(jobID)"
    case .ignored: return "ignored"
    }
  }

  /// Items dropped on the Dock icon, as an open-documents Apple event: its direct object is
  /// a list of file URLs (a single item is coerced to a list of one). What their text means
  /// is DockCore's; the count is logged, never a path.
  @objc func handleOpenDocuments(
    _ event: NSAppleEventDescriptor, withReplyEvent reply: NSAppleEventDescriptor
  ) {
    let list = event.paramDescriptor(forKeyword: AEKeyword(keyDirectObject))?
      .coerce(toDescriptorType: DescType(typeAEList))
    let texts = Self.fileURLTexts(list)
    let urls = IncomingURL.urls(fromFileURLTexts: texts)
    Log.window.notice(
      "Open event arrived: \(urls.count) item(s), app hidden \(NSApp.isHidden), active \(NSApp.isActive)"
    )
    model?.receive(urls)
  }

  /// Each list item's `typeFileURL` coercion as text, nil where an item will not coerce.
  /// Apple event lists count from 1. The text is the coercion's bytes, the URL as UTF-8:
  /// `stringValue` gives nil for a `typeFileURL` descriptor, since no text coercion exists.
  private static func fileURLTexts(_ list: NSAppleEventDescriptor?) -> [String?] {
    guard let list, list.numberOfItems > 0 else { return [] }
    return (1...list.numberOfItems).map { index in
      guard let item = list.atIndex(index)?.coerce(toDescriptorType: DescType(typeFileURL))
      else { return nil }
      return String(bytes: item.data, encoding: .utf8)
    }
  }

  /// Closing the window leaves the app running, so a drop on its Dock icon still queues and
  /// a click on the icon reopens the window.
  public func applicationShouldTerminateAfterLastWindowClosed(
    _ sender: NSApplication
  ) -> Bool {
    false
  }

  /// The permission may have changed in System Settings while the app was in back; the
  /// badge is set again once it is read, since macOS shows it only while the app may badge.
  public func applicationDidBecomeActive(_ notification: Notification) {
    guard let model else { return }
    model.hold {
      await model.notifier.syncPermission()
      model.setBadge()
    }
  }

  /// A click on the Dock icon with the window closed brings it back.
  public func applicationShouldHandleReopen(
    _ sender: NSApplication, hasVisibleWindows flag: Bool
  ) -> Bool {
    if !flag { model?.openWindow?() }
    return true
  }

  public func applicationWillTerminate(_ notification: Notification) {
    model?.stop()
  }
}

/// Reads the settings the install bakes into the bundle, behind the bundle's own signature
/// in a release build, or, for a debug run from the build folder with no bundled file, the
/// file `--settings` names (``SettingsTrust/choose(isRelease:seal:bundled:arguments:)``).
enum SettingsFile {
  /// Why the settings could not be read.
  struct Failure: Error {
    let message: String
  }

  /// The failure when the chosen file cannot be opened as a regular file, or, in a release
  /// build, is a link.
  static let unreadableMessage = "The settings file could not be read; reinstall it."
  /// The failure when the chosen file is past ``SettingsTrust/maxBytes``.
  static let oversizeMessage =
    "The settings file is larger than \(SettingsTrust.maxBytes) bytes; reinstall it."

  /// Whether this is a release build, the one the install signs. SwiftPM defines `DEBUG`
  /// in its debug configuration only, and the install builds `-c release`.
  #if DEBUG
    static let isRelease = false
  #else
    static let isRelease = true
  #endif

  /// The settings this process runs from, or why they could not be read. `Bundle.main`'s
  /// resource is only a candidate: copied out of its bundle, the executable's own folder
  /// is its "bundle", so a release build checks its signature first (``CodeSeal``).
  static func load() -> Result<AppSettings, Failure> {
    let bundled = Bundle.main.url(
      forResource: SettingsTrust.resourceName, withExtension: nil)?.path
    let seal = isRelease ? bundled.map(CodeSeal.ofSelf) ?? .unchecked : .unchecked
    return load(
      bundled: bundled, arguments: CommandLine.arguments, isRelease: isRelease, seal: seal)
  }

  /// The settings in the file ``SettingsTrust/choose(isRelease:seal:bundled:arguments:)``
  /// picks, when ``SettingsTrust/admits(name:isRelease:seal:)`` takes them, or why not.
  /// The file is read once (``bytes(at:isRelease:)``), and only those bytes are decoded,
  /// once ``SettingsTrust/accepts(digest:isRelease:seal:)`` finds them to be the ones the
  /// signature seals: a file renamed into the bundle after the signature check is refused.
  static func load(
    bundled: String?, arguments: [String], isRelease: Bool, seal: SettingsTrust.Seal
  ) -> Result<AppSettings, Failure> {
    let choice = SettingsTrust.choose(
      isRelease: isRelease, seal: seal, bundled: bundled, arguments: arguments)
    let data: Data
    switch choice {
    case .refused(let message): return .failure(Failure(message: message))
    case .read(let chosen):
      switch bytes(at: chosen, isRelease: isRelease) {
      case .failure(let failure): return .failure(failure)
      case .success(let read): data = read
      }
    }
    let digest = Data(SHA256.hash(data: data))
    guard SettingsTrust.accepts(digest: digest, isRelease: isRelease, seal: seal) else {
      return .failure(Failure(message: SettingsTrust.unsealedMessage))
    }
    let settings: AppSettings
    do {
      settings = try JSONDecoder().decode(AppSettings.self, from: data)
    } catch {
      return .failure(Failure(message: "The settings could not be read: \(error)"))
    }
    guard SettingsTrust.admits(name: settings.name, isRelease: isRelease, seal: seal) else {
      return .failure(Failure(message: SettingsTrust.unsealedMessage))
    }
    let resolved = settings.resolvingRuntime(
      directoryExists: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
      },
      isExecutable: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir)
          && !isDir.boolValue
          && FileManager.default.isExecutableFile(atPath: path)
      },
      fileExists: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && !isDir.boolValue
      })
    switch resolved {
    case .success(let ready):
      return .success(ready)
    case .failure(let error):
      return .failure(Failure(message: error.message))
    }
  }

  /// The bytes of the regular file at *path*, read once and no further than one byte past
  /// ``SettingsTrust/maxBytes``, or why not. A release build opens it without following
  /// a final link, so the bytes are the file the bundle holds, not one a link points at.
  static func bytes(at path: String, isRelease: Bool) -> Result<Data, Failure> {
    let flags = isRelease ? O_NOFOLLOW : 0
    guard let data = RecordFile.open(path, flags: flags, maxBytes: SettingsTrust.maxBytes)
    else { return .failure(Failure(message: unreadableMessage)) }
    guard data.count <= SettingsTrust.maxBytes else {
      return .failure(Failure(message: oversizeMessage))
    }
    return .success(data)
  }
}
