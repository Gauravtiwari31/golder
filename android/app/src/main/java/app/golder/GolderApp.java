package app.golder;

import android.app.Application;
import android.util.Log;

public class GolderApp extends Application {
    @Override
    public void onCreate() {
        super.onCreate();
        Lock.init(this);
        new Thread(() -> {
            try {
                Native.load(this);
            } catch (Throwable e) {             // MainActivity tries again and shows what is wrong
                Log.e("golder", "load", e);
            }
        }).start();
    }
}
