import Foundation
import Testing

@testable import DockCore

// A drop holding nothing the tool takes says what it does take, from the manifest's
// `accepts`, under the app's own name (the owner's W2).

private func accepts(folders: Bool, _ extensions: [String]) throws -> Accepts {
  let object: [String: Any] = ["folders": folders, "extensions": extensions]
  let data = try JSONSerialization.data(withJSONObject: object)
  return try JSONDecoder().decode(Accepts.self, from: data)
}

@Test func anAppTakingFoldersSaysSo() throws {
  #expect(
    try accepts(folders: true, []).refusal(displayName: "Lyricstool")
      == "Lyricstool takes folders; nothing dropped was one.")
}

@Test func anAppTakingFilesNamesTheirExtensions() throws {
  #expect(
    try accepts(folders: false, [".mp3"]).refusal(displayName: "Tagger")
      == "Tagger takes .mp3 files; nothing dropped was one.")
  #expect(
    try accepts(folders: false, [".mp3", ".flac", ".m4a"]).refusal(displayName: "Tagger")
      == "Tagger takes .mp3, .flac, and .m4a files; nothing dropped was one.")
}

@Test func anAppTakingBothNamesBoth() throws {
  #expect(
    try accepts(folders: true, [".mp3", ".flac"]).refusal(displayName: "Tagger")
      == "Tagger takes folders and .mp3 and .flac files; nothing dropped was one.")
}

@Test func anAppTakingNothingSaysItCannotOpenTheDrop() throws {
  #expect(
    try accepts(folders: false, []).refusal(displayName: "Tagger")
      == "Tagger can't open what was dropped.")
}
