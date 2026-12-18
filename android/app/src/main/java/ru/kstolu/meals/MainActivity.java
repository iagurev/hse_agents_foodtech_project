package ru.kstolu.meals;

import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.content.Intent;
import android.os.Bundle;
import android.text.InputType;
import android.webkit.CookieManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.widget.EditText;
import android.widget.FrameLayout;
import androidx.activity.OnBackPressedCallback;
import androidx.webkit.WebMessageCompat;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;
import java.util.Collections;
import java.util.Set;

public final class MainActivity extends Screen {
    private WebView web;
    private PhotoChooser photos;
    private FrameLayout container;
    private AlertDialog dialog;

    @Override @SuppressLint("SetJavaScriptEnabled")
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        String address = BuildConfig.DEBUG
                ? getPreferences(MODE_PRIVATE).getString("server", BuildConfig.SERVER) : BuildConfig.SERVER;
        Server server = new Server(address, BuildConfig.DEBUG);
        container = new FrameLayout(this);
        web = new WebView(this);
        container.addView(web);
        showContent(container);
        WebSettings settings = web.getSettings();
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setDomStorageEnabled(true);
        settings.setJavaScriptEnabled(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);
        web.setWebViewClient(new LocalClient(this, server));
        photos = new PhotoChooser(this, server);
        web.setWebChromeClient(photos);
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            Set<String> allowed = Collections.singleton(server.origin);
            WebViewCompat.addWebMessageListener(web, "kstoluPhotos", allowed,
                    (view, message, origin, main, reply) -> {
                        if (main && message.getType() == WebMessageCompat.TYPE_STRING
                                && "clear".equals(message.getData())) photos.clear();
                    });
            WebViewCompat.addWebMessageListener(web, "kstoluCook", allowed,
                    (view, message, origin, main, reply) -> {
                        if (!main || message.getType() != WebMessageCompat.TYPE_STRING) return;
                        String value = message.getData();
                        if (value != null && value.length() <= 65536 && hasWindowFocus()) {
                            startActivity(new Intent(this, CookingActivity.class).putExtra("recipe", value));
                        }
                    });
            if (BuildConfig.DEBUG) {
                WebViewCompat.addWebMessageListener(web, "kstoluServer", allowed,
                        (view, message, origin, main, reply) -> {
                            if (main && hasWindowFocus()) chooseServer(server.origin);
                        });
            }
        }
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() {
                web.evaluateJavascript("window.kstoluBack?.()", handled -> {
                    if (!"true".equals(handled)) moveTaskToBack(true);
                });
            }
        });
        String route = state == null ? "" : state.getString("hash", "");
        web.loadUrl(server.origin + "/" + route);
    }

    private void chooseServer(String current) {
        if (dialog != null && dialog.isShowing()) return;
        EditText field = new EditText(this);
        field.setSingleLine();
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        field.setText(current);
        field.setSelectAllOnFocus(true);
        FrameLayout input = new FrameLayout(this);
        int padding = Math.round(20 * getResources().getDisplayMetrics().density);
        input.setPadding(padding, 0, padding, 0);
        input.addView(field);
        dialog = new AlertDialog.Builder(this)
                .setTitle(R.string.server).setMessage(R.string.server_hint).setView(input)
                .setNegativeButton(R.string.cancel, null)
                .setNeutralButton(R.string.default_server, null)
                .setPositiveButton(R.string.connect, null).show();
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener(v -> field.setText(BuildConfig.SERVER));
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            try {
                Server next = new Server(field.getText().toString(), true);
                dialog.dismiss();
                if (next.origin.equals(current)) return;
                getPreferences(MODE_PRIVATE).edit().putString("server", next.origin).apply();
                // Cookies are scoped to a host, not a port. Never send an old session to a new backend.
                CookieManager.getInstance().removeAllCookies(ignored -> recreate());
            } catch (IllegalArgumentException e) {
                field.setError(getString(R.string.invalid_server));
            }
        });
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        String url = web.getUrl();
        if (url != null && url.contains("#/")) state.putString("hash", url.substring(url.indexOf("#/")));
    }

    @Override protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();
    }

    @Override protected void onDestroy() {
        photos.clear();
        if (dialog != null) dialog.dismiss();
        container.removeView(web);
        web.destroy();
        super.onDestroy();
    }
}
