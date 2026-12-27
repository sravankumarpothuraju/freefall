import Foundation
import Testing
@testable import FreefallClient

/// Runs `seconds` of readings; returns the times and values of each change.
private func run(_ w: inout EchoWatch, from: Double, seconds: Double, level: Double, on: inout Bool, playing: Set<UInt32>) -> [Bool] {
    var out: [Bool] = []
    for i in 0..<Int(seconds * 25) {
        if let next = w.change(level: level, now: from + Double(i) * 0.04, on: on, idle: true, playing: { playing }) {
            on = next
            out.append(next)
        }
    }
    return out
}

/// As `run`, with the microphone hearing everything. Music moves; a room does not.
private func hear(_ w: inout EchoWatch, from: Double, seconds: Double, level: Double, moves: Double = 0,
                  on: inout Bool, playing: Set<UInt32>) {
    for i in 0..<Int(seconds * 25) {
        let now = from + Double(i) * 0.04
        let l = level + moves * sin(now * 5) + 0.01 * sin(now * 41)
        if let next = w.change(level: l, now: now, on: on, idle: true, hears: true, deafens: true, playing: { playing }) { on = next }
    }
}

@Suite struct EchoWatchTests {
    /// Dec 27: the amplifier went off and the music stopped. A remote desktop
    /// kept the speakers open without a sound, and a fan was running.
    @Test func aSilentAppAfterTheMusicDoesNotKeepItDeaf() {
        var w = EchoWatch(), on = false
        hear(&w, from: 0, seconds: 30, level: 0.45, moves: 0.15, on: &on, playing: [7, 1])
        #expect(on)
        hear(&w, from: 30, seconds: 2, level: 0.09, on: &on, playing: [7])
        #expect(!on)
        for i in 0..<60 {
            hear(&w, from: 32 + Double(i), seconds: 1, level: 0.09, on: &on, playing: [7])
            #expect(!on)
        }
        hear(&w, from: 92, seconds: 8, level: 0.45, moves: 0.15, on: &on, playing: [7, 1])
        #expect(on)
    }

    /// Dec 27: a request of 11 seconds was taken for the music of a remote
    /// desktop that plays nothing. Then "stop mic" was not heard for a minute.
    @Test func aLongRequestIsNotMusic() {
        var w = EchoWatch(), on = false
        func talk(_ from: Double, _ seconds: Double) {
            for i in 0..<Int(seconds * 25) {
                let now = from + Double(i) * 0.04
                // Words of 0.8 s with 0.2 s between them, in a room that is not quiet.
                let word = now.truncatingRemainder(dividingBy: 1) < 0.8
                let l = (word ? 0.55 : 0.07) + 0.02 * sin(now * 41)
                if let next = w.change(level: l, now: now, on: on, idle: true, hears: true, deafens: true, playing: { [7] }) { on = next }
                #expect(!on)
            }
        }
        talk(0, 3)  // at once, when nothing is known about the room or the app
        hear(&w, from: 3, seconds: 10, level: 0.07, moves: 0.03, on: &on, playing: [7])
        talk(13, 25)
        hear(&w, from: 38, seconds: 5, level: 0.07, moves: 0.03, on: &on, playing: [7])
        #expect(!on)
    }

    @Test func anAppThatWasSilentCanStartToPlay() {
        var w = EchoWatch(), on = false
        hear(&w, from: 0, seconds: 20, level: 0.07, moves: 0.03, on: &on, playing: [7])
        #expect(!on)
        hear(&w, from: 20, seconds: 40, level: 0.45, moves: 0.15, on: &on, playing: [7])
        #expect(on)
    }

    /// Dec 27: Chrome opened the speakers without a sound while the user said
    /// "stop mic" again and again. It was not heard for 15 seconds.
    @Test func anAppThatOpensWithoutASoundIsNotMusic() {
        var w = EchoWatch(), on = false
        hear(&w, from: 0, seconds: 10, level: 0.05, moves: 0.02, on: &on, playing: [7])
        for i in 0..<Int(20 * 25) {
            let now = 10 + Double(i) * 0.04
            let word = now.truncatingRemainder(dividingBy: 2) < 0.9
            let l = (word ? 0.5 : 0.05) + 0.02 * sin(now * 41)
            if let next = w.change(level: l, now: now, on: on, idle: true, hears: true, deafens: true, playing: { [7, 9] }) { on = next }
            #expect(!on)
        }
    }

