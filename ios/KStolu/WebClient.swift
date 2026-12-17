import Foundation
import WebKit

struct CookingRecipe: Decodable, Identifiable {
    let title: String
    let servings: String
    let ingredients: [String]
    let steps: [String]
    var id: String { title }

    var shareText: String {
        let instructions = steps.enumerated().map { "\($0.offset + 1). \($0.element)" }
        return [
            title, "Порций: \(servings)", ingredients.joined(separator: "\n"),
            instructions.joined(separator: "\n\n"),
        ].joined(separator: "\n\n")
    }
}

@MainActor
final class WebClient: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    var cook: (CookingRecipe) -> Void = { _ in }
    var openLink: (URL) -> Void = { _ in }
    var failed: () -> Void = {}

    func makeView(transport: WebTransport) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.setURLSchemeHandler(transport, forURLScheme: WebTransport.home.scheme!)
        config.userContentController.add(self, name: "cook")
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        return view
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "cook", message.frameInfo.isMainFrame,
            let source = message.frameInfo.request.url, WebTransport.isLocal(source),
            JSONSerialization.isValidJSONObject(message.body),
            let data = try? JSONSerialization.data(withJSONObject: message.body),
            let recipe = try? JSONDecoder().decode(CookingRecipe.self, from: data),
            !recipe.title.isEmpty, !recipe.steps.isEmpty
        else { return }
        cook(recipe)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async
        -> WKNavigationActionPolicy
    {
        guard let url = action.request.url else { return .cancel }
        if WebTransport.isLocal(url), url.path == "/", action.targetFrame?.isMainFrame == true {
            return .allow
        }
        if action.navigationType == .linkActivated, action.sourceFrame.isMainFrame,
            ["https", "http"].contains(url.scheme), url.host != nil,
            url.user == nil, url.password == nil
        {
            openLink(url)
        }
        return .cancel
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webView.reload()
    }

    func webView(
        _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: any Error
    ) {
        if (error as NSError).code != NSURLErrorCancelled { failed() }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: any Error) {
        if (error as NSError).code != NSURLErrorCancelled { failed() }
    }
}
