import AppKit
import WebKit

@main
struct Smoke {
    @MainActor static func main() {
        let app = NSApplication.shared
        Task { @MainActor in
            do {
                try await test()
                print("WebKit integration passed")
                exit(0)
            } catch {
                print("WebKit integration failed:", error)
                exit(1)
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 50) {
            print("WebKit timeout")
            exit(1)
        }
        app.run()
    }

    @MainActor static func test() async throws {
        let directory = URL(fileURLWithPath: CommandLine.arguments[1])
        let port = CommandLine.arguments[2]
        let origin = try Server("http://localhost:\(port)")
        for bad in ["http://example.org", "https://a@b", "https://example.org/api", "https://a?b"] {
            precondition((try? Server(bad)) == nil)
        }
        let transport = WebTransport(root: directory, server: origin, configuration: .ephemeral)
        let client = WebClient()
        var recipe: CookingRecipe?
        var external: URL?
        client.cook = { recipe = $0 }
        client.openLink = { external = $0 }
        let view = client.makeView(transport: transport)
        view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let window = NSWindow(contentRect: view.frame, styleMask: .borderless, backing: .buffered, defer: false)
        window.contentView = view
        defer { window.contentView = nil }
        view.load(URLRequest(url: WebTransport.home))
        while view.isLoading { try await Task.sleep(for: .milliseconds(50)) }
        let js = try String(contentsOfFile: "ios/Tests/smoke.js", encoding: .utf8)
        do {
            _ = try await view.callAsyncJavaScript(js, arguments: [:], in: nil, contentWorld: .page)
        } catch {
            print("Page:", try await view.evaluateJavaScript("document.body.innerText.slice(0, 400)") ?? "-")
            throw error
        }
        guard let recipe, recipe.title.contains("Омлет"), recipe.servings == "1,5",
            recipe.shareText.contains("1. "), !recipe.ingredients.isEmpty, external?.scheme == "https"
        else { throw URLError(.cannotParseResponse) }
    }
}
