package com.coceptual.delhimonitor;

import android.content.Context;
import android.webkit.CookieManager;
import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** A small POST to our own server with the app's login. Call it off the main thread. */
final class Net {
    private Net() { }

    static boolean post(Context c, String path, String json) {
        String server = App.server(c);
        if (server.isEmpty()) return false;
        String cookie = CookieManager.getInstance().getCookie(server);
        if (cookie == null) return false;
        HttpURLConnection h = null;
        try {
            h = (HttpURLConnection) new URL(server + path).openConnection();
            h.setConnectTimeout(8000);
            h.setReadTimeout(8000);
            h.setRequestMethod("POST");
            h.setDoOutput(true);
            h.setRequestProperty("Content-Type", "application/json");
            h.setRequestProperty("X-App", "1");
            h.setRequestProperty("Cookie", cookie);
            try (OutputStream o = h.getOutputStream()) {
                o.write(json.getBytes(StandardCharsets.UTF_8));
            }
            int code = h.getResponseCode();
            return code >= 200 && code < 300;
        } catch (IOException e) {
            return false;
        } finally {
            if (h != null) h.disconnect();
        }
    }
}
