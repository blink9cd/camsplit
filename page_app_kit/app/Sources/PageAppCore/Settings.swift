import Foundation

/// The settings the install bakes into the bundle as `page-app.json`, sealed by the signature.
///
/// The kit's Python half writes them from the client's manifest. They are the whole allowlist:
/// the page can name only an action listed here (or a native action, which never reaches the
/// backend), so a page cannot widen what the app runs. Keys are snake_case and read through
/// explicit coding keys; keys this type does not name (the web root, the document kind) are
/// the install's own and are ignored.
public struct AppSettings: Decodable, Sendable {
  /// The manifest's `name`, the stable id behind the bundle id and the state folder.
  public let name: String
  /// The name the Dock and the window title show.
  public let displayName: String
  /// The interpreter the install checked against the client's floor, substituted for
  /// `{python}` in every command; nil in portable Homebrew bundles.
  public let python: String?
  /// Portable Homebrew runtime metadata; nil in local developer installs.
  public let homebrew: HomebrewSpec?
  /// The backend actions the page may run, by name.
  public let actions: [String: ActionSpec]
  /// The client's own File menu items, shown after Close in this order; none when the key
  /// is absent.
  public let menuItems: [MenuItemSpec]
  /// Whether the app menu includes `Settings…` (`Cmd-,`); false when absent.
  public let settingsMenu: Bool
  /// Lowercase extensions (e.g. `.toml`) that the `open-file` native action may open; empty
  /// when absent.
  public let openFileExtensions: [String]
  /// Declared secrets collected via the native secure sheet; empty when absent.
  public let secrets: [SecretSpec]
  /// Optional declared action exposed as `Preflight / Doctor…` in the app menu.
  public let doctorAction: String?
  /// Document kind handled by the app (`"folder"` or `"file"`); defaults to `"folder"`.
  public let documentKind: String
  /// Title shown for `File > New` (`Cmd-N`); defaults to `"New"` when absent.
  public let newTitle: String
  /// Lowercase extensions (e.g. `.pdf`) accepted for file-document drops and Open With.
  public let acceptExtensions: [String]

  /// The most items a client may add to the File menu.
  static let maxMenuItems = 8
  /// The most extensions `open_file_extensions` may allow.
  static let maxOpenFileExtensions = 16
  /// The most extensions `accept_extensions` may allow.
  static let maxAcceptExtensions = 16
  /// Allowed values for `document_kind`.
  static let allowedDocumentKinds: Set<String> = ["folder", "file"]
  /// The longest extension body (after the leading dot) accepted.
  static let maxExtensionLength = 16

  /// Launchable, script, installer, bundle, and internet-location extensions that
  /// `open_file_extensions` never allows. The kit's Python half holds the same list as
  /// `DENIED_OPEN_FILE_EXTENSIONS`, and a drift test reads this one to hold them equal.
  public static let deniedOpenFileExtensions: [String] = [
    ".action", ".app", ".applescript", ".command", ".dmg", ".inetloc", ".jar", ".mobileconfig",
    ".mpkg", ".pkg", ".py", ".scpt", ".sh", ".terminal", ".webloc", ".workflow",
  ]

  enum CodingKeys: String, CodingKey {
    case name
    case displayName = "display_name"
    case python
    case homebrew
    case actions
    case menuItems = "menu_items"
    case settingsMenu = "settings_menu"
    case openFileExtensions = "open_file_extensions"
    case secrets
    case doctorAction = "doctor_action"
    case documentKind = "document_kind"
    case newTitle = "new_title"
    case acceptExtensions = "accept_extensions"
  }

