package org.sc.download;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;

/**
 * Foreground service whose only job is to show an ongoing "downloading"
 * notification.  It runs in the app's own process (no android:process
 * attribute), so while it is alive Android treats the whole app, including the
 * Python download thread, as a foreground-service process and does not
 * suspend, freeze or cut the network of it when the app goes to background.
 *
 * Python drives it through the three static helpers below.
 */
public class DownloadService extends Service {
    private static final String CHANNEL_ID = "downloads";
    private static final int NOTIFICATION_ID = 4711;
    private static final int FOREGROUND_SERVICE_TYPE_DATA_SYNC = 1;

    private static volatile boolean running = false;
    private static volatile String sTitle = "Download";
    private static volatile String sText = "";
    private static volatile int sProgress = -1; // -1 = indeterminate

    /** Start (or keep) the foreground service. */
    public static void start(Context context, String title, String text) {
        sTitle = title;
        sText = text;
        sProgress = -1;
        Intent intent = new Intent(context, DownloadService.class);
        if (Build.VERSION.SDK_INT >= 26) {
            context.startForegroundService(intent);
        } else {
            context.startService(intent);
        }
    }

    /** Update the text and progress (0-100, or -1 for indeterminate). */
    public static void update(Context context, String text, int progress) {
        sText = text;
        sProgress = progress;
        if (!running) {
            return;
        }
        NotificationManager manager =
            (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager != null) {
            manager.notify(NOTIFICATION_ID, buildNotification(context));
        }
    }

    /** Stop the service and remove the notification. */
    public static void stop(Context context) {
        context.stopService(new Intent(context, DownloadService.class));
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        ensureChannel(this);
        Notification notification = buildNotification(this);
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, notification, FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
        running = true;
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        stopForeground(true);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private static void ensureChannel(Context context) {
        if (Build.VERSION.SDK_INT < 26) {
            return;
        }
        NotificationManager manager =
            (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null || manager.getNotificationChannel(CHANNEL_ID) != null) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(
            CHANNEL_ID, "Download", NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Download in corso");
        manager.createNotificationChannel(channel);
    }

    private static Notification buildNotification(Context context) {
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= 26) {
            builder = new Notification.Builder(context, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(context);
        }
        builder.setSmallIcon(android.R.drawable.stat_sys_download)
               .setContentTitle(sTitle)
               .setContentText(sText)
               .setOngoing(true)
               .setOnlyAlertOnce(true);

        if (sProgress >= 0) {
            builder.setProgress(100, Math.min(100, sProgress), false);
        } else {
            builder.setProgress(0, 0, true);
        }

        // Tapping the notification brings the app back.
        Intent launch = context.getPackageManager()
            .getLaunchIntentForPackage(context.getPackageName());
        if (launch != null) {
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 23) {
                flags |= PendingIntent.FLAG_IMMUTABLE;
            }
            builder.setContentIntent(PendingIntent.getActivity(context, 0, launch, flags));
        }
        return builder.build();
    }
}
