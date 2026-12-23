package app.golder;

import android.app.Activity;
import android.app.Application;
import android.app.KeyguardManager;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

/** The app lock: a cover over every screen of the app until the fingerprint or the screen lock was accepted, and
 *  no answers for the page meanwhile (phone.py asks locked()). Uploads go on. Also hides the app in the list of
 *  recent apps. Everything runs on the main thread, except the methods that say otherwise. */
final class Lock implements Application.ActivityLifecycleCallbacks {
    static final Lock it = new Lock();
    static final int OFF = -1;
    private static final long PICKING = 120_000;        // choosing files for an upload is not leaving the app
    private static final long SHRINKING = 2_000;        // the button for the small window leads back to the files

    private SharedPreferences choices;
    private final List<Activity> open = new ArrayList<>();
    private final List<Runnable> later = new ArrayList<>();
    private volatile int started;
    private volatile boolean locked;
    private volatile long left;                         // when the app went out of sight, 0 while it is seen
    private long small;                                 // when only the small window of a video stayed on the screen, else 0
    private boolean asking, asked, picking;

    static void init(Application app) {
        it.choices = Look.choices(app);
        it.locked = it.after() != OFF;
        app.registerActivityLifecycleCallbacks(it);
    }

    // ---------------------------------------------------------------- answers, on any thread
    /** Seconds the app may be away before it locks, or -1 without a lock. */
    int after() {
        return choices.getInt("lock", OFF);
    }

    boolean hidden() {
        return choices.getBoolean("hide", false);
    }

    boolean locked() {
        return locked || awayTooLong();
    }

    private boolean awayTooLong() {
        long since = left;
        return after() != OFF && since != 0 && SystemClock.elapsedRealtime() - since >= after() * 1000L;
    }

    boolean seen() {
        return started > 0;
    }

    static boolean secure(Context c) {
        return c.getSystemService(KeyguardManager.class).isDeviceSecure();
    }

    // ---------------------------------------------------------------- the settings
    /** Every change needs the fingerprint or the screen lock, also turning it off. */
    void change(int seconds) {
        Activity a = top();
        if (a == null || locked || seconds == after()) return;
        ask(a, seconds == OFF ? "Turn off the app lock" : "Lock Golder", () -> {
            choices.edit().putInt("lock", seconds).apply();
            open.forEach(this::hide);
        });
    }

    void hide(boolean on) {
        choices.edit().putBoolean("hide", on).apply();
        open.forEach(this::hide);
    }

    private void hide(Activity a) {
        boolean on = hidden() || after() != OFF;
        if (Build.VERSION.SDK_INT >= 33) a.setRecentsScreenshotEnabled(!on);
        else if (on) a.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        else a.getWindow().clearFlags(WindowManager.LayoutParams.FLAG_SECURE);
    }

    void picking() {
        picking = true;
    }

    /** Runs it at once, or as soon as the app is on the screen and unlocked. */
    void whenOpen(Runnable r) {
        if (seen() && !locked) r.run();
        else later.add(r);
    }

    private void opened() {
        if (locked || !seen() || later.isEmpty()) return;
        List<Runnable> now = new ArrayList<>(later);
        later.clear();
        now.forEach(Runnable::run);
    }

    // ---------------------------------------------------------------- the app comes and goes
    @Override
    public void onActivityCreated(Activity a, Bundle state) {
        open.add(a);
        hide(a);
    }

    @Override
    public void onActivityStarted(Activity a) {
        if (started++ == 0 && !asking) {
            if (awayTooLong()) locked = true;
            left = 0;
        } else if (smallTooLong()) {                    // the files were not in sight all that time, only a video
            locked = true;
            asked = false;
            open.forEach(o -> { if (o != a && o.isInPictureInPictureMode()) o.finish(); });
        }
        small = 0;
        picking = false;
        if (locked) cover(a);
    }

    @Override
    public void onActivityResumed(Activity a) {
        open.remove(a);
        open.add(a);                                    // the last one is on top
        if (locked && !asked) unlock(a);
        opened();
    }

    @Override
    public void onActivityStopped(Activity a) {
        if (--started > 0 || asking) {                  // the screen lock of some phones is a screen of its own
            if (started == 1 && open.stream().anyMatch(o -> o != a && o.isInPictureInPictureMode())) small = SystemClock.elapsedRealtime();
            return;
        }
        left = (small != 0 ? small : SystemClock.elapsedRealtime()) + (picking ? PICKING : 0);
        small = 0;
        asked = false;
    }

    private boolean smallTooLong() {
        return after() != OFF && small != 0 && SystemClock.elapsedRealtime() - small >= Math.max(SHRINKING, after() * 1000L);
    }

    /** The video went into the small window. */
    void shrunk() {
        if (started == 1) small = SystemClock.elapsedRealtime();
    }

