import PageAppCore
import PageAppKit
import Testing

@Test func manifestConstantsMatchSettingsTrust() {
  let names = PageAppKitManifest.resourceNames()
  #expect(names.settings == SettingsTrust.resourceName)
  #expect(names.web == SettingsTrust.webFolder)
}
