// The dot's words as a tray outside the kit reaches them: a plain import, not a testable
// one, so this file fails to build if `BarSpeech.words(for:)` stops being public.
// Used by a tray that speaks its own line first, without the `<App>:` prefix.
import MenubarKitCore
import Testing

@Test(arguments: [
  (BarDot?.none, "all clear"),
  (.attention, "something needs a look"),
  (.unknown, "something cannot be judged"),
  (.failed, "something failed"),
  (.finding, "something was found"),
  (.waiting, "something is waiting"),
])
func theDotsWordsAreOpenToEveryTray(dot: BarDot?, words: String) {
  #expect(BarSpeech.words(for: dot) == words)
}
