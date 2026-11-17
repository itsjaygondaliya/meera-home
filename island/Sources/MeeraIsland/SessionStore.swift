import Foundation
import SwiftUI

// MARK: - Session State

enum SessionState: String, Codable {
    case idle
    case working
    case waiting
    case plan
    case done
    case compacting
    case speaking
}

// MARK: - Session Data

struct SessionData: Identifiable {
    let id: String
    var project: String
    var state: SessionState
    var tool: String
    var detail: String
    var lastEventTime: Date
    var waitingSince: Date?

    static func from(id: String, dict: [String: Any]) -> SessionData {
        let stateStr = dict["state"] as? String ?? "idle"
        var state: SessionState = SessionState(rawValue: stateStr) ?? .idle

        // Map "waiting" with plan detail to .plan
        if state == .waiting, let detail = dict["detail"] as? String,
           detail.contains("plan") {
            state = .plan
        }

        let lastEventTimestamp = dict["last_event_time"] as? Double ?? Date().timeIntervalSince1970
        let waitingSinceTimestamp = dict["waiting_since"] as? Double

        return SessionData(
            id: id,
            project: dict["project"] as? String ?? "unknown",
            state: state,
            tool: dict["tool"] as? String ?? "",
            detail: dict["detail"] as? String ?? "",
            lastEventTime: Date(timeIntervalSince1970: lastEventTimestamp),
            waitingSince: waitingSinceTimestamp.map { Date(timeIntervalSince1970: $0) }
        )
    }
}

// MARK: - Session Store

@Observable
@MainActor
final class SessionStore {
    var sessions: [String: SessionData] = [:]
    var speakingSessionID: String?
    var speakingText: String?
    var isConnected: Bool = false
    var seenSessionIDs: Set<String> = []

    // MARK: Computed

    var isSpeaking: Bool { speakingSessionID != nil }

    var waitingCount: Int {
        sessions.values.filter { $0.state == .waiting || $0.state == .plan }.count
    }

    var hasWaiting: Bool { waitingCount > 0 }

    var activeCount: Int {
        sessions.count
    }

    var primarySession: SessionData? {
        // Priority: speaking > oldest waiting > most recent non-seen-done
        if let sid = speakingSessionID, let sess = sessions[sid] {
            return sess
        }
        let waiting = sessions.values
            .filter { $0.state == .waiting || $0.state == .plan }
            .sorted { ($0.waitingSince ?? .distantFuture) < ($1.waitingSince ?? .distantFuture) }
        if let first = waiting.first {
            return first
        }
        return sessions.values
            .filter { !($0.state == .done && seenSessionIDs.contains($0.id)) }
            .sorted { $0.lastEventTime > $1.lastEventTime }
            .first
    }

    // Only speech should auto-expand. Waiting/plan hold peek only.
    var shouldAutoExpand: Bool {
        isSpeaking
    }

    // MARK: Apply events

    func applyInit(sessionsDict: [String: [String: Any]]) {
        var newSessions: [String: SessionData] = [:]
        for (sid, dict) in sessionsDict {
            newSessions[sid] = SessionData.from(id: sid, dict: dict)
        }
        sessions = newSessions
    }

    func applyHook(data: [String: Any]) {
        guard let sessionID = data["session_id"] as? String else { return }
        let hookEvent = data["hook_event"] as? String ?? ""

        if hookEvent == "SessionEnd" {
            sessions.removeValue(forKey: sessionID)
            seenSessionIDs.remove(sessionID)
            return
        }

        if let sessionDict = data["session"] as? [String: Any] {
            sessions[sessionID] = SessionData.from(id: sessionID, dict: sessionDict)
        } else {
            let stateStr = data["state"] as? String ?? "idle"
            var state = SessionState(rawValue: stateStr) ?? .idle
            let detail = data["detail"] as? String ?? ""
            if state == .waiting && detail.contains("plan") {
                state = .plan
            }
            let project = data["project"] as? String ?? "unknown"
            let tool = data["tool"] as? String ?? ""
            let timestamp = data["timestamp"] as? Double ?? Date().timeIntervalSince1970

            var existing = sessions[sessionID]
            if existing != nil {
                existing!.project = project
                existing!.state = state
                existing!.tool = tool
                existing!.detail = detail
                existing!.lastEventTime = Date(timeIntervalSince1970: timestamp)
                if state == .waiting || state == .plan {
                    if existing!.waitingSince == nil {
                        existing!.waitingSince = Date(timeIntervalSince1970: timestamp)
                    }
                } else {
                    existing!.waitingSince = nil
                }
                sessions[sessionID] = existing!
            } else {
                sessions[sessionID] = SessionData(
                    id: sessionID,
                    project: project,
                    state: state,
                    tool: tool,
                    detail: detail,
                    lastEventTime: Date(timeIntervalSince1970: timestamp),
                    waitingSince: (state == .waiting || state == .plan)
                        ? Date(timeIntervalSince1970: timestamp) : nil
                )
            }
        }
        // Clear seen flag if session state changes from done
        if let s = sessions[sessionID], s.state != .done {
            seenSessionIDs.remove(sessionID)
        }
    }

    func applySpeechStart(data: [String: Any]) {
        speakingSessionID = data["session_id"] as? String
        speakingText = data["text"] as? String
    }

    func applySpeechEnd(data: [String: Any]) {
        speakingSessionID = nil
        speakingText = nil
    }

    func markSeen(_ sessionID: String) {
        seenSessionIDs.insert(sessionID)
    }
}
