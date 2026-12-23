package app.golder;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.graphics.drawable.Icon;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.Map;

/** Keeps the app and the processor running while files are transferred, with a notification. What it shows comes
 *  from phone_jobs.py: {title, text, percent, paused, awake, buttons}. Everything runs on the main thread. */
public class TransferService extends Service {
    private static final int MOVING = 1, ENDED = 2;
    private static TransferService running;
    private static JSONObject now;              // null: nothing moves
    private PowerManager.WakeLock awake;

    private static NotificationManager notes(Context c) {
        return c.getSystemService(NotificationManager.class);
    }

    static void update(Context c, String text) {
        try {
            now = text.isEmpty() ? null : new JSONObject(text);
        } catch (JSONException e) {
            now = null;
        }
        if (now == null || now.optBoolean("paused")) {
            if (running != null) running.stop();
            if (now == null) notes(c).cancel(MOVING);
            else notes(c).notify(MOVING, notification(c));
        } else if (running != null) {
            running.show();
        } else {
            notes(c).cancel(ENDED);
            try {
                c.startForegroundService(new Intent(c, TransferService.class));
            } catch (IllegalStateException e) {     // the app is in the background: Android says no
                Log.w("golder", "no transfer service", e);
                Native.tell("timed_out");
            }
        }
    }

    /** One short message after the last file, unless the app is on the screen anyway. */
    static void ended(Context c, String title, String text) {
        if (!Lock.it.seen()) notes(c).notify(ENDED, plain(c, title, text).setAutoCancel(true).build());
    }

    static void asleep(Context c) {
        notes(c).cancel(MOVING);
        ended(c, "Open Golder to continue", "The files that are left are not forgotten.");
    }

    static void seen(Context c) {
        notes(c).cancel(ENDED);
    }

    private static Notification.Builder plain(Context c, String title, String text) {
        notes(c).createNotificationChannel(new NotificationChannel("transfers", "Uploads and downloads", NotificationManager.IMPORTANCE_LOW));
        Intent open = new Intent(c, MainActivity.class).setAction(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        return new Notification.Builder(c, "transfers").setSmallIcon(R.drawable.ic_transfer).setColor(Look.color(c, "fill", false))
                .setContentTitle(title).setContentText(text)
                .setContentIntent(PendingIntent.getActivity(c, 0, open, PendingIntent.FLAG_IMMUTABLE));
    }

    private static Notification notification(Context c) {
        JSONObject n = now == null ? new JSONObject() : now;
        boolean paused = n.optBoolean("paused");
        Notification.Builder b = plain(c, n.optString("title", "Golder"), n.optString("text")).setOngoing(!paused).setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_PROGRESS);
        if (n.optBoolean("awake")) b.setProgress(100, Math.max(0, n.optInt("percent")), n.optInt("percent") < 0);
        if (n.optBoolean("buttons")) {
            b.addAction(button(c, paused ? "continue" : "pause", paused ? "Continue" : "Pause"));
            b.addAction(button(c, "cancel", "Cancel"));
        }
        return b.build();
    }

    private static Notification.Action button(Context c, String what, String label) {
        PendingIntent press = PendingIntent.getBroadcast(c, 0, new Intent(c, Buttons.class).setAction(what), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Action.Builder(Icon.createWithResource(c, R.drawable.ic_transfer), label, press).build();
    }

    /** Android had to end the app in the middle of a transfer and starts the service again, without an intent.
     *  Python loads the queue and goes on. If this happens again soon, the phone needs its memory for something else. */
    private boolean comeBack() {
        SharedPreferences choices = Look.choices(this);
        long time = System.currentTimeMillis();
        if (Math.abs(time - choices.getLong("cameBack", 0)) < 10 * 60_000) return false;
        choices.edit().putLong("cameBack", time).apply();
        JSONObject starting = new JSONObject(Map.of("title", "Uploads and downloads continue", "percent", -1, "awake", true));
        now = starting;
        new Thread(() -> {
            try {
                Native.start(this);
            } catch (Throwable e) {
                Log.e("golder", "come back", e);
            }
        }).start();
        new Handler(Looper.getMainLooper()).postDelayed(() -> {        // no internet, or nothing left to do
            if (now == starting && running == this) giveUp();
        }, 60_000);
        return true;
    }

    private void giveUp() {
        now = null;
        stop();
        asleep(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null && now == null && !comeBack()) {
            giveUp();
            return START_NOT_STICKY;
        }
        try {
            startForeground(MOVING, notification(this), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } catch (IllegalStateException e) {         // the six hours of today are used up
            Log.w("golder", "no time left, or not from the background", e);
            if (Native.ready) Native.tell("timed_out");
            else asleep(this);
            stopSelf();
            return START_NOT_STICKY;
        }
        running = this;
        if (now == null || now.optBoolean("paused")) {      // finished before Android started us
            stop();
            if (now != null) notes(this).notify(MOVING, notification(this));
            return START_NOT_STICKY;
        }
        show();
        return START_STICKY;
    }

    private void show() {
        notes(this).notify(MOVING, notification(this));
        boolean on = now.optBoolean("awake");
        if (awake == null) {
            awake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "golder:transfer");
            awake.setReferenceCounted(false);
        }
        if (on && !awake.isHeld()) awake.acquire(6 * 60 * 60 * 1000L);
        else if (!on && awake.isHeld()) awake.release();            // waiting for a network needs no processor
    }

    /** `running` is forgotten at once: a transfer that starts now needs a new service. */
    private void stop() {
        if (running == this) running = null;
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override
    public void onTimeout(int startId, int type) {  // Android 15 allows six hours a day in the background
        stop();
        Native.tell("timed_out");                   // answers with a note that says what to do
    }

    @Override
    public void onDestroy() {
        if (running == this) running = null;
        if (awake != null && awake.isHeld()) awake.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
