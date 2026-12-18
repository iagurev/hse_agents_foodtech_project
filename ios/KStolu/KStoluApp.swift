import SwiftUI
import WebKit

@main
struct KStoluApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}

private struct ContentView: View {
    @State private var recipe: CookingRecipe?
    @State private var failure = false
    @Environment(\.scenePhase) private var phase

    var body: some View {
        ZStack {
            Color(red: 0.976, green: 0.98, blue: 0.965).ignoresSafeArea()
            if failure {
                ContentUnavailableView {
                    Label("Не удалось открыть приложение", systemImage: "leaf")
                } description: {
                    Text("Попробуйте ещё раз. Если ошибка повторится, проверьте сборку и адрес сервера.")
                } actions: {
                    Button("Повторить") { failure = false }.buttonStyle(.borderedProminent)
                }
            } else {
                MealWebView(cook: { recipe = $0 }, failed: { failure = true })
            }
        }
        .tint(Color(red: 0.13, green: 0.45, blue: 0.28))
        .preferredColorScheme(.light)
        .fullScreenCover(item: $recipe) { CookingView(recipe: $0) }
        .onChange(of: recipe?.id) { updateIdleTimer() }
        .onChange(of: phase) { updateIdleTimer() }
    }

    private func updateIdleTimer() {
        UIApplication.shared.isIdleTimerDisabled = recipe != nil && phase == .active
    }
}

private struct MealWebView: UIViewRepresentable {
    let cook: (CookingRecipe) -> Void
    let failed: () -> Void

    func makeCoordinator() -> WebClient { WebClient() }

    func makeUIView(context: Context) -> WKWebView {
        let client = context.coordinator
        client.cook = cook
        client.failed = failed
        client.openLink = { url in UIApplication.shared.open(url) }
        guard let file = Bundle.main.url(forResource: "Server", withExtension: "txt"),
            let address = try? String(contentsOf: file, encoding: .utf8),
            let server = try? Server(address.trimmingCharacters(in: .whitespacesAndNewlines)),
            let root = Bundle.main.url(forResource: "Web", withExtension: nil)
        else {
            DispatchQueue.main.async { failed() }
            return WKWebView()
        }
        let view = client.makeView(transport: WebTransport(root: root, server: server))
        view.configuration.userContentController.addScriptMessageHandler(
            PhotoPicker(), contentWorld: .page, name: "photos")
        view.isOpaque = false
        view.backgroundColor = .clear
        view.scrollView.contentInsetAdjustmentBehavior = .never
        view.scrollView.bounces = false
        view.scrollView.keyboardDismissMode = .interactive
        view.load(URLRequest(url: WebTransport.home))
        return view
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}
}