    @Test func aSongThatBeginsQuietlyIsMusicOnceItIsHeard() {
        var w = EchoWatch(), on = false
        hear(&w, from: 0, seconds: 20, level: 0.05, moves: 0.02, on: &on, playing: [7])
        hear(&w, from: 20, seconds: 5, level: 0.06, moves: 0.02, on: &on, playing: [7, 1])
        hear(&w, from: 25, seconds: 8, level: 0.45, moves: 0.15, on: &on, playing: [7, 1])
        #expect(on)
    }

    /// Should it be wrong all the same, the room between the words ends it.
    @Test func wordsEndAWrongGuess() {
        var w = EchoWatch(), on = false
        hear(&w, from: 0, seconds: 10, level: 0.05, moves: 0.02, on: &on, playing: [7])
        hear(&w, from: 10, seconds: 8, level: 0.5, moves: 0.1, on: &on, playing: [7, 9])
        #expect(on)
        for i in 0..<Int(7 * 25) {
            let now = 18 + Double(i) * 0.04
            let l = now.truncatingRemainder(dividingBy: 2) < 1.2 ? 0.5 : 0.05
            if let next = w.change(level: l, now: now, on: on, idle: true, hears: true, deafens: true, playing: { [7, 9] }) { on = next }
        }
        #expect(!on)
    }

    @Test func aFanIsNotMusic() {
        var w = EchoWatch(), on = false
        hear(&w, from: 0, seconds: 8, level: 0.12, on: &on, playing: [7])
        #expect(!on)
        hear(&w, from: 8, seconds: 60, level: 0.12, on: &on, playing: [7])
        #expect(!on)
    }

    @Test func theNextAppThatCanBeHeardIsMusic() {
        var w = EchoWatch(), on = false
        hear(&w, from: 0, seconds: 20, level: 0.45, moves: 0.15, on: &on, playing: [1])
        hear(&w, from: 20, seconds: 5, level: 0.45, moves: 0.15, on: &on, playing: [1, 2])
        hear(&w, from: 25, seconds: 9, level: 0.45, moves: 0.15, on: &on, playing: [2])
        #expect(on)
    }

    @Test func onWhileAnotherAppPlaysAndOffAfterIt() {
        var w = EchoWatch(), on = false
        #expect(run(&w, from: 0, seconds: 5, level: 0.01, on: &on, playing: []) == [])
        #expect(run(&w, from: 5, seconds: 5, level: 0.2, on: &on, playing: [1]) == [true])
        #expect(run(&w, from: 10, seconds: 20, level: 0.01, on: &on, playing: [1]) == [])
        #expect(run(&w, from: 30, seconds: 10, level: 0.01, on: &on, playing: []) == [false])
    }

    /// A review found: app B starts, then app A stops; it went off while B played.
    @Test func theNextAppTakesOver() {
        var w = EchoWatch(), on = false
        _ = run(&w, from: 0, seconds: 5, level: 0.01, on: &on, playing: [])
        _ = run(&w, from: 5, seconds: 5, level: 0.2, on: &on, playing: [1])
        _ = run(&w, from: 10, seconds: 5, level: 0.01, on: &on, playing: [1, 2])
        #expect(run(&w, from: 15, seconds: 60, level: 0.01, on: &on, playing: [2]) == [])
        #expect(on)
        #expect(run(&w, from: 75, seconds: 10, level: 0.01, on: &on, playing: []) == [false])
    }

    @Test func anAppThatIsOpenButSilentIsLeftOut() {
        var w = EchoWatch(), on = false
        #expect(run(&w, from: 0, seconds: 60, level: 0.01, on: &on, playing: [7]) == [])
        #expect(run(&w, from: 60, seconds: 5, level: 0.2, on: &on, playing: [7, 1]) == [true])
    }

    /// Dec 27: each look made the music louder for seconds, every five minutes.
    @Test func musicThatWasHeardIsNotCheckedEveryFiveMinutes() {
        var w = EchoWatch(), on = false
        _ = run(&w, from: 0, seconds: 5, level: 0.01, on: &on, playing: [7])
        #expect(run(&w, from: 5, seconds: 5, level: 0.2, on: &on, playing: [7, 1]) == [true])
        #expect(run(&w, from: 10, seconds: 3000, level: 0.01, on: &on, playing: [7, 1]) == [])
        #expect(run(&w, from: 3010, seconds: 10, level: 0.01, on: &on, playing: [7]) == [false])
    }

    @Test func anAppThatOpenedInAQuietRoomIsCheckedAgain() {
        var w = EchoWatch(), on = false
        _ = run(&w, from: 0, seconds: 5, level: 0.01, on: &on, playing: [])
        #expect(run(&w, from: 5, seconds: 1.5, level: 0.04, on: &on, playing: [1]) == [true])
        #expect(run(&w, from: 6.5, seconds: 310, level: 0.01, on: &on, playing: [1]) == [false])
    }
}
