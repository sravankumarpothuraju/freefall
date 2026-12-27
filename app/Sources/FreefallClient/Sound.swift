import CoreAudio
import AudioToolbox
import FreefallCore

/// The loudness of what the Mac plays on now. A volume key sent by a program
/// does nothing (macOS reads the real ones elsewhere), so it is set here.
public enum Sound {
    private static func output() -> AudioObjectID? {
        var at = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var id = AudioObjectID(0), size = UInt32(MemoryLayout<AudioObjectID>.size)
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &at, 0, nil, &size, &id) == noErr, id != 0 else { return nil }
        return id
    }

    private static func address(_ what: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: what, mScope: kAudioDevicePropertyScopeOutput, mElement: kAudioObjectPropertyElementMain)
    }

    /// nil: this speaker has no volume of its own (many monitors).
    public static func now() -> CoreSound? {
        guard let id = output() else { return nil }
        var level = Float32(0), size = UInt32(MemoryLayout<Float32>.size), at = address(kAudioHardwareServiceDeviceProperty_VirtualMainVolume)
        guard AudioObjectGetPropertyData(id, &at, 0, nil, &size, &level) == noErr else { return nil }
        var off = UInt32(0)
        size = UInt32(MemoryLayout<UInt32>.size)
        at = address(kAudioDevicePropertyMute)
        let known = AudioObjectGetPropertyData(id, &at, 0, nil, &size, &off) == noErr
        return CoreSound(level: Int((level * 100).rounded()), muted: known && off != 0)
    }

    /// Like the keys: another level also ends the mute. False: it did not take.
    public static func set(_ change: CoreSound) -> Bool {
        guard let id = output() else { return false }
        var ok = true
        if now()?.level != change.level {
            var level = Float32(min(100, max(0, change.level))) / 100, at = address(kAudioHardwareServiceDeviceProperty_VirtualMainVolume)
            ok = AudioObjectSetPropertyData(id, &at, 0, nil, UInt32(MemoryLayout<Float32>.size), &level) == noErr
        }
        if now()?.muted != change.muted {
            var off = UInt32(change.muted ? 1 : 0), at = address(kAudioDevicePropertyMute)
            ok = AudioObjectSetPropertyData(id, &at, 0, nil, UInt32(MemoryLayout<UInt32>.size), &off) == noErr && ok
        }
        return ok
    }
}
