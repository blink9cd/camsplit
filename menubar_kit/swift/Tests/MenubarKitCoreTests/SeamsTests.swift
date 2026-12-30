import Foundation
import Testing

@testable import MenubarKitCore

@Test func aCommandKeepsItsPartsAndComparesByThem() {
  let command = Command(executable: "/bin/echo", arguments: ["hi"], timeoutSeconds: 5)
  #expect(command.executable == "/bin/echo")
  #expect(command.arguments == ["hi"])
  #expect(command.timeoutSeconds == 5)
  #expect(command.termGraceSeconds == Command.defaultTermGraceSeconds)
  #expect(command == Command(executable: "/bin/echo", arguments: ["hi"], timeoutSeconds: 5))
  #expect(command != Command(executable: "/bin/echo", arguments: [], timeoutSeconds: 5))
  let customGrace = Command(
    executable: "/bin/echo", arguments: ["hi"], timeoutSeconds: 5, termGraceSeconds: 0.5)
  #expect(customGrace.termGraceSeconds == 0.5)
  #expect(command != customGrace)
}

@Test func eachOutcomeComparesByWhatItCarries() {
  let quiet = CommandOutcome.exited(code: 0, output: Data(), errorTail: "")
  #expect(quiet == .exited(code: 0, output: Data(), errorTail: ""))
  #expect(quiet != .exited(code: 1, output: Data(), errorTail: ""))
  #expect(quiet != .exited(code: 0, output: Data(), errorTail: "x"))
  #expect(CommandOutcome.couldNotStart("a") != .couldNotStart("b"))
  #expect(CommandOutcome.timedOut != .couldNotStart("a"))
}

@Test func theErrorTailIsTheLastNonEmptyLine() {
  let error = Data("first\nlaunchctl: no such service \n\n  \n".utf8)
  #expect(CommandOutcome.errorTail(from: error) == "launchctl: no such service")
  #expect(CommandOutcome.errorTail(from: Data("only".utf8)) == "only")
}

@Test func noErrorOutputGivesAnEmptyTail() {
  #expect(CommandOutcome.errorTail(from: Data()) == "")
  #expect(CommandOutcome.errorTail(from: Data("\n  \n\n".utf8)) == "")
}

@Test func aLongErrorLineIsCutAtTheLimit() {
  let long = String(repeating: "x", count: 500)
  let tail = CommandOutcome.errorTail(from: Data("\(long)\n".utf8))
  #expect(tail.count == CommandOutcome.errorTailLimit)
  #expect(CommandOutcome.errorTailLimit == 200)
}

@Test func errorBytesThatAreNotTextStillGiveALine() {
  let tail = CommandOutcome.errorTail(from: Data([0x61, 0xFF, 0x62]))
  #expect(tail == "a\u{FFFD}b")
}
