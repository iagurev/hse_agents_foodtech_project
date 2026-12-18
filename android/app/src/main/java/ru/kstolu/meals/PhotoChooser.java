package ru.kstolu.meals;

import android.content.ActivityNotFoundException;
import android.net.Uri;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebView;
import android.widget.Toast;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.PickVisualMediaRequest;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.content.FileProvider;
import java.io.File;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

final class PhotoChooser extends WebChromeClient {
    private final MainActivity activity;
    private final Server server;
    private final ActivityResultLauncher<Uri> camera;
    private final ActivityResultLauncher<PickVisualMediaRequest> gallery;
    private final List<File> captures = new ArrayList<>();
    private ValueCallback<Uri[]> pending;
    private File capture;
    private Uri destination;

    PhotoChooser(MainActivity activity, Server server) {
        this.activity = activity;
        this.server = server;
        camera = activity.registerForActivityResult(new ActivityResultContracts.TakePicture(), success -> {
            if (capture == null) return;
            if (success && capture.length() > 0) {
                captures.add(capture);
                capture = null;
                finish(new Uri[]{destination});
            } else {
                if (success) showError();
                finish(null);
            }
        });
        gallery = activity.registerForActivityResult(
                new ActivityResultContracts.PickMultipleVisualMedia(5), images -> {
                    for (Uri uri : images) {
                        if (!"content".equals(uri.getScheme())
                                || (activity.getPackageName() + ".photos").equals(uri.getAuthority())) {
                            showError();
                            finish(null);
                            return;
                        }
                    }
                    finish(images.isEmpty() ? null : images.toArray(new Uri[0]));
                });
    }

    @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                               FileChooserParams params) {
        String url = view.getUrl();
        if (pending != null || url == null || server.route(url, true, "GET") != Server.Route.INDEX
                || !url.split("\\?", 2)[0].equals(server.origin + "/#/inventory")) {
            callback.onReceiveValue(null);
            return true;
        }
        pending = callback;
        try {
            if (params.isCaptureEnabled()) {
                File directory = new File(activity.getCacheDir(), "inventory");
                if (!directory.isDirectory() && !directory.mkdirs()) throw new IOException();
                capture = File.createTempFile("photo-", ".jpg", directory);
                destination = FileProvider.getUriForFile(activity, activity.getPackageName() + ".photos", capture);
                camera.launch(destination);
            } else {
                gallery.launch(new PickVisualMediaRequest.Builder()
                        .setMediaType(ActivityResultContracts.PickVisualMedia.ImageOnly.INSTANCE).build());
            }
        } catch (ActivityNotFoundException | SecurityException | IOException | IllegalArgumentException error) {
            showError();
            finish(null);
        }
        return true;
    }

    private void showError() {
        Toast.makeText(activity, "Не удалось получить фото. Попробуйте другой способ.", Toast.LENGTH_LONG).show();
    }

    private void finish(Uri[] result) {
        if (capture != null) capture.delete();
        capture = null;
        destination = null;
        ValueCallback<Uri[]> callback = pending;
        pending = null;
        if (callback != null) callback.onReceiveValue(result);
    }

    void clear() {
        finish(null);
        for (File file : captures) file.delete();
        captures.clear();
    }
}
