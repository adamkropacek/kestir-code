import AVFoundation
import Speech

/// One local recognition request per click, with no microphone access during setup.
@MainActor
final class Dictation {
    private let mayRecord: () -> Bool
    private let report: ([String: String]) -> Void
    private var session: UUID?
    var isActive: Bool { session != nil }
    private var recognizer: SFSpeechRecognizer?
    private var engine: AVAudioEngine?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private let unavailable = "On-device English dictation is unavailable on this Mac."

    init(mayRecord: @escaping () -> Bool, report: @escaping ([String: String]) -> Void) {
        self.mayRecord = mayRecord
        self.report = report
    }

    // Only the isolated, single-use click verifier in KestirLocal calls this method.
    func toggle() {
        if let id = session {
            if engine != nil {
                finish(id)
            } else if task == nil {
                fail("Dictation cancelled.")
            }
            return
        }
        guard mayRecord() else { return }
        guard let local = SFSpeechRecognizer(locale: Locale(identifier: "en-US")),
              local.locale.language.languageCode?.identifier == "en",
              local.supportsOnDeviceRecognition else {
            fail(unavailable)
            return
        }
        let id = UUID()
        session = id
        recognizer = local
        SFSpeechRecognizer.requestAuthorization { [weak self] status in
            DispatchQueue.main.async { [weak self] in
                guard let self, self.session == id else { return }
                guard status == .authorized else {
                    self.fail("Allow speech recognition in System Settings > Privacy & Security.")
                    return
                }
                self.authorizeMicrophone(id)
            }
        }
    }

    private func authorizeMicrophone(_ id: UUID) {
        AVCaptureDevice.requestAccess(for: .audio) { [weak self] granted in
            DispatchQueue.main.async { [weak self] in
                guard let self, self.session == id else { return }
                guard granted else {
                    self.fail("Allow microphone access in System Settings > Privacy & Security.")
                    return
                }
                self.start(id)
            }
        }
    }

    // The audio tap runs on an audio thread, never the main actor.
    private nonisolated static func tap(_ request: SFSpeechAudioBufferRecognitionRequest) -> AVAudioNodeTapBlock {
        { buffer, _ in request.append(buffer) }
    }

    private func start(_ id: UUID) {
        guard mayRecord() else {
            fail("Return to the chat window and click the microphone again.")
            return
        }
        guard let recognizer, recognizer.supportsOnDeviceRecognition, recognizer.isAvailable else {
            fail(unavailable)
            return
        }
        let audio = AVAudioEngine()
        let input = audio.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            fail("No microphone is available.")
            return
        }
        let speech = SFSpeechAudioBufferRecognitionRequest()
        speech.requiresOnDeviceRecognition = true
        speech.shouldReportPartialResults = false
        speech.taskHint = .dictation
        request = speech
        task = recognizer.recognitionTask(with: speech) { [weak self] result, error in
            guard result?.isFinal == true || error != nil else { return }
            let transcript = result?.isFinal == true ? result?.bestTranscription.formattedString : nil
            DispatchQueue.main.async { [weak self] in
                guard let self, self.session == id else { return }
                guard let text = transcript?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else {
                    self.fail("No English speech was recognized. Try again.")
                    return
                }
                self.reset()
                self.report(["state": "done", "text": text])
            }
        }
        engine = audio
        input.installTap(onBus: 0, bufferSize: 1024, format: format, block: Self.tap(speech))
        audio.prepare()
        do { try audio.start() } catch {
            fail("Could not start the microphone. Check the selected input device.")
            return
        }
        report(["state": "recording"])
    }

    private func stopInput() {
        if let engine {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
            self.engine = nil
        }
        request?.endAudio()
        request = nil
    }

    private func finish(_ id: UUID) {
        // endAudio lets Speech finish the transcript. Cancelling here would discard it.
        stopInput()
        report(["state": "transcribing"])
        DispatchQueue.main.asyncAfter(deadline: .now() + 10) { [weak self] in
            guard let self, self.session == id else { return }
            self.fail("Dictation timed out. Try again.")
        }
    }

    func finishIfRecording() {
        if let id = session, engine != nil { finish(id) }
    }

    private func fail(_ message: String) {
        reset()
        report(["state": "error", "error": message])
    }

    func reset(notify: Bool = false) {
        let active = session != nil
        session = nil
        stopInput()
        task?.cancel()
        task = nil
        recognizer = nil
        if active && notify { report(["state": "error", "error": "Dictation stopped."]) }
    }
}