  /// Decode the settings, refusing an action that takes a native action's name: those are
  /// answered in Swift, so a backend action of the same name could never be reached.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    name = try container.decode(String.self, forKey: .name)
    displayName = try container.decode(String.self, forKey: .displayName)
    python = try container.decodeIfPresent(String.self, forKey: .python)
    homebrew = try container.decodeIfPresent(HomebrewSpec.self, forKey: .homebrew)
    actions = try container.decode([String: ActionSpec].self, forKey: .actions)
    menuItems = try container.decodeIfPresent([MenuItemSpec].self, forKey: .menuItems) ?? []
    settingsMenu = try container.decodeIfPresent(Bool.self, forKey: .settingsMenu) ?? false
    openFileExtensions =
      try container.decodeIfPresent([String].self, forKey: .openFileExtensions) ?? []
    secrets = try container.decodeIfPresent([SecretSpec].self, forKey: .secrets) ?? []
    doctorAction = try container.decodeIfPresent(String.self, forKey: .doctorAction)
    documentKind = try container.decodeIfPresent(String.self, forKey: .documentKind) ?? "folder"
    newTitle = try container.decodeIfPresent(String.self, forKey: .newTitle) ?? "New"
    acceptExtensions =
      try container.decodeIfPresent([String].self, forKey: .acceptExtensions) ?? []
    try validateRuntime(in: container)
    try validateOptions(in: container)
  }

  /// Validate runtime and action declarations after decoding.
  private func validateRuntime(in container: KeyedDecodingContainer<CodingKeys>) throws {
    if python != nil, homebrew != nil {
      throw DecodingError.dataCorruptedError(
        forKey: .homebrew, in: container,
        debugDescription: "settings cannot specify both python and homebrew")
    }
    if python == nil, homebrew == nil {
      throw DecodingError.dataCorruptedError(
        forKey: .python, in: container,
        debugDescription: "settings must specify either python or homebrew")
    }
    if let python, python.isEmpty {
      throw DecodingError.dataCorruptedError(
        forKey: .python, in: container, debugDescription: "python must not be empty")
    }
    if let reserved = actions.keys.sorted().first(where: { NativeAction(rawValue: $0) != nil }) {
      throw DecodingError.dataCorruptedError(
        forKey: .actions, in: container,
        debugDescription: "\(reserved) is a native action and cannot be a backend action")
    }
  }

  /// Validate menu, extension, secret, doctor, and document-kind declarations after decoding.
  private func validateOptions(in container: KeyedDecodingContainer<CodingKeys>) throws {
    if let problem = Self.menuProblem(menuItems) {
      throw DecodingError.dataCorruptedError(
        forKey: .menuItems, in: container, debugDescription: problem)
    }
    if let problem = Self.openFileExtensionsProblem(openFileExtensions) {
      throw DecodingError.dataCorruptedError(
        forKey: .openFileExtensions, in: container, debugDescription: problem)
    }
    if let problem = SecretSpec.secretsProblem(secrets) {
      throw DecodingError.dataCorruptedError(
        forKey: .secrets, in: container, debugDescription: problem)
    }
    if let doctorAction, actions[doctorAction] == nil {
      throw DecodingError.dataCorruptedError(
        forKey: .doctorAction, in: container,
        debugDescription: "doctor_action \(doctorAction) does not name a declared action")
    }
    if !Self.allowedDocumentKinds.contains(documentKind) {
      throw DecodingError.dataCorruptedError(
        forKey: .documentKind, in: container,
        debugDescription: "document_kind must be folder or file")
    }
    let newTitleScalars = newTitle.unicodeScalars
    if !(1...MenuItemSpec.maxTitle).contains(newTitleScalars.count)
      || newTitleScalars.contains(where: isControlOrFormat)
    {
      throw DecodingError.dataCorruptedError(
        forKey: .newTitle, in: container,
        debugDescription: "new_title must be 1 to 40 characters, no control or format ones")
    }
    if let problem = Self.acceptExtensionsProblem(
      acceptExtensions, required: documentKind == "file")
    {
      throw DecodingError.dataCorruptedError(
        forKey: .acceptExtensions, in: container, debugDescription: problem)
    }
  }

  /// Why `extensions` is refused for file-document acceptance, or nil.
  static func acceptExtensionsProblem(_ extensions: [String], required: Bool) -> String? {
    if extensions.count > maxAcceptExtensions {
      return "accept_extensions may hold at most \(maxAcceptExtensions) extensions"
    }
    if extensions.contains(where: { !isWellFormedExtension($0) }) {
      return "each accept_extensions entry must match ^\\.[a-z0-9]{1,16}$"
    }
    if Set(extensions).count != extensions.count {
      return "accept_extensions repeats an extension"
    }
    if required && extensions.isEmpty {
      return "accept_extensions must be non-empty when document_kind is file"
    }
    return nil
  }

  /// Why `extensions` is refused as a whole (too many, malformed, or repeated), or nil.
  static func openFileExtensionsProblem(_ extensions: [String]) -> String? {
    if extensions.count > maxOpenFileExtensions {
      return "open_file_extensions may hold at most \(maxOpenFileExtensions) extensions"
    }
    if extensions.contains(where: { !isWellFormedExtension($0) }) {
      return "each open_file_extensions entry must match ^\\.[a-z0-9]{1,16}$"
    }
    if extensions.contains(where: { deniedOpenFileExtensions.contains($0) }) {
      return "open_file_extensions refuses launchable, script, installer, or bundle extensions"
    }
    if Set(extensions).count != extensions.count {
      return "open_file_extensions repeats an extension"
    }
    return nil
  }

  /// Whether `ext` matches `^\.[a-z0-9]{1,16}$`, checked as ASCII.
  static func isWellFormedExtension(_ ext: String) -> Bool {
    let scalars = ext.unicodeScalars
    guard let first = scalars.first, first == "." else { return false }
    let body = scalars.dropFirst()
    guard (1...maxExtensionLength).contains(body.count) else { return false }
    return body.allSatisfy { isLower($0) || ("0"..."9").contains($0) }
  }

  /// Why a list of menu items is refused as a whole (too many, or an id twice), or nil.
  static func menuProblem(_ items: [MenuItemSpec]) -> String? {
    if items.count > maxMenuItems { return "menu_items may hold at most \(maxMenuItems) items" }
    if Set(items.map(\.item)).count != items.count { return "menu_items repeats an item" }
    let keys = items.map(\.key).filter { !$0.isEmpty }
    if Set(keys).count != keys.count { return "menu_items gives two items the same key" }
    return nil
  }
}

