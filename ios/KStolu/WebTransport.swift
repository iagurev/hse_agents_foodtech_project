import Foundation
import WebKit

struct Server {
    let origin: URL

    init(_ address: String) throws {
        guard let url = URL(string: address),
            let host = url.host, !host.isEmpty,
            url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
            url.path.isEmpty || url.path == "/",
            (1...65535).contains(url.port ?? 443)
        else { throw URLError(.badURL) }
        #if DEBUG
            let local = host == "localhost" || host.hasSuffix(".local")
            guard url.scheme == "https" || (url.scheme == "http" && local) else {
                throw URLError(.appTransportSecurityRequiresSecureConnection)
            }
        #else
            guard url.scheme == "https" else { throw URLError(.appTransportSecurityRequiresSecureConnection) }
        #endif
        origin = url
    }

    func request(for input: URLRequest) throws -> URLRequest {
        guard let url = input.url, WebTransport.isLocal(url),
            let source = URLComponents(url: url, resolvingAgainstBaseURL: false),
            source.percentEncodedPath.hasPrefix("/api/"),
            let method = input.httpMethod, ["GET", "POST", "PUT", "PATCH", "DELETE"].contains(method),
            var destination = URLComponents(url: origin, resolvingAgainstBaseURL: false)
        else { throw URLError(.badURL) }
        destination.percentEncodedPath = source.percentEncodedPath
        destination.percentEncodedQuery = source.percentEncodedQuery
        guard let target = destination.url else { throw URLError(.badURL) }

        // Recreate the request. Only URLSession can supply the server's HttpOnly cookie.
        let photo = method == "POST" && url.path == "/api/inventory/recognize"
        var request = URLRequest(url: target, timeoutInterval: photo ? 240 : 100)
        request.httpMethod = method
        if let body = input.httpBody {
            request.httpBody = body
        } else if let stream = input.httpBodyStream {
            request.httpBodyStream = stream
        }
        if request.httpBody != nil || request.httpBodyStream != nil {
            request.setValue(photo ? "image/jpeg" : "application/json", forHTTPHeaderField: "Content-Type")
        }
        if url.path.hasSuffix("/events") {
            request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        }
        return request
    }
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest
    ) async -> URLRequest? { nil }
}

@MainActor
final class WebTransport: NSObject, WKURLSchemeHandler {
    static let home = URL(string: "kstolu://app/")!
    private let root: URL
    private let server: Server
    private let session: URLSession
    private let redirects = NoRedirects()
    private var running: [ObjectIdentifier: Task<Void, Never>] = [:]

    init(root: URL, server: Server, configuration: URLSessionConfiguration = .default) {
        self.root = root
        self.server = server
        configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForResource = 900
        session = URLSession(configuration: configuration)
    }

    nonisolated static func isLocal(_ url: URL) -> Bool {
        url.scheme == "kstolu" && url.host == "app" && url.port == nil && url.user == nil && url.password == nil
    }

    func webView(_ webView: WKWebView, start task: any WKURLSchemeTask) {
        guard let url = task.request.url, Self.isLocal(url) else {
            task.didFailWithError(URLError(.unsupportedURL))
            return
        }
        let key = ObjectIdentifier(task)
        running[key] = Task {
            defer { running[key] = nil }
            do {
                try Task.checkCancellation()
                if url.path.hasPrefix("/api/") {
                    try await forward(task, url: url)
                } else {
                    try serve(task, url: url)
                }
                if !Task.isCancelled { task.didFinish() }
            } catch {
                if !Task.isCancelled { task.didFailWithError(error) }
            }
        }
    }

    func webView(_ webView: WKWebView, stop task: any WKURLSchemeTask) {
        running.removeValue(forKey: ObjectIdentifier(task))?.cancel()
    }

    private func serve(_ task: any WKURLSchemeTask, url: URL) throws {
        // Vite emits a single index and a flat directory of hashed resources.
        let file: URL
        let type: String
        if url.path == "/" {
            file = root.appendingPathComponent("index.html")
            type = "text/html; charset=utf-8"
        } else {
            let types = [
                "js": "text/javascript", "css": "text/css", "woff": "font/woff",
                "woff2": "font/woff2", "svg": "image/svg+xml", "png": "image/png",
            ]
            guard url.path == "/assets/" + url.lastPathComponent,
                let mime = types[url.pathExtension]
            else { throw URLError(.fileDoesNotExist) }
            file = root.appendingPathComponent("assets").appendingPathComponent(url.lastPathComponent)
            type = mime
        }
        let data = try Data(contentsOf: file, options: .mappedIfSafe)
        let policy =
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            + "object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'"
        let headers = ["Content-Type": type, "Content-Security-Policy": policy]
        task.didReceive(HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: headers)!)
        if !Task.isCancelled { task.didReceive(data) }
    }

    private func forward(_ task: any WKURLSchemeTask, url: URL) async throws {
        let request = try server.request(for: task.request)
        if url.path.hasSuffix("/events") {
            let (bytes, response) = try await session.bytes(for: request, delegate: redirects)
            defer { bytes.task.cancel() }
            try sendHeaders(response, to: task, url: url)
            // Runs.events sends one JSON line per snapshot. Flush each without waiting for EOF.
            for try await line in bytes.lines where !line.isEmpty {
                try Task.checkCancellation()
                task.didReceive(Data((line + "\n\n").utf8))
            }
        } else {
            let (data, response) = try await session.data(for: request, delegate: redirects)
            try sendHeaders(response, to: task, url: url)
            if !Task.isCancelled { task.didReceive(data) }
        }
    }

    private func sendHeaders(_ response: URLResponse, to task: any WKURLSchemeTask, url: URL) throws {
        try Task.checkCancellation()
        guard let http = response as? HTTPURLResponse, !(300..<400).contains(http.statusCode),
            let type = http.value(forHTTPHeaderField: "Content-Type"),
            let local = HTTPURLResponse(
                url: url, statusCode: http.statusCode, httpVersion: nil,
                headerFields: ["Content-Type": type, "Cache-Control": "no-store"])
        else { throw URLError(.badServerResponse) }
        task.didReceive(local)
    }
}
