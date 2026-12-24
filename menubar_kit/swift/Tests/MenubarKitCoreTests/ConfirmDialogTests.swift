import Testing

@testable import MenubarKitCore

@Test func aDialogIsNotDestructiveUnlessItSaysSo() {
  let run = ConfirmDialog(title: "Site auto-publish", text: "May publish.", action: "Run again")
  #expect(!run.destructive)
  let clean = ConfirmDialog(
    title: "Kept folders", text: "Removes 2.", action: "Clean up", destructive: true)
  #expect(clean.destructive && clean != run)
}

@Test func switchingOnKeepsItsWords() {
  #expect(
    ConfirmDialog.switchOn("Rotation", detail: "Starts fuzzing.")
      == ConfirmDialog(title: "Rotation", text: "Starts fuzzing.", action: "Switch on"))
}
