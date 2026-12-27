package com.fatherman.randomoctavepiano;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.webkit.JavascriptInterface;
import android.graphics.Insets;
import android.media.AudioManager;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

/** Full screen shell (upright or sideways) around the piano page in assets/www. */
public class MainActivity extends Activity {
    private static final String HOST = "appassets.androidplatform.net";
    private WebView web;
    private Sound sound;
    private String cut = "";
    private static final int SAVE = 1, OPEN = 2, BIGGEST = 200_000;
    private String toSave;          // the backup waiting for the person to choose where it goes
    private String toTell;          // an answer for the page that arrived before the page was ready
    private boolean ready;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        if ((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0) {
            WebView.setWebContentsDebuggingEnabled(true);
        }
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);                  // saved settings
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);                            // keep the header from wrapping
        web.setOnLongClickListener(v -> true);         // holding pedal or replay is not a "long press"
        web.setHapticFeedbackEnabled(false);
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);
        web.setBackgroundColor(getColor(R.color.page));
        web.setWebViewClient(new LocalFiles());
        web.addJavascriptInterface(new Files(), "AndroidFiles");
        sound = new Sound(this);
        web.addJavascriptInterface(sound, "NativeAudio");
        if (state != null) toSave = state.getString("toSave");

        // Use the whole screen. The page is told how big the camera strip is, so its background fills it.
        WindowManager.LayoutParams window = getWindow().getAttributes();
        window.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        getWindow().setAttributes(window);
        getWindow().setDecorFitsSystemWindows(false); // or Android keeps the camera strip for itself
        FrameLayout screen = new FrameLayout(this);
        screen.setBackgroundColor(getColor(R.color.page));
        screen.addView(web);
        screen.setOnApplyWindowInsetsListener((v, insets) -> {
            Insets camera = insets.getInsets(WindowInsets.Type.displayCutout());
            float dp = getResources().getDisplayMetrics().density;
            cut = String.format(Locale.US, "window.cut&&cut(%.1f,%.1f,%.1f,%.1f)",
                    camera.top / dp, camera.right / dp, camera.bottom / dp, camera.left / dp);
            web.evaluateJavascript(cut, null);
            return WindowInsets.CONSUMED;
        });
        setContentView(screen);
        web.loadUrl("https://" + HOST + "/index.html");
    }

    /** Backup: the page asks for the phone's own "save file" and "open file" screens. */
    private class Files {
        @JavascriptInterface
        public void save(String name, String text) {
            runOnUiThread(() -> {
                toSave = text;
                pick(new Intent(Intent.ACTION_CREATE_DOCUMENT).setType("application/json")
                        .putExtra(Intent.EXTRA_TITLE, name), SAVE);
            });
        }

        @JavascriptInterface
        public void open() {
            runOnUiThread(() -> pick(new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*"), OPEN));
        }
    }

    private void pick(Intent intent, int code) {
        try {
            startActivityForResult(intent.addCategory(Intent.CATEGORY_OPENABLE), code);
        } catch (ActivityNotFoundException e) {
            tell(code == SAVE ? "backupSaved(false)" : "backupOpened(null)");
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (result != RESULT_OK || data == null || data.getData() == null) return;   // backed out
        Uri file = data.getData();
        if (code == SAVE) tell("backupSaved(" + write(file, toSave) + ")");
        else if (code == OPEN) {
            String text = read(file);
            tell("backupOpened(" + (text == null ? "null" : JSONObject.quote(text)) + ")");
        }
    }

    private boolean write(Uri file, String text) {
        if (text != null) {
            try (OutputStream out = getContentResolver().openOutputStream(file, "wt")) {
                out.write(text.getBytes(StandardCharsets.UTF_8));
                return true;
            } catch (IOException | RuntimeException e) {
                // fall through and remove the unfinished file
            }
        }
        try {
            DocumentsContract.deleteDocument(getContentResolver(), file);
        } catch (IOException | RuntimeException ignored) {
        }
        return false;
    }

    /** The file's text, or null if it can't be read or is far too big to be a backup. */
    private String read(Uri file) {
        try (InputStream in = getContentResolver().openInputStream(file)) {
            ByteArrayOutputStream all = new ByteArrayOutputStream();
            byte[] part = new byte[4096];
            for (int n; (n = in.read(part)) > 0; ) {
                all.write(part, 0, n);
                if (all.size() > BIGGEST) return null;
            }
            return new String(all.toByteArray(), StandardCharsets.UTF_8);
        } catch (IOException | RuntimeException e) {
            return null;
        }
    }

    private void tell(String call) {
        if (ready) web.evaluateJavascript(call, null);
        else toTell = call;
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putString("toSave", toSave);
    }

    /** Serves the files packed in the app as if they came from a website. */
    private class LocalFiles extends WebViewClient {
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            if (!HOST.equals(request.getUrl().getHost())) return null;
            String path = request.getUrl().getPath();
            String type = path.endsWith(".html") ? "text/html"
                    : path.endsWith(".js") ? "application/javascript"
                    : path.endsWith(".json") ? "application/json" : "application/octet-stream";
            try {
                return new WebResourceResponse(type, "utf-8", getAssets().open("www" + path));
            } catch (IOException e) {
                return new WebResourceResponse("text/plain", "utf-8", 404, "Not found",
                        null, new ByteArrayInputStream(new byte[0]));
            }
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            view.evaluateJavascript(cut, null);
            ready = true;
            if (toTell != null) {
                view.evaluateJavascript(toTell, null);
                toTell = null;
            }
        }

        /** Sound credit links open in the phone's browser, not inside the piano. */
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            if (HOST.equals(request.getUrl().getHost())) return false;
            try {
                // The button beside Update: the phone's security page, where Auto Blocker is.
                startActivity("fatherman".equals(request.getUrl().getScheme())
                        ? new Intent(android.provider.Settings.ACTION_SECURITY_SETTINGS)
                        : new Intent(Intent.ACTION_VIEW, request.getUrl()));
            } catch (ActivityNotFoundException ignored) {
            }
            return true;
        }
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (!hasFocus) return;
        WindowInsetsController bars = getWindow().getInsetsController();
        if (bars != null) {
            bars.hide(WindowInsets.Type.systemBars());
            bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        web.onPause();
        sound.pause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        sound.resume();
    }

    @Override
    protected void onDestroy() {
        sound.pause();
        web.destroy();
        super.onDestroy();
    }
}
