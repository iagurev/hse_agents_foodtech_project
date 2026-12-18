import AVFoundation
import PhotosUI
import UniformTypeIdentifiers
import WebKit

@MainActor
final class PhotoPicker: NSObject, WKScriptMessageHandlerWithReply, PHPickerViewControllerDelegate,
    UIImagePickerControllerDelegate, UINavigationControllerDelegate
{
    private var reply: (@MainActor @Sendable (Any?, String?) -> Void)?

    func userContentController(
        _ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
        replyHandler: @escaping @MainActor @Sendable (Any?, String?) -> Void
    ) {
        guard reply == nil, message.frameInfo.isMainFrame,
            let url = message.frameInfo.request.url, WebTransport.isLocal(url),
            let presenter = message.webView?.window?.rootViewController,
            presenter.presentedViewController == nil,
            let body = message.body as? [String: Any],
            let limit = body["limit"] as? Int, (1...5).contains(limit),
            let source = body["source"] as? String, ["gallery", "camera"].contains(source)
        else {
            replyHandler(nil, "Не удалось открыть выбор фото.")
            return
        }
        reply = replyHandler
        if source == "gallery" {
            var configuration = PHPickerConfiguration()
            configuration.filter = .images
            configuration.selectionLimit = limit
            configuration.selection = .ordered
            let picker = PHPickerViewController(configuration: configuration)
            picker.delegate = self
            presenter.present(picker, animated: true)
        } else {
            Task { await openCamera(from: presenter) }
        }
    }

    private func openCamera(from presenter: UIViewController) async {
        guard UIImagePickerController.isSourceTypeAvailable(.camera) else {
            finish(error: "Камера недоступна. Выберите фото из галереи.")
            return
        }
        guard await AVCaptureDevice.requestAccess(for: .video) else {
            finish(error: "Разрешите доступ к камере в настройках или выберите фото из галереи.")
            return
        }
        let camera = UIImagePickerController()
        camera.sourceType = .camera
        camera.delegate = self
        camera.modalPresentationStyle = .fullScreen
        presenter.present(camera, animated: true)
    }

    private func finish(_ photos: [String] = [], error: String? = nil) {
        let callback = reply
        reply = nil
        callback?(error == nil ? photos : nil, error)
    }

    private func encode(_ image: UIImage) -> String? {
        let scale = min(1, 1600 / max(image.size.width, image.size.height))
        let size = CGSize(width: image.size.width * scale, height: image.size.height * scale)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        format.opaque = true
        let renderer = UIGraphicsImageRenderer(size: size, format: format)
        let data = renderer.jpegData(withCompressionQuality: 0.9) { _ in
            image.draw(in: CGRect(origin: .zero, size: size))
        }
        return data.isEmpty ? nil : data.base64EncodedString()
    }

    func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
        picker.dismiss(animated: true)
        finish()
    }

    func imagePickerController(
        _ picker: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]
    ) {
        picker.dismiss(animated: true)
        guard let image = info[.originalImage] as? UIImage, let photo = encode(image) else {
            finish(error: "Не удалось обработать снимок.")
            return
        }
        finish([photo])
    }

    func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
        picker.dismiss(animated: true)
        Task {
            var photos: [String] = []
            for result in results {
                let data: Data? = await withCheckedContinuation { continuation in
                    result.itemProvider.loadDataRepresentation(forTypeIdentifier: UTType.image.identifier) {
                        data, _ in continuation.resume(returning: data)
                    }
                }
                guard let data, let image = UIImage(data: data), let photo = encode(image) else {
                    finish(error: "Не удалось открыть фото. Выберите другой снимок.")
                    return
                }
                photos.append(photo)
            }
            finish(photos)
        }
    }
}
