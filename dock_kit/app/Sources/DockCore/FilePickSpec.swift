import Foundation

/// An action's file-picker prompt, allowed extensions, and item-containment rule when it
/// asks the user for a file before queueing (`pick_file` in the manifest).
public struct FilePickSpec: Equatable, Sendable, Decodable {
  /// Allowed file extensions, lowercase without a leading dot (for example `["jpg", "png"]`).
  public let extensions: [String]
  /// The picker's prompt text.
  public let prompt: String
  /// Whether the picker opens inside the run's item folder and requires the chosen file to
  /// stay inside it (`in_item` in the manifest; defaults to `false`).
  public let inItem: Bool

  enum CodingKeys: String, CodingKey {
    case extensions, prompt
    case inItem = "in_item"
  }

  public init(extensions: [String], prompt: String, inItem: Bool = false) {
    self.extensions = extensions
    self.prompt = prompt
    self.inItem = inItem
  }

  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    self.init(
      extensions: try keyed.decode([String].self, forKey: .extensions),
      prompt: try keyed.decode(String.self, forKey: .prompt),
      inItem: try keyed.decodeIfPresent(Bool.self, forKey: .inItem) ?? false)
  }
}
