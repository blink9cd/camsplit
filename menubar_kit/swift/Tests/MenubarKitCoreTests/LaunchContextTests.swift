import Foundation
import Testing

@testable import MenubarKitCore

// LaunchContext decides whether the current process was started directly by its own
// launchd LaunchAgent rather than interactively from Finder, Spotlight, or the Dock.

@Test func exactMatchWithLabelIsLaunchAgent() {
  #expect(
    LaunchContext.isLaunchAgent(
      environment: ["XPC_SERVICE_NAME": "local.example.menubar"],
      label: "local.example.menubar"))
}

@Test func launchServicesApplicationPrefixIsInteractive() {
  #expect(
    !LaunchContext.isLaunchAgent(
      environment: ["XPC_SERVICE_NAME": "application.local.example.menubar.123.456"],
      label: "local.example.menubar"))
}

@Test func zeroServiceNameIsInteractive() {
  #expect(
    !LaunchContext.isLaunchAgent(
      environment: ["XPC_SERVICE_NAME": "0"],
      label: "local.example.menubar"))
}

@Test func missingServiceNameIsInteractive() {
  #expect(
    !LaunchContext.isLaunchAgent(
      environment: [:],
      label: "local.example.menubar"))
}

@Test func nilLabelIsNotLaunchAgent() {
  #expect(
    !LaunchContext.isLaunchAgent(
      environment: ["XPC_SERVICE_NAME": "local.example.menubar"],
      label: nil))
}

@Test func emptyLabelAndServiceNameIsNotLaunchAgent() {
  #expect(
    !LaunchContext.isLaunchAgent(
      environment: ["XPC_SERVICE_NAME": ""],
      label: ""))
}

@Test func defaultArgumentsReportInteractiveInTestRunner() {
  #expect(!LaunchContext.isLaunchAgent())
}
