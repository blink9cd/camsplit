import Foundation

/// Why a status document was not read.
public enum DecodeFailure: Error, Equatable, Sendable, CustomStringConvertible {
  /// Not JSON, or JSON that is not an object.
  case notJSON
  /// `format` is missing or is not 1.
  case unsupportedFormat
  /// A format 1 document with a field missing or of the wrong type, named by its path.
  case malformed(field: String)

  public var description: String {
    switch self {
    case .notJSON: return "the status is not JSON"
    case .unsupportedFormat: return "the status is not format 1"
    case .malformed(let field): return "the status has a bad \(field)"
    }
  }
}

/// Reads a status document, refusing any format but 1.
public enum StatusDecode {
  /// The one format this app reads.
  public static let format = 1

  /// The document in *data*, or why it could not be read.
  public static func decode(_ data: Data) -> Result<StatusDocument, DecodeFailure> {
    let decoder = JSONDecoder()
    guard case .object(let fields)? = try? decoder.decode(JSONValue.self, from: data) else {
      return .failure(.notJSON)
    }
    guard fields["format"] == .number(Double(format)) else {
      return .failure(.unsupportedFormat)
    }
    do {
      return .success(try decoder.decode(StatusDocument.self, from: data))
    } catch let error as DecodingError {
      return .failure(.malformed(field: fieldPath(of: error)))
    } catch {  // coverage: ignore: JSONDecoder throws only DecodingError
      return .failure(.malformed(field: ""))
    }
  }

  /// The dotted path of the field a decoding error names: `waiting.1.action`.
  static func fieldPath(of error: DecodingError) -> String {
    let path: [CodingKey]
    switch error {
    case .keyNotFound(let key, let context): path = context.codingPath + [key]
    case .typeMismatch(_, let context), .valueNotFound(_, let context),
      .dataCorrupted(let context):
      path = context.codingPath
    @unknown default: path = []  // coverage: ignore: no other case exists today
    }
    return path.map { $0.intValue.map(String.init) ?? $0.stringValue }.joined(separator: ".")
  }
}
