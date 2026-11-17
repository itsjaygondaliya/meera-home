import Foundation

@MainActor
final class SSEClient {
    private let store: SessionStore
    private let url: URL
    private let token: String
    private var task: Task<Void, Never>?
    private var backoff: TimeInterval = 1.0
    private static let maxBackoff: TimeInterval = 30.0

    init(store: SessionStore) {
        self.store = store
        self.url = URL(string: "http://127.0.0.1:7777/events")!
        self.token = Self.readToken()
        dbg("SSEClient init, token=\(token.prefix(8))..., url=\(url)")
    }

    private static func readToken() -> String {
        let tokenPath = NSString("~/.meera/token").expandingTildeInPath
        return (try? String(contentsOfFile: tokenPath, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    func start() {
        dbg("SSEClient start()")
        task = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                dbg("SSE connecting (backoff=\(self.backoff)s)...")
                await self.connect()
                let delay = self.backoff
                self.backoff = min(self.backoff * 2, Self.maxBackoff)
                dbg("SSE disconnected, retrying in \(delay)s")
                try? await Task.sleep(for: .seconds(delay))
            }
        }
    }

    func stop() {
        task?.cancel()
        task = nil
    }

    private func connect() async {
        var request = URLRequest(url: url)
        request.setValue(token, forHTTPHeaderField: "X-Meera-Token")
        request.timeoutInterval = .infinity

        do {
            let (bytes, response) = try await URLSession.shared.bytes(for: request)
            guard let httpResponse = response as? HTTPURLResponse,
                  httpResponse.statusCode == 200 else {
                let code = (response as? HTTPURLResponse)?.statusCode ?? -1
                dbg("SSE bad status: \(code)")
                store.isConnected = false
                return
            }

            store.isConnected = true
            backoff = 1.0  // Reset on successful connect
            dbg("SSE connected (200 OK)")

            var currentEvent = ""
            var currentData = ""
            var lineBuffer = ""

            // Read byte-by-byte to correctly detect \n\n (empty line)
            // because AsyncLineSequence may skip empty lines.
            for try await byte in bytes {
                if Task.isCancelled { break }

                let ch = Character(UnicodeScalar(byte))
                if ch == "\n" {
                    let line = lineBuffer
                    lineBuffer = ""

                    if line.isEmpty {
                        // Empty line = dispatch accumulated event
                        if !currentEvent.isEmpty && !currentData.isEmpty {
                            dbg("SSE dispatching event=\(currentEvent)")
                            dispatch(event: currentEvent, data: currentData)
                        }
                        currentEvent = ""
                        currentData = ""
                    } else if line.hasPrefix("event: ") {
                        currentEvent = String(line.dropFirst(7))
                    } else if line.hasPrefix("data: ") {
                        currentData = String(line.dropFirst(6))
                    }
                    // Ignore keepalive comments (lines starting with ":")
                } else if ch != "\r" {
                    lineBuffer.append(ch)
                }
            }
        } catch {
            dbg("SSE error: \(error)")
        }

        store.isConnected = false
    }

    private func dispatch(event: String, data: String) {
        guard let jsonData = data.data(using: .utf8),
              let dict = try? JSONSerialization.jsonObject(with: jsonData) as? [String: Any] else {
            dbg("SSE parse error for event=\(event)")
            return
        }

        switch event {
        case "init":
            if let sessions = dict["sessions"] as? [String: [String: Any]] {
                store.applyInit(sessionsDict: sessions)
                dbg("SSE event=init sessions=\(sessions.count)")
            }
        case "hook":
            let hookEvent = dict["hook_event"] as? String ?? "?"
            let project = dict["project"] as? String ?? "?"
            let state = dict["state"] as? String ?? "?"
            dbg("SSE event=hook hook_event=\(hookEvent) project=\(project) state=\(state)")
            store.applyHook(data: dict)
        case "speech_start":
            let text = dict["text"] as? String ?? "?"
            dbg("SSE event=speech_start text=\"\(text.prefix(40))\"")
            store.applySpeechStart(data: dict)
        case "speech_end":
            dbg("SSE event=speech_end")
            store.applySpeechEnd(data: dict)
        default:
            dbg("SSE event=\(event) (unknown)")
        }
    }
}
