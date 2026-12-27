import Testing
@testable import FreefallCore

@Test func aVolumeKeyIsKnownHoweverItIsWritten() {
    for name in ["volumedown", "volume_down", "volume-down", "Volume Down"] { #expect(Keys.normalize(name) == "volumedown") }
    #expect(Keys.normalize("arrow_left") == "left")
    #expect(Keys.normalize("-") == "-")
    #expect(Keys.normalize("right-") == nil)
    #expect(Keys.normalize("nokey") == nil)
}

@Test func whatALineMakesOfTheSound() {
    let was = CoreSound(level: 75, muted: false), off = CoreSound(level: 75, muted: true)
    #expect(was.after("40") == CoreSound(level: 40, muted: false))
    #expect(was.after("off") == off)
    #expect(off.after("on") == was)
    #expect(off.after("mute") == was)
    #expect(was.after("volumedown") == CoreSound(level: 69, muted: false))
    #expect(CoreSound(level: 98, muted: true).after("volumeup") == CoreSound(level: 100, muted: false))
    #expect(was.after("140") == nil)
    #expect(was.after("loud") == nil)
}
