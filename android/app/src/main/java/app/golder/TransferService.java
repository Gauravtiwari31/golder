package app.golder;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

/** Keeps the app and the processor running while files are transferred, with a notification. */
public class TransferService extends Service {
    private static final int ID = 1;
    private static TransferService running;
    private static String text = "";
    private PowerManager.WakeLock awake;

    static void update(Context c, String now) {
        text = now;
        if (now.isEmpty()) {
            if (running != null) running.stopSelf();
        } else if (running != null) {
            c.getSystemService(NotificationManager.class).notify(ID, notification(c));
        } else {
            try {
                c.startForegroundService(new Intent(c, TransferService.class));
            } catch (IllegalStateException e) {     // the app is in the background: Android says no
                Log.w("golder", "no transfer service", e);
            }
        }
    }

    private static Notification notification(Context c) {
        c.getSystemService(NotificationManager.class).createNotificationChannel(
                new NotificationChannel("transfers", "Uploads and downloads", NotificationManager.IMPORTANCE_LOW));
        PendingIntent open = PendingIntent.getActivity(c, 0, new Intent(c, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(c, "transfers").setSmallIcon(R.drawable.ic_transfer).setContentTitle("Golder")
                .setContentText(text).setContentIntent(open).setOngoing(true).setOnlyAlertOnce(true).build();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        running = this;
        startForeground(ID, notification(this), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        if (awake == null) {
            awake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "golder:transfer");
            awake.acquire(6 * 60 * 60 * 1000L);
        }
        if (text.isEmpty()) stopSelf();             // finished before Android started us
        return START_NOT_STICKY;
    }

    @Override
    public void onTimeout(int startId, int type) {  // Android 15 allows six hours a day in the background
        stopSelf();
    }

    @Override
    public void onDestroy() {
        running = null;
        if (awake != null && awake.isHeld()) awake.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
