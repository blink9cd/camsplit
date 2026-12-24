import Foundation
import Testing

@testable import DockCore

// A drop runs the manifest's `run` action, and asks first when `run` has a confirmation,
// as every action with one does.

/// An action named *name*, labeled *label*, with *confirm*.
private func action(_ name: String, _ label: String, confirm: String?) -> ActionInfo {
  ActionInfo(name: name, label: label, confirm: confirm, offerWhen: nil)
}

private let album = URL(filePath: "/music/Paper Lanterns", directoryHint: .isDirectory)
private let second = URL(filePath: "/music/Quiet Harbor", directoryHint: .isDirectory)
private let third = URL(filePath: "/music/one.mp3")

@Test func aDropOfARunWithNoConfirmationRunsAtOnce() throws {
  let drop = DropRun(items: [album], actions: [action("run", "Process", confirm: nil)])
  #expect(drop.confirmation == nil)
  #expect(drop.title == "Process")
  let settings = try settingsFixture()
  #expect(drop.argv(settings) == Commands.enqueue(settings, action: "run", items: [album]))
}

@Test func aDropOfARunWithAConfirmationAsksFirstThroughConfirmations() {
  let run = action("run", "Process", confirm: "Process {item_name}? It writes in place.")
  let drop = DropRun(items: [album], actions: [run])
  #expect(drop.confirmation == Confirmations.action(run, itemName: "Paper Lanterns"))
  #expect(drop.confirmation == "Process Paper Lanterns? It writes in place.")
}

@Test func aDropOfSeveralItemsNamesThemAllInOneSheet() {
  let run = action("run", "Process", confirm: "Process {item_name}?")
  #expect(
    DropRun(items: [album, second], actions: [run]).confirmation
      == "Process Paper Lanterns and Quiet Harbor?")
  #expect(
    DropRun(items: [album, second, third], actions: [run]).confirmation
      == "Process Paper Lanterns, Quiet Harbor, and one.mp3?")
}

@Test func anEmptyDropAsksNothing() {
  let run = action("run", "Process", confirm: "Process {item_name}?")
  #expect(DropRun(items: [], actions: [run]).confirmation == nil)
}

@Test func aStatusWithNoRunActionAsksNothingAndLabelsTheRunByName() {
  let drop = DropRun(items: [album], actions: [])
  #expect(drop.confirmation == nil)
  #expect(drop.title == "run")
}

@Test func onlyTheRunActionsConfirmationCounts() {
  let undo = action("undo", "Undo", confirm: "Undo {item_name}?")
  #expect(DropRun(items: [album], actions: [undo]).confirmation == nil)
}
