// On-device speech-to-text for the chat's Voice button.
// Usage: transcribe <audio-file> [locale]
// Prints {"text": "..."} or {"error": "..."} as JSON on stdout.
// Uses macOS 26 SpeechAnalyzer, which runs locally and needs no permission prompt.
import AVFoundation
import Foundation
import Speech

func emit(_ obj: [String: String], code: Int32) -> Never {
    let data = try! JSONSerialization.data(withJSONObject: obj)
    FileHandle.standardOutput.write(data)
    exit(code)
}

@main
struct Transcribe {
    static func main() async {
        let args = CommandLine.arguments
        guard args.count >= 2 else { emit(["error": "usage: transcribe <file> [locale]"], code: 2) }
        let requested = Locale(identifier: args.count >= 3 ? args[2] : "en-US")
        guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: requested) else {
            emit(["error": "On-device transcription doesn't support \(requested.identifier)."], code: 3)
        }
        do {
            emit(["text": try await run(args[1], locale)], code: 0)
        } catch {
            // First run on a Mac without Apple's speech model for this language:
            // let macOS fetch it, then try once more.
            let probe = SpeechTranscriber(locale: locale, preset: .transcription)
            if await AssetInventory.status(forModules: [probe]) != .installed,
               let req = try? await AssetInventory.assetInstallationRequest(supporting: [probe]) {
                do {
                    try await req.downloadAndInstall()
                    emit(["text": try await run(args[1], locale)], code: 0)
                } catch {
                    emit(["error": error.localizedDescription], code: 4)
                }
            }
            emit(["error": error.localizedDescription], code: 1)
        }
    }

    static func run(_ path: String, _ locale: Locale) async throws -> String {
        let transcriber = SpeechTranscriber(locale: locale, preset: .transcription)
        let file = try AVAudioFile(forReading: URL(fileURLWithPath: path))
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        async let collected: String = {
            var s = ""
            for try await r in transcriber.results { s += String(r.text.characters) }
            return s
        }()
        if let last = try await analyzer.analyzeSequence(from: file) {
            try await analyzer.finalizeAndFinish(through: last)
        } else {
            await analyzer.cancelAndFinishNow()
        }
        return try await collected.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
