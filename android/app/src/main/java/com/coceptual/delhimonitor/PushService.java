package com.coceptual.delhimonitor;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Intent;
import android.webkit.CookieManager;
import androidx.core.app.NotificationCompat;
import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;
import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import org.json.JSONException;
import org.json.JSONObject;

public class PushService extends FirebaseMessagingService {
    private static final int TEST_ID = 1000000000;

    @Override
    public void onMessageReceived(RemoteMessage m) {
        Map<String, String> d = m.getData();
        String type = d.get("type");
        int id = number(d.get("report_id"));
        NotificationManager nm = getSystemService(NotificationManager.class);
        if ("clear".equals(type)) {
            nm.cancel(id);
            return;
        }
        if (!"report".equals(type) && !"test".equals(type)) return;
        int nid = "test".equals(type) ? TEST_ID : id;
        Intent open = new Intent(this, MainActivity.class).putExtra("report", id)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        Notification n = new NotificationCompat.Builder(this, App.CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(d.get("title"))
                .setContentText(d.get("body"))
                .setStyle(new NotificationCompat.BigTextStyle().bigText(d.get("body")))
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setDefaults(NotificationCompat.DEFAULT_ALL)
                .setCategory(NotificationCompat.CATEGORY_MESSAGE)
                .setAutoCancel(true)
                .setContentIntent(PendingIntent.getActivity(this, nid, open,
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE))
                .build();
        nm.notify(nid, n);
    }

    private static int number(String s) {
        try {
            return s == null ? 0 : Integer.parseInt(s);
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    /** Firebase sometimes changes a phone's address. Tell the server at once (this runs off the main thread). */
    @Override
    public void onNewToken(String token) {
        App.prefs(this).edit().putString("token", token).apply();
        String server = App.server(this);
        if (server.isEmpty()) return;
        String cookie = CookieManager.getInstance().getCookie(server);
        if (cookie == null) return;
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(server + "/api/device").openConnection();
            c.setConnectTimeout(8000);
            c.setReadTimeout(8000);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.setRequestProperty("X-App", "1");
            c.setRequestProperty("Cookie", cookie);
            try (OutputStream o = c.getOutputStream()) {
                o.write(new JSONObject().put("token", token).toString().getBytes(StandardCharsets.UTF_8));
            }
            c.getResponseCode();
        } catch (IOException | JSONException e) {
            // The app sends it again the next time it is opened.
        } finally {
            if (c != null) c.disconnect();
        }
    }
}
