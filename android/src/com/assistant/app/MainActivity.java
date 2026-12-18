package com.assistant.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Тонкая нативная оболочка: показывает локальный сервер ассистента в WebView.
 * Адрес сервера задаётся при первом запуске и меняется кнопкой ⚙.
 */
public class MainActivity extends Activity {

    private static final String PREFS = "assistant";
    private static final String KEY_URL = "server_url";
    private static final String DEFAULT_URL = "https://asist24.ru";
    private static final String FALLBACK_URL = "https://167.17.182.252.nip.io";
    private static final int BG = 0xFF0B1220;
    private static final int TEXT = 0xFFE8EEFC;
    private static final int MUTED = 0xFF93A4C4;

    private WebView web;
    private TextView banner;
    private SharedPreferences prefs;
    private String serverUrl;
    private boolean triedFallback = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        serverUrl = prefs.getString(KEY_URL, "");

        Window window = getWindow();
        window.setStatusBarColor(BG);
        window.setNavigationBarColor(BG);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);

        root.addView(buildHeader(), new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(52)));

        banner = new TextView(this);
        banner.setText("Нет связи с сервером. Проверьте адрес и Wi-Fi — нажмите, чтобы повторить.");
        banner.setTextColor(0xFFFFD08A);
        banner.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        banner.setBackgroundColor(0xFF3A2A12);
        banner.setPadding(dp(14), dp(8), dp(14), dp(8));
        banner.setVisibility(View.GONE);
        banner.setOnClickListener(v -> reload());
        root.addView(banner, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        FrameLayout frame = new FrameLayout(this);
        web = new WebView(this);
        configureWeb();
        frame.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(frame, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        setContentView(root);

        if (serverUrl.isEmpty()) {
            askServerUrl(true);
        } else {
            reload();
        }
    }

    private View buildHeader() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(BG);
        bar.setPadding(dp(16), 0, dp(8), 0);

        TextView title = new TextView(this);
        title.setText("Ассистент");
        title.setTextColor(TEXT);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
        title.setTypeface(null, android.graphics.Typeface.BOLD);
        bar.addView(title, new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        bar.addView(actionButton("⟳", v -> reload()));
        bar.addView(actionButton("⚙", v -> askServerUrl(false)));
        return bar;
    }

    private TextView actionButton(String label, View.OnClickListener listener) {
        TextView button = new TextView(this);
        button.setText(label);
        button.setTextColor(TEXT);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
        button.setGravity(Gravity.CENTER);
        button.setWidth(dp(44));
        button.setHeight(dp(44));
        button.setOnClickListener(listener);
        return button;
    }

    private void configureWeb() {
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);
        settings.setAllowFileAccess(false);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        settings.setMediaPlaybackRequiresUserGesture(true);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        }
        web.setBackgroundColor(BG);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                banner.setVisibility(View.GONE);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request,
                                        WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    if (!triedFallback && serverUrl != null
                            && serverUrl.startsWith(DEFAULT_URL)) {
                        triedFallback = true;
                        serverUrl = FALLBACK_URL;
                        web.loadUrl(FALLBACK_URL);
                        return;
                    }
                    banner.setVisibility(View.VISIBLE);
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String scheme = uri.getScheme() == null ? "" : uri.getScheme();
                if (scheme.equals("http") || scheme.equals("https")) {
                    return false;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception ignored) {
                    // нет приложения под этот тип ссылки — молча игнорируем
                }
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient());
    }

    private void reload() {
        if (serverUrl == null || serverUrl.isEmpty()) {
            askServerUrl(true);
            return;
        }
        banner.setVisibility(View.GONE);
        web.loadUrl(serverUrl);
    }

    private void askServerUrl(final boolean firstRun) {
        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(serverUrl.isEmpty() ? DEFAULT_URL : serverUrl);
        input.setSelection(input.getText().length());
        input.setHint("https://asist24.ru");

        TextView hint = new TextView(this);
        hint.setText("Адрес показан в окне сервера на компьютере. Телефон должен быть в той же Wi-Fi сети.");
        hint.setTextColor(MUTED);
        hint.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        hint.setPadding(dp(20), 0, dp(20), dp(4));

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.addView(input, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        box.addView(hint);

        new AlertDialog.Builder(this)
                .setTitle("Адрес сервера ассистента")
                .setView(box)
                .setCancelable(!firstRun)
                .setPositiveButton("Сохранить", (dialog, which) -> {
                    String value = input.getText().toString().trim();
                    if (value.isEmpty()) {
                        Toast.makeText(this, "Адрес не может быть пустым", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    if (!value.startsWith("http://") && !value.startsWith("https://")) {
                        value = "http://" + value;
                    }
                    while (value.endsWith("/")) {
                        value = value.substring(0, value.length() - 1);
                    }
                    serverUrl = value;
                    prefs.edit().putString(KEY_URL, value).apply();
                    reload();
                })
                .show();
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null && serverUrl != null && !serverUrl.isEmpty()
                && web.getUrl() != null) {
            web.reload();
        }
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
        }
        super.onDestroy();
    }

    private int dp(float value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
