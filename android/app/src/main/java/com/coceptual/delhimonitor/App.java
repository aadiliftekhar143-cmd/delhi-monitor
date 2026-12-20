package com.coceptual.delhimonitor;

import android.app.Application;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.os.Build;
import com.google.firebase.FirebaseApp;
import com.google.firebase.FirebaseOptions;
import org.json.JSONException;
import org.json.JSONObject;

/** Starts Firebase with the values the server gave at login, so one APK works with any project. */
public class App extends Application {
    static final String CHANNEL = "reports";

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("app", MODE_PRIVATE);
    }

    static String server(Context c) {
        return prefs(c).getString("server", BuildConfig.SERVER_URL);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, getString(R.string.channel_name),
                    NotificationManager.IMPORTANCE_HIGH);
            ch.enableVibration(true);
            ch.setVibrationPattern(new long[]{0, 400, 200, 400});
            ch.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION),
                    new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION).build());
            getSystemService(NotificationManager.class).createNotificationChannel(ch);
        }
        startFirebase(this);
    }

    /** Returns true when Firebase is running. Safe to call more than once. */
    static synchronized boolean startFirebase(Context c) {
        if (!FirebaseApp.getApps(c).isEmpty()) return true;
        String saved = prefs(c).getString("firebase", "");
        if (saved.isEmpty()) return false;
        try {
            JSONObject f = new JSONObject(saved);
            FirebaseApp.initializeApp(c.getApplicationContext(), new FirebaseOptions.Builder()
                    .setProjectId(f.getString("projectId")).setApplicationId(f.getString("appId"))
                    .setApiKey(f.getString("apiKey")).setGcmSenderId(f.getString("senderId")).build());
            return true;
        } catch (JSONException | IllegalArgumentException e) {
            return false;
        }
    }
}