    /** The small window is large again, or closed. True: the app is locked now, and nothing may play behind the lock. */
    boolean grown(Activity a) {
        boolean lock = seen() && smallTooLong();
        if (seen()) small = 0;
        if (lock) {
            locked = true;
            cover(a);
            unlock(a);
        }
        return lock;
    }

    @Override
    public void onActivityDestroyed(Activity a) {
        open.remove(a);
    }

    @Override
    public void onActivityPaused(Activity a) { }

    @Override
    public void onActivitySaveInstanceState(Activity a, Bundle out) { }

    private Activity top() {
        return open.isEmpty() ? null : open.get(open.size() - 1);
    }

    // ---------------------------------------------------------------- the cover
    private void unlock(Activity a) {
        asked = true;
        if (secure(a)) ask(a, "Unlock Golder", () -> {
            locked = false;
            open.forEach(Lock::uncover);
            if (MainActivity.current != null) MainActivity.current.refresh();
            opened();
        });
    }

    private void ask(Activity a, String title, Runnable yes) {
        if (asking) return;
        BiometricPrompt.Builder b = new BiometricPrompt.Builder(a).setTitle(title);
        if (Build.VERSION.SDK_INT >= 30)
            b.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_WEAK | BiometricManager.Authenticators.DEVICE_CREDENTIAL);
        else b.setDeviceCredentialAllowed(true);
        asking = true;
        try {
            b.build().authenticate(new CancellationSignal(), a.getMainExecutor(), new BiometricPrompt.AuthenticationCallback() {
                @Override
                public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult r) {
                    done();
                    yes.run();
                }

                @Override
                public void onAuthenticationError(int code, CharSequence why) {     // also when the user cancels
                    Log.i("golder", "not unlocked: " + code);
                    done();
                }
            });
        } catch (RuntimeException e) {
            Log.w("golder", "unlock", e);
            done();
        }
    }

    private void done() {
        asking = false;
        left = seen() ? 0 : SystemClock.elapsedRealtime();
        if (!seen()) asked = false;
    }

    private void cover(Activity a) {
        ViewGroup all = a.findViewById(android.R.id.content);
        if (all.findViewWithTag("lock") != null) return;
        for (int i = 0; i < all.getChildCount(); i++) {     // not only covered: nothing below can be read or touched
            View v = all.getChildAt(i);
            v.setTag(R.id.was_visible, v.getVisibility());
            v.setVisibility(View.INVISIBLE);
        }
        boolean secure = secure(a);
        float dp = a.getResources().getDisplayMetrics().density;
        LinearLayout box = new LinearLayout(a);
        box.setTag("lock");
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding((int) (32 * dp), 0, (int) (32 * dp), 0);
        box.setBackgroundColor(Look.color(a, "bg"));
        box.setClickable(true);
        ImageView mark = new ImageView(a);
        mark.setImageResource(R.mipmap.icon);
        box.addView(mark, new LinearLayout.LayoutParams((int) (72 * dp), (int) (72 * dp)));
        box.addView(line(a, "Golder is locked", 20, Look.ink(a), 20 * dp));
        box.addView(line(a, secure ? "Uploads go on while it is locked."
                : "Your phone has no screen lock any more. Set one in Android's settings, then open Golder again.", 15, Look.soft(a), 6 * dp));
        Button b = new Button(a);
        b.setText(secure ? "Unlock" : "Open settings");
        b.setAllCaps(false);
        b.setTextSize(16);
        b.setTextColor(Color.WHITE);
        b.setStateListAnimator(null);
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(Look.color(a, "fill"));
        shape.setCornerRadius(14 * dp);
        b.setBackground(shape);
        b.setOnClickListener(v -> {
            if (secure(a)) unlock(a);
            else try {
                a.startActivity(new Intent(Settings.ACTION_SECURITY_SETTINGS));
            } catch (ActivityNotFoundException ignored) { }
        });
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams((int) (200 * dp), (int) (52 * dp));
        size.topMargin = (int) (28 * dp);
        box.addView(b, size);
        all.addView(box, new ViewGroup.LayoutParams(-1, -1));
    }

    private static TextView line(Context c, String words, int size, int color, float above) {
        TextView t = new TextView(c);
        t.setText(words);
        t.setTextSize(size);
        t.setTextColor(color);
        t.setGravity(Gravity.CENTER);
        t.setPadding(0, (int) above, 0, 0);
        return t;
    }

    private static void uncover(Activity a) {
        ViewGroup all = a.findViewById(android.R.id.content);
        View box = all.findViewWithTag("lock");
        if (box == null) return;
        all.removeView(box);
        for (int i = 0; i < all.getChildCount(); i++) {
            View v = all.getChildAt(i);
            if (v.getTag(R.id.was_visible) instanceof Integer was) v.setVisibility(was);
        }
    }
}