/// One File menu item a client declares: the id its `menu` event carries, the title the
/// menu shows, and its Command-key letter (none when empty).
public struct MenuItemSpec: Decodable, Equatable, Sendable {
  /// The id the page hears, matching `^[a-z][a-z0-9-]{0,31}$` and not a fixed item's.
  public let item: String
  /// The menu title: 1 to 40 characters, no control or format characters.
  public let title: String
  /// One lowercase letter not in ``fixedKeys``, or empty for no key equivalent.
  public let key: String

  /// The longest id and title accepted.
  static let maxID = 32
  static let maxTitle = 40

  /// The fixed menus' own item ids, which no declared item may take. The kit's Python half
  /// holds the same list as `FIXED_MENU_ITEMS`, and a drift test reads this one to hold them
  /// equal.
  public static let fixedItems: [String] = [
    "close", "doctor", "new", "open", "open-recent", "settings",
  ]

  /// The Command-key letters the fixed menus already use (MenuBuilder's app, File, Edit, and
  /// Window menus), which no declared item may take. The kit's Python half holds the same
  /// list as `FIXED_MENU_KEYS`, and a drift test reads this one to hold them equal.
  public static let fixedKeys: [String] = [
    "a", "c", "h", "m", "n", "o", "q", "v", "w", "x", "z",
  ]

  enum CodingKeys: String, CodingKey {
    case item
    case title
    case key
  }

  /// An item as given; decoding holds it to the rules.
  public init(item: String, title: String, key: String) {
    self.item = item
    self.title = title
    self.key = key
  }

