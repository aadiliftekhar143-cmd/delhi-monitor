package com.coceptual.delhimonitor;

import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import androidx.core.app.NotificationCompat;
import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;
import java.util.Map;
import org.json.JSONObject;

/** Receives alerts from Firebase and shows them. */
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
        show(this, "test".equals(type) ? TEST_ID : id, id, d.get("title"), d.get("body"), time(d.get("until")),
                "report".equals(type));
    }

    /** Also used by the demo, which has no server: there the skip button is left out. */
    static void show(Context c, int nid, int report, String title, String body, long until, boolean canSkip) {
        Intent open = new Intent(c, MainActivity.class).putExtra("report", report)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        PendingIntent tap = PendingIntent.getActivity(c, nid, open, flags);
        NotificationCompat.Builder b = new NotificationCompat.Builder(c, App.CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setColor(0xFFFFC800)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(body))
                .setPriority(NotificationCompat.PRIORITY_MAX)
                .setDefaults(NotificationCompat.DEFAULT_ALL)
                .setCategory(NotificationCompat.CATEGORY_REMINDER)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setAutoCancel(true)
                .setContentIntent(tap);
        if (report > 0) b.addAction(0, c.getString(R.string.open), tap);
        if (canSkip) {
            Intent skip = new Intent(c, SkipReceiver.class).putExtra("report", report);
            b.addAction(0, c.getString(R.string.not_now), PendingIntent.getBroadcast(c, nid, skip, flags));
        }
        if (until > System.currentTimeMillis()) { // a live countdown on the alert itself
            b.setWhen(until).setShowWhen(true).setUsesChronometer(true).setChronometerCountDown(true);
        }
        c.getSystemService(NotificationManager.class).notify(nid, b.build());
    }

    private static long time(String s) {
        try {
            return s == null ? 0 : Long.parseLong(s);
        } catch (NumberFormatException e) {
            return 0;
        }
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
        // If this fails, the app sends it again the next time it is opened.
        Net.post(this, "/api/device", "{\"token\":" + JSONObject.quote(token) + "}");
    }
}
