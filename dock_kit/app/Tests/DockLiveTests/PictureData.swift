import AppKit
import Foundation
import Testing

// Pictures drawn or written byte by byte here, so no picture is checked in, and the item
// folders the cover and picture loaders read them from.

/// A PNG *side* pixels square, one pixel orange: small on disk, however large once decoded.
func pngData(side: Int = 2) throws -> Data {
  let bitmap = try #require(
    NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8,
      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0))
  bitmap.setColor(.orange, atX: 0, y: 0)
  return try #require(bitmap.representation(using: .png, properties: [:]))
}

/// A folder named *name* inside *scratch*, made here.
func makeFolder(_ name: String, in scratch: borrowing LiveScratch) throws -> String {
  let path = scratch.path(name)
  try FileManager.default.createDirectory(atPath: path, withIntermediateDirectories: true)
  return path
}

/// The largest pixel width among *image*'s representations.
func widestPixels(_ image: NSImage) -> Int {
  image.representations.map(\.pixelsWide).max() ?? 0
}

/// *body* as a PNG chunk of *type*: its length, type, body, and CRC-32, big-endian.
private func pngChunk(_ type: String, _ body: Data) -> Data {
  let typed = Data(type.utf8) + body
  var crc: UInt32 = 0xFFFF_FFFF
  for byte in typed {
    crc ^= UInt32(byte)
    for _ in 0..<8 { crc = (crc >> 1) ^ (crc & 1 == 0 ? 0 : 0xEDB8_8320) }
  }
  return bigEndian(UInt32(body.count)) + typed + bigEndian(~crc)
}

/// *value*'s four bytes, most significant first.
private func bigEndian(_ value: UInt32) -> Data {
  withUnsafeBytes(of: value.bigEndian) { Data($0) }
}

/// A black one-bit grayscale PNG, *side* pixels square, written byte by byte: its rows
/// are all zero bytes, which deflate to a few kilobytes however many pixels they hold.
func blackPNGData(side: Int) throws -> Data {
  let rows = side * (1 + (side + 7) / 8)  // each row: its filter byte, then the bits
  let deflated = try (Data(count: rows) as NSData).compressed(using: .zlib) as Data
  // The zlib wrapper: a header, the raw deflate stream, and the Adler-32 of all zeros,
  // whose sums are 1 and the byte count.
  let zlib = Data([0x78, 0x01]) + deflated + bigEndian(UInt32(rows % 65_521) << 16 | 1)
  let header = bigEndian(UInt32(side)) + bigEndian(UInt32(side)) + Data([1, 0, 0, 0, 0])
  let signature = Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
  return signature + pngChunk("IHDR", header) + pngChunk("IDAT", zlib)
    + pngChunk("IEND", Data())
}

/// A short silent MP3 whose ID3v2.3 tag holds *picture* as its front cover, or no tag at
/// all when nil, written byte by byte.
func mp3Data(picture: Data?) -> Data {
  var tag = Data()
  if let picture {
    // Encoding 0, the MIME type, picture type 3 (front cover), and an empty description.
    let body = Data([0]) + Data("image/png".utf8) + Data([0, 3, 0]) + picture
    let frame = Data("APIC".utf8) + bigEndian(UInt32(body.count)) + Data([0, 0]) + body
    let size = UInt32(frame.count)
    // The tag's own size is four bytes of seven bits each.
    let synchsafe = [21, 14, 7, 0].map { UInt8((size >> UInt32($0)) & 0x7F) }
    tag = Data("ID3".utf8) + Data([3, 0, 0]) + Data(synchsafe) + frame
  }
  // MPEG-1 Layer III, 128 kbit/s, 44.1 kHz: each frame is 417 bytes, here all silence.
  let silence = Data([0xFF, 0xFB, 0x90, 0x00]) + Data(count: 413)
  return (0..<40).reduce(into: tag) { data, _ in data += silence }
}
