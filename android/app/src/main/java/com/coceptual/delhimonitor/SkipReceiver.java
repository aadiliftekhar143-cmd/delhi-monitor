package com.coceptual.delhimonitor;

import android.app.NotificationManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;

/** The "अभी नहीं" button on an alert: passes the report to the next person without opening the app. */
public class SkipReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        int id = intent.getIntExtra("report", 0);
        if (id <= 0) return;
        Context c = context.getApplicationContext();
        PendingResult pending = goAsync();
        new Thread(() -> {
            boolean ok = Net.post(c, "/api/reports/" + id + "/skip", "{}");
            if (ok) c.getSystemService(NotificationManager.class).cancel(id);
            new Handler(Looper.getMainLooper()).post(() -> {
                Toast.makeText(c, ok ? R.string.skipped : R.string.skip_failed, Toast.LENGTH_LONG).show();
                pending.finish();
            });
        }).start();
    }
}