  /// Decode an item, refusing an id, title, or key outside the rules.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    item = try container.decode(String.self, forKey: .item)
    title = try container.decode(String.self, forKey: .title)
    key = try container.decode(String.self, forKey: .key)
    if let (field, problem) = problem() {
      throw DecodingError.dataCorruptedError(
        forKey: field, in: container, debugDescription: problem)
    }
  }

  /// The first field outside the rules and why, or nil when the item meets them all.
  func problem() -> (CodingKeys, String)? {
    if !Self.isWellFormedID(item) || Self.fixedItems.contains(item) {
      return (.item, "a menu item id must match ^[a-z][a-z0-9-]{0,31}$ and not be a fixed one")
    }
    let titleScalars = title.unicodeScalars
    let titleFits = (1...Self.maxTitle).contains(titleScalars.count)
    if !titleFits || titleScalars.contains(where: isControlOrFormat) {
      return (.title, "a menu item title must be 1 to 40 characters, no control or format ones")
    }
    let keyScalars = key.unicodeScalars
    if keyScalars.count > 1 || !keyScalars.allSatisfy(isLower) {
      return (.key, "a menu item key must be one letter from a to z, or empty")
    }
    if Self.fixedKeys.contains(key) {
      return (.key, "a menu item key must not be a letter a fixed menu already uses")
    }
    return nil
  }

  /// Whether `id` matches `^[a-z][a-z0-9-]{0,31}$`, checked as ASCII.
  static func isWellFormedID(_ id: String) -> Bool {
    let scalars = id.unicodeScalars
    guard let first = scalars.first, isLower(first), scalars.count <= maxID else { return false }
    return scalars.allSatisfy { isLower($0) || ("0"..."9").contains($0) || $0 == "-" }
  }
}

/// Whether `scalar` is an ASCII lowercase letter.
private func isLower(_ scalar: Unicode.Scalar) -> Bool {
  ("a"..."z").contains(scalar)
}

/// One backend action: the argv template the app runs, its time limit, and whether the page
/// may stop it.
public struct ActionSpec: Decodable, Sendable {
  /// The placeholder replaced by the baked interpreter.
  public static let pythonToken = "{python}"
  /// The placeholder replaced by the path of the request file written for each run.
  public static let requestToken = "{request}"

  /// The argv template; each placeholder is one whole element, appearing exactly once.
  public let command: [String]
  /// How long a run may take before its process group is killed.
  public let timeoutSeconds: Double
  /// Whether the page offers a Stop for this action.
  public let cancelable: Bool

  enum CodingKeys: String, CodingKey {
    case command
    case timeoutSeconds = "timeout_seconds"
    case cancelable
  }

  /// Decode an action, refusing a template ``buildArgv(_:python:requestPath:)`` could not
  /// fill element for element, and a time limit that is not positive.
  public init(from decoder: any Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    command = try container.decode([String].self, forKey: .command)
    timeoutSeconds = try container.decode(Double.self, forKey: .timeoutSeconds)
    cancelable = try container.decode(Bool.self, forKey: .cancelable)
    if let problem = Self.templateProblem(command) {
      throw DecodingError.dataCorruptedError(
        forKey: .command, in: container, debugDescription: problem)
    }
    if !(timeoutSeconds > 0) {
      throw DecodingError.dataCorruptedError(
        forKey: .timeoutSeconds, in: container,
        debugDescription: "timeout_seconds must be positive")
    }
  }

  /// Why a template is unusable, or nil when each placeholder is one whole element, once.
  ///
  /// A placeholder inside a longer element (`--request={request}`) is refused rather than
  /// substituted: substitution works on whole elements only, so nothing is ever spliced into a
  /// string another program parses.
  static func templateProblem(_ command: [String]) -> String? {
    for token in [pythonToken, requestToken] {
      if command.filter({ $0 == token }).count != 1 {
        return "the command must hold \(token) exactly once, as a whole element"
      }
      if command.contains(where: { $0 != token && $0.contains(token) }) {
        return "\(token) must be a whole element, not part of one"
      }
    }
    return nil
  }
}
