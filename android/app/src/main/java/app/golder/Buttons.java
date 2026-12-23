package app.golder;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Pause, Continue and Cancel in the notification. */
public class Buttons extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        if (Native.ready) Native.tell("button", i.getAction());
        else TransferService.asleep(c);         // Android has stopped the app since. The queue goes on when it is opened.
    }
}
