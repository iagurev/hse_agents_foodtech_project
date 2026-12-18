package ru.kstolu.meals;

import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.res.AssetManager;
import android.net.Uri;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;
import java.io.IOException;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

final class LocalClient extends WebViewClient {
    private static final String POLICY = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            + "font-src 'self' data:; img-src 'self' data: blob:; connect-src 'self'; base-uri 'none'; form-action 'none'";
    private final Server server;
    private final AssetManager assets;
    private final MainActivity activity;

    LocalClient(MainActivity activity, Server server) {
        this.activity = activity;
        this.assets = activity.getAssets();
        this.server = server;
    }

    @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
        Uri url = request.getUrl();
        Server.Route route = server.route(url.toString(), request.isForMainFrame(), request.getMethod());
        if (route == Server.Route.API) return null;
        if (route != Server.Route.BLOCK) {
            String name = route == Server.Route.INDEX ? "index.html" : url.getEncodedPath().substring(1);
            String type = switch (name.substring(name.lastIndexOf('.') + 1)) {
                case "js" -> "text/javascript";
                case "css" -> "text/css";
                case "woff", "woff2" -> "font/" + name.substring(name.lastIndexOf('.') + 1);
                default -> "text/html";
            };
            Map<String, String> headers = new HashMap<>();
            headers.put("Content-Security-Policy", POLICY);
            headers.put("Cache-Control", "no-store");
            headers.put("X-Content-Type-Options", "nosniff");
            try {
                return new WebResourceResponse(type, type.startsWith("text/") ? "UTF-8" : null,
                        200, "OK", headers, assets.open(name));
            } catch (IOException ignored) {
                // Missing local assets must never fall back to code served over the network.
            }
        }
        return new WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", Collections.emptyMap(), null);
    }

    @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        Uri url = request.getUrl();
        if (!request.isForMainFrame()) return true;
        if (server.route(url.toString(), true, request.getMethod()) == Server.Route.INDEX) return false;
        if (request.hasGesture() && !request.isRedirect() && url.getHost() != null
                && ("https".equals(url.getScheme()) || "http".equals(url.getScheme()))) {
            try {
                activity.startActivity(new Intent(Intent.ACTION_VIEW, url).addCategory(Intent.CATEGORY_BROWSABLE));
            } catch (ActivityNotFoundException e) {
                Toast.makeText(activity, R.string.no_browser, Toast.LENGTH_SHORT).show();
            }
        }
        return true;
    }

    @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
        activity.recreate();
        return true;
    }
}
