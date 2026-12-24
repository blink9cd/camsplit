import MenubarKitCore
import Testing

@Suite("PageWindowState")
struct PageWindowStateTests {
  @Test("opening transitions dock policy to regular once and closing returns to accessory")
  func openAndCloseLifecycle() {
    var state = PageWindowState()
    #expect(state.phase == .closed)
    #expect(state.dockPolicy == .accessory)

    let opened = state.open(path: "/tmp/status.html", fileExists: true)
    #expect(opened.dockPolicyChanged == .regular)
    #expect(opened.phase == .showing(path: "/tmp/status.html"))
    #expect(state.dockPolicy == .regular)

    let switched = state.open(path: "/tmp/leads.html", fileExists: true)
    #expect(switched.dockPolicyChanged == nil)
    #expect(switched.phase == .showing(path: "/tmp/leads.html"))

    let closed = state.close()
    #expect(closed.dockPolicyChanged == .accessory)
    #expect(closed.phase == .closed)
    #expect(state.dockPolicy == .accessory)

    let closedAgain = state.close()
    #expect(closedAgain.dockPolicyChanged == nil)
    #expect(closedAgain.phase == .closed)
  }

  @Test("opening a missing file enters missing phase and recovers when file appears")
  func missingAndRecovery() {
    var state = PageWindowState()
    let opened = state.open(path: "/tmp/status.html", fileExists: false)
    #expect(opened.dockPolicyChanged == .regular)
    #expect(opened.phase == .missing(path: "/tmp/status.html"))

    #expect(state.fileAvailabilityChanged(exists: false) == .missing(path: "/tmp/status.html"))
    #expect(state.fileAvailabilityChanged(exists: true) == .showing(path: "/tmp/status.html"))
    #expect(state.fileAvailabilityChanged(exists: true) == .showing(path: "/tmp/status.html"))
    #expect(state.fileAvailabilityChanged(exists: false) == .missing(path: "/tmp/status.html"))

    _ = state.close()
    #expect(state.fileAvailabilityChanged(exists: true) == .closed)
  }

  @Test("title formatter prefers non-empty pageTitle and falls back to filename")
  func titleFormatting() {
    #expect(
      PageWindowTitle.format(
        appName: "Sourcewarden", pageTitle: "Leads", filePath: "/tmp/leads.html"
      ) == "Sourcewarden: Leads"
    )
    #expect(
      PageWindowTitle.format(
        appName: "Fuzzwarden", pageTitle: "   ", filePath: "/tmp/status.html"
      ) == "Fuzzwarden: status.html"
    )
    #expect(
      PageWindowTitle.format(
        appName: "Fuzzwarden", pageTitle: nil, filePath: "/tmp/status.html"
      ) == "Fuzzwarden: status.html"
    )
    #expect(
      PageWindowTitle.format(
        appName: "Fuzzwarden", pageTitle: "Fuzzwarden", filePath: "/tmp/status.html"
      ) == "Fuzzwarden"
    )
  }
}
