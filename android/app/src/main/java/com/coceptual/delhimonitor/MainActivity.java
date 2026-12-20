package com.coceptual.delhimonitor;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.NotificationManager;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.Settings;
import android.speech.RecognizerIntent;
import android.text.InputType;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.Toast;
import androidx.core.content.FileProvider;
import com.google.firebase.messaging.FirebaseMessaging;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Shows the server's /app screens. Alerts, WhatsApp sharing and phone settings are done natively. */
public class MainActivity extends Activity {
    private final ExecutorService background = Executors.newSingleThreadExecutor();
    private WebView web;
    private String server;
    private boolean loaded;
    private boolean demo;
    private static final int SPEECH = 7;
    private static final String DEMO = "file:///android_asset/demo/index.html";

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        web = new WebView(this);
        web.setBackgroundColor(0xFFFFC800);
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);
        web.setVerticalScrollBarEnabled(false);
        bars(0xFFFFC800, true);
        setContentView(web);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.addJavascriptInterface(new Bridge(), "Native");
        web.setWebViewClient(new Client());
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
        server = App.server(this);
        demo = server.isEmpty() && App.prefs(this).getBoolean("demo", false);
        if (server.isEmpty() && !demo) askServer();
        else load(getIntent());
    }

    private void load(Intent i) {
        if (demo) {
            web.loadUrl(DEMO);
            return;
        }
        int report = i == null ? 0 : i.getIntExtra("report", 0);
        web.loadUrl(server + "/app" + (report > 0 ? "?report=" + report : ""));
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        setIntent(i);
        int report = i.getIntExtra("report", 0);
        if (report <= 0 || (server.isEmpty() && !demo)) return;
        if (loaded) js("window.openReport&&openReport(" + report + ")");
        else load(i);
    }

    @Override
    public void onBackPressed() {
        web.evaluateJavascript("!!(window.goBack&&goBack())", r -> {
            if (!"true".equals(r)) moveTaskToBack(true);
        });
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != SPEECH || result != RESULT_OK || data == null) return;
        ArrayList<String> said = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
        if (said != null && !said.isEmpty()) js("window.onSpeech&&onSpeech(" + JSONObject.quote(said.get(0)) + ")");
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (loaded) js("window.appResumed&&appResumed()");
    }

    /** Colours the status and navigation bars like the screen, with dark or light icons. */
    private void bars(int color, boolean darkIcons) {
        getWindow().setStatusBarColor(color);
        int flags = darkIcons ? View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR : 0;
        getWindow().getDecorView().setSystemUiVisibility(flags);
    }

    @Override
    protected void onPause() {
        CookieManager.getInstance().flush(); // keep the login even if the phone closes the app
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        background.shutdownNow();
        web.destroy();
        super.onDestroy();
    }

    private void askServer() {
        EditText box = new EditText(this);
        box.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        box.setText(server.isEmpty() ? "https://" : server);
        AlertDialog d = new AlertDialog.Builder(this).setTitle(R.string.server_title).setView(box)
                .setMessage(R.string.server_help)
                .setCancelable(false).setPositiveButton(R.string.save, null)
                .setNeutralButton(R.string.see_demo, (x, w) -> {
                    demo = true;
                    server = "";
                    App.prefs(this).edit().putBoolean("demo", true).remove("server").apply();
                    load(null);
                }).create();
        d.show();
        d.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            Uri u = Uri.parse(box.getText().toString().trim());
            if (!"https".equals(u.getScheme()) || u.getHost() == null || u.getHost().isEmpty()) {
                toast(R.string.bad_server);
                return;
            }
            server = "https://" + u.getEncodedAuthority();
            demo = false;
            App.prefs(this).edit().putString("server", server).remove("demo").apply();
            d.dismiss();
            load(null);
        });
    }

    private void js(String code) {
        web.evaluateJavascript(code, null);
    }

    private void toast(int text) {
        Toast.makeText(this, text, Toast.LENGTH_LONG).show();
    }

    private void open(Intent i) {
        try {
            startActivity(i);
        } catch (ActivityNotFoundException | SecurityException e) {
            startActivity(new Intent(Settings.ACTION_SETTINGS));
        }
    }

    private void fetchToken() {
        if (!App.startFirebase(this)) return;
        FirebaseMessaging.getInstance().getToken().addOnSuccessListener(this, token -> {
            App.prefs(this).edit().putString("token", token).apply();
            js("window.onToken&&onToken(" + JSONObject.quote(token) + ")");
        });
    }

    private void toWhatsApp(Intent i) {
        for (String app : new String[]{"com.whatsapp", "com.whatsapp.w4b"}) {
            try {
                startActivity(new Intent(i).setPackage(app));
                return;
            } catch (ActivityNotFoundException e) {
                // Try WhatsApp Business next.
            }
        }
        toast(R.string.no_whatsapp);
    }

    /** Runs in the background: saves the clippings to the cache and hands them to WhatsApp. */
    private void downloadAndShare(String json) {
        File dir = new File(getCacheDir(), "share");
        ArrayList<Uri> uris = new ArrayList<>();
        try {
            File[] old = dir.listFiles();
            long hourAgo = System.currentTimeMillis() - 3600_000L;
            if (old != null) for (File f : old) if (f.lastModified() < hourAgo) f.delete();
            if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("cache");
            JSONArray list = new JSONArray(json);
            String cookie = CookieManager.getInstance().getCookie(server);
            for (int n = 0; n < list.length(); n++) {
                String path = list.getString(n);
                if (!path.matches("/media/[\\w-]+\\.jpg")) throw new IOException("path");
                File out = new File(dir, path.substring("/media/".length()));
                if (!out.exists()) download(path, cookie, out);
                uris.add(FileProvider.getUriForFile(this, getPackageName() + ".files", out));
            }
        } catch (IOException | JSONException e) {
            runOnUiThread(() -> toast(R.string.images_failed));
            return;
        }
        if (uris.isEmpty()) return;
        Intent i = new Intent(uris.size() == 1 ? Intent.ACTION_SEND : Intent.ACTION_SEND_MULTIPLE).setType("image/jpeg")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if (uris.size() == 1) i.putExtra(Intent.EXTRA_STREAM, uris.get(0));
        else i.putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris);
        ClipData clip = ClipData.newRawUri("", uris.get(0));
        for (int n = 1; n < uris.size(); n++) clip.addItem(new ClipData.Item(uris.get(n)));
        i.setClipData(clip);
        runOnUiThread(() -> toWhatsApp(i));
    }

    private void download(String path, String cookie, File out) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(server + path).openConnection();
        File part = new File(out.getPath() + ".part");
        try {
            c.setConnectTimeout(15000);
            c.setReadTimeout(30000);
            if (cookie != null) c.setRequestProperty("Cookie", cookie);
            if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode());
            try (InputStream in = c.getInputStream(); OutputStream o = new FileOutputStream(part)) {
                byte[] buf = new byte[16384];
                int got;
                while ((got = in.read(buf)) > 0) o.write(buf, 0, got);
            }
            if (!part.renameTo(out)) throw new IOException("rename");
        } finally {
            c.disconnect();
        }
    }

    /** The only functions a page can call. Pages from any other site never load in this view. */
    private class Bridge {
        @JavascriptInterface public int version() { return BuildConfig.VERSION_CODE; }
        @JavascriptInterface public String versionName() { return BuildConfig.VERSION_NAME; }
        @JavascriptInterface public String token() { return App.prefs(MainActivity.this).getString("token", ""); }

        @JavascriptInterface
        public void bars(String color, boolean darkIcons) {
            if (!color.matches("#[0-9a-fA-F]{6}")) return;
            runOnUiThread(() -> MainActivity.this.bars(Color.parseColor(color), darkIcons));
        }

        /** Demo only: a sample alert after five seconds, so the phone can be locked first. */
        @JavascriptInterface
        public void demoAlert(int id, String title, String body) {
            if (!demo) return;
            Context c = getApplicationContext();
            new Handler(Looper.getMainLooper()).postDelayed(() -> PushService.show(c, id, id, title, body,
                    System.currentTimeMillis() + 5 * 60_000L, false), 5000);
        }

        /** Speech to text by the phone's own voice typing, Hindi first. The text comes back to the page. */
        @JavascriptInterface
        public void listen() {
            runOnUiThread(() -> {
                Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "hi-IN")
                        .putExtra(RecognizerIntent.EXTRA_PROMPT, getString(R.string.speak_now));
                try {
                    startActivityForResult(i, SPEECH);
                } catch (ActivityNotFoundException e) {
                    toast(R.string.no_speech);
                }
            });
        }

        @JavascriptInterface
        public void changeServer() { runOnUiThread(MainActivity.this::askServer); }

        @JavascriptInterface
        public void buzz(int ms) {
            Vibrator v = getSystemService(Vibrator.class);
            if (v == null || ms <= 0 || ms > 200) return;
            if (Build.VERSION.SDK_INT >= 26) {
                v.vibrate(VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE));
            } else {
                v.vibrate(ms);
            }
        }

        @JavascriptInterface
        public void setFirebase(String json) {
            App.prefs(MainActivity.this).edit().putString("firebase", json).apply();
            runOnUiThread(MainActivity.this::fetchToken);
        }

        @JavascriptInterface
        public void shareText(String text) {
            Intent i = new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text);
            runOnUiThread(() -> toWhatsApp(i));
        }

        @JavascriptInterface
        public void shareImages(String json) {
            runOnUiThread(() -> toast(R.string.preparing));
            background.execute(() -> downloadAndShare(json));
        }

        @JavascriptInterface
        public void clearAlert(int id) { getSystemService(NotificationManager.class).cancel(id); }

        @JavascriptInterface
        public void openUrl(String url) {
            if (url.startsWith("https://")) runOnUiThread(() -> open(new Intent(Intent.ACTION_VIEW, Uri.parse(url))));
        }

        @JavascriptInterface
        public void batterySettings() {
            runOnUiThread(() -> open(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getPackageName()))));
        }

        @JavascriptInterface
        public void notificationSettings() {
            runOnUiThread(() -> open(Build.VERSION.SDK_INT >= 26
                    ? new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName())
                    : new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName()))));
        }
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            Uri u = r.getUrl();
            if ("https".equals(u.getScheme()) && server.equals("https://" + u.getEncodedAuthority())) return false;
            if ("https".equals(u.getScheme()) || "http".equals(u.getScheme())) open(new Intent(Intent.ACTION_VIEW, u));
            return true;
        }

        @Override
        public void onPageFinished(WebView v, String url) {
            loaded = demo ? url.startsWith(DEMO) : !server.isEmpty() && url.startsWith(server);
        }

        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (!r.isForMainFrame() || isFinishing()) return;
            v.loadUrl("about:blank");
            new AlertDialog.Builder(MainActivity.this).setMessage(R.string.no_internet).setCancelable(false)
                    .setPositiveButton(R.string.retry, (d, w) -> load(getIntent()))
                    .setNegativeButton(R.string.change_server, (d, w) -> askServer()).show();
        }
    }
}
