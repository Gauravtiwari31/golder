package app.golder;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.drawable.Animatable;
import android.graphics.drawable.Drawable;
import android.view.ContextThemeWrapper;
import android.view.Gravity;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.TextView;

/** Golder's mark in the middle of the window while Python starts. Android's start screen ends with the same picture
 *  in the same place, and the page begins with it. The light runs along the drive: Android draws an animated vector
 *  outside the main thread, so it does not stop while the page is made. */
final class Opening extends FrameLayout {
    private final Drawable mark;
    private final TextView words;
    private long light;                 // when the light started, for the page to go on with it

    Opening(Context c) {
        super(c);
        boolean still = !Look.all(c).optBoolean("opening", true) || !ValueAnimator.areAnimatorsEnabled();
        mark = new ContextThemeWrapper(c, Look.style(c)).getDrawable(still ? R.drawable.start_mark : R.drawable.start_run);
        float dp = getResources().getDisplayMetrics().density;
        ImageView v = new ImageView(c);
        v.setImageDrawable(mark);
        addView(v, new LayoutParams((int) (288 * dp), (int) (288 * dp), Gravity.CENTER));
        words = new TextView(c);
        words.setText("Starting Golder");
        words.setTextSize(14);
        words.setTextColor(Look.soft(c));
        words.setAlpha(0);
        LayoutParams p = new LayoutParams(-2, -2, Gravity.CENTER);
        p.topMargin = (int) (88 * dp);
        addView(words, p);
        words.animate().alpha(1).setStartDelay(3000).setDuration(300);          // a slow phone is not stuck
    }

    /** Starts the light, once. Returns when it started. */
    long run() {
        if (light == 0) {
            light = System.currentTimeMillis();
            if (mark instanceof Animatable a) a.start();
        }
        return light;
    }
}
