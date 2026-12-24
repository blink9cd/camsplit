import Testing

@testable import MenubarKitCore

// Start at login: the tray's own `menubar.py` switches the app's own agent.

@Test func startAtLoginEnablesOrDisablesTheAppsOwnAgent() {
  let enabling = LoginToggle.command(
    python: "/py", menubar: "/m/menubar.py", turnOn: true, timeoutSeconds: 150)
  #expect(
    enabling
      == Command(
        executable: "/py", arguments: ["/m/menubar.py", "--mode", "enable"],
        timeoutSeconds: 150))
  let disabling = LoginToggle.command(
    python: "/py", menubar: "/m/menubar.py", turnOn: false, timeoutSeconds: 150)
  #expect(disabling.arguments == ["/m/menubar.py", "--mode", "disable"])
}

@Test func startAtLoginSupportsSubcommandPrefix() {
  let enabling = LoginToggle.command(
    python: "/py", prefix: ["/ls/listensmith.py", "monitor"], turnOn: true, timeoutSeconds: 150)
  #expect(
    enabling
      == Command(
        executable: "/py", arguments: ["/ls/listensmith.py", "monitor", "enable"],
        timeoutSeconds: 150))
  let disabling = LoginToggle.command(
    python: "/py", prefix: ["/ls/listensmith.py", "monitor"], turnOn: false, timeoutSeconds: 150)
  #expect(disabling.arguments == ["/ls/listensmith.py", "monitor", "disable"])
}

@Test func onlySwitchingItOffQuitsTheApp() {
  #expect(LoginToggle.quitsAfter(turningOn: false))
  #expect(!LoginToggle.quitsAfter(turningOn: true))
}
