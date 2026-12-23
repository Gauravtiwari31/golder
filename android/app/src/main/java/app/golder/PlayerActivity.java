package app.golder;

import android.app.Activity;
import android.app.PendingIntent;
import android.app.PictureInPictureParams;
import android.app.RemoteAction;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.Icon;
import android.graphics.drawable.RippleDrawable;
import android.media.AudioManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.util.Log;
import android.util.Rational;
import android.view.GestureDetector;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.view.animation.PathInterpolator;
import android.widget.FrameLayout;
import android.widget.ImageButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;

import androidx.annotation.OptIn;
import androidx.core.content.ContextCompat;
import androidx.core.graphics.Insets;
import androidx.core.graphics.PathParser;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.Format;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.TrackSelectionOverride;
import androidx.media3.common.TrackSelectionParameters;
import androidx.media3.common.Tracks;
import androidx.media3.common.VideoSize;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.DefaultHttpDataSource;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.exoplayer.DefaultLoadControl;
import androidx.media3.exoplayer.DefaultRenderersFactory;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy;
import androidx.media3.ui.AspectRatioFrameLayout;
import androidx.media3.ui.PlayerView;

import com.chaquo.python.Python;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Plays videos of the vault over the whole screen. The page starts it with a list:
 *  {"at": 0, "items": [{"fid", "name", "url", "load", "from": seconds, "subs": [{"url", "name"}]}]}
 *  The addresses are our own on this phone. Nothing is written to the phone. */
@OptIn(markerClass = UnstableApi.class)
public class PlayerActivity extends Activity {
    private static final int SOFT = 0xB8FFFFFF;
    private static final String RUN = java.util.UUID.randomUUID().toString();       // new whenever the app starts
    private int light, fill, slab;                          // of the look chosen in Settings
    private static final long STEP = 10_000, HIDE = 3500;
    private static final String TOGGLE = "app.golder.TOGGLE";
    private static final PathInterpolator OUT = new PathInterpolator(.2f, .8f, .2f, 1);
    private static final String BACK = "M19.5 12H5M11 18l-6-6 6-6", LOCK = "M7.8 10.5h8.4a2.8 2.8 0 0 1 2.8 2.8v3.9a2.8 2.8 0 0 1-2.8 2.8H7.8a2.8 2.8 0 0 1-2.8-2.8v-3.9a2.8 2.8 0 0 1 2.8-2.8zM8 10.5V8a4 4 0 0 1 8 0v2.5",
            SPEED = "M5.5 17.5a8.5 8.5 0 1 1 13 0M12 13.5l3.7-4.2", TEXT = "M5 6.5h14M5 12h14M5 17.5h8",
            SOUND = "M4.5 9.8v4.4h3l4.5 3.8V6L7.5 9.8zM15.5 9.3a4 4 0 0 1 0 5.4M18 6.8a7.5 7.5 0 0 1 0 10.4",
            EXPAND = "M9 4H6.5A2.5 2.5 0 0 0 4 6.5V9M15 4h2.5A2.5 2.5 0 0 1 20 6.5V9M9 20H6.5A2.5 2.5 0 0 1 4 17.5V15M15 20h2.5a2.5 2.5 0 0 0 2.5-2.5V15",
            TURN = "M4.7 13.2A7.5 7.5 0 1 0 6.7 6.7L4.5 9M4.5 4.5V9H9", SMALL = "M20 11V7.5A2.5 2.5 0 0 0 17.5 5h-11A2.5 2.5 0 0 0 4 7.5v9A2.5 2.5 0 0 0 6.5 19H10M14 14h6v5h-6z",
            PLAY = "M7.5 5.2v13.6c0 .7.8 1.2 1.4.8l10.4-6.8c.5-.4.5-1.2 0-1.6L8.9 4.4c-.6-.4-1.4.1-1.4.8z",
            PAUSE = "M7.7 5h1.2a1.4 1.4 0 0 1 1.4 1.4v11.2a1.4 1.4 0 0 1-1.4 1.4H7.7a1.4 1.4 0 0 1-1.4-1.4V6.4A1.4 1.4 0 0 1 7.7 5zM15.1 5h1.2a1.4 1.4 0 0 1 1.4 1.4v11.2a1.4 1.4 0 0 1-1.4 1.4h-1.2a1.4 1.4 0 0 1-1.4-1.4V6.4A1.4 1.4 0 0 1 15.1 5z",
            NEXT = "M5.5 6.2v11.6c0 .7.8 1.1 1.4.7l8.1-5.7c.5-.4.5-1.2 0-1.6L6.9 5.5c-.6-.4-1.4 0-1.4.7zM17.6 5.5h1.8v13h-1.8z",
            LAST = "M18.5 6.2v11.6c0 .7-.8 1.1-1.4.7L9 12.8c-.5-.4-.5-1.2 0-1.6l8.1-5.7c.6-.4 1.4 0 1.4.7zM4.6 5.5h1.8v13H4.6z";

    static PlayerActivity current;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService work = Executors.newSingleThreadExecutor();       // keeps positions in order
    private final Runnable hide = () -> show(false), tick = this::tick;
    private ExoPlayer player;
    private PlayerView view;
    private FrameLayout root, ours, controls, panel;       // ours: everything but the video, never in the small window
    private LinearLayout top, bottom, problem;
    private TextView title, now, total, status, hint, problemText;
    private ImageButton play, before, after, unlock, texts, sounds;
    private View openElsewhere;
    private SeekBar bar;
    private JSONArray items = new JSONArray();
    private int at;
    private boolean shown = true, locked, dragging, wasPlaying = true, failed, landscape, front;
    private float speed = 1;
    private long busySince;
    private BroadcastReceiver receiver;

    // ---------------------------------------------------------------- life
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (state != null && !RUN.equals(state.getString("run"))) {     // Android ended the app in between: the addresses in the
            Log.i("golder", "player: from an earlier start, closed");   // list are of a server that is gone. MainActivity is below.
            finish();
            return;
        }
        current = this;
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        getWindow().getAttributes().layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);
        light = Look.color(this, "light", true);
        fill = Look.color(this, "fill", true);
        slab = Look.color(this, "slab", true);
        build();
        setContentView(root);
        immerse();
        if (Build.VERSION.SDK_INT >= 33) getOnBackInvokedDispatcher().registerOnBackInvokedCallback(0, this::back);
        receiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent i) {
                toggle();
            }
        };
        ContextCompat.registerReceiver(this, receiver, new IntentFilter(TOGGLE), ContextCompat.RECEIVER_NOT_EXPORTED);
        take(getIntent(), state);
    }

    @Override
    protected void onNewIntent(Intent i) {                  // another video while this one is in the small window
        super.onNewIntent(i);
        remember();
        release();
        setIntent(i);
        take(i, null);
        if (!isInPictureInPictureMode()) start();
    }

    private void take(Intent i, Bundle state) {
        try {
            JSONObject list = new JSONObject(i.getStringExtra("list"));
            items = list.getJSONArray("items");
            at = state != null ? state.getInt("at") : list.getInt("at");
            if (state != null) item().put("from", state.getDouble("from"));     // turned, or stopped by Android
        } catch (JSONException | NullPointerException | IndexOutOfBoundsException e) {
            finish();
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.putString("run", RUN);
        out.putInt("at", at);
        out.putDouble("from", player != null ? player.getCurrentPosition() / 1000.0 : item().optDouble("from", 0));
    }

    @Override
    protected void onStart() {
        super.onStart();
        front = true;
        ours.setVisibility(isInPictureInPictureMode() ? View.GONE : View.VISIBLE);
        begin();
    }

    /** Behind the app lock the server answers nothing, and that would look like a lost connection. */
    private void begin() {
        Lock.it.whenOpen(() -> {
            if (front && player == null) start();
        });
    }

    @Override
    protected void onStop() {                               // also when the small window is closed
        super.onStop();
        front = false;
        remember();
        release();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (current == this) current = null;
        if (receiver != null) unregisterReceiver(receiver);
        main.removeCallbacksAndMessages(null);
        work.shutdown();
    }

    @Override
    public void onBackPressed() {
        back();
    }

    private void back() {
        if (panel.getVisibility() == View.VISIBLE) closePanel();
        else if (locked) lock(false);
        else finish();
    }

    private void immerse() {
        WindowInsetsControllerCompat c = WindowCompat.getInsetsController(getWindow(), root);
        c.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        c.hide(WindowInsetsCompat.Type.systemBars());
    }

    // ---------------------------------------------------------------- playing
    private JSONObject item() {
        JSONObject o = items.optJSONObject(at);
        return o == null ? new JSONObject() : o;
    }

    private void start() {
        JSONObject item = item();
        failed = false;
        problem.setVisibility(View.GONE);
        title.setText(item.optString("name"));
        before.setEnabled(at > 0);
        after.setEnabled(at < items.length() - 1);
        before.setAlpha(at > 0 ? 1 : .3f);
        after.setAlpha(at < items.length() - 1 ? 1 : .3f);

        // The first byte can take a while: a whole piece has to arrive and to be checked first.
        DefaultHttpDataSource.Factory http = new DefaultHttpDataSource.Factory().setConnectTimeoutMs(10_000).setReadTimeoutMs(120_000);
        player = new ExoPlayer.Builder(this, new DefaultRenderersFactory(this).setEnableDecoderFallback(true))
                .setMediaSourceFactory(new DefaultMediaSourceFactory(http).setLoadErrorHandlingPolicy(new DefaultLoadErrorHandlingPolicy(1)))
                .setLoadControl(new DefaultLoadControl.Builder().setBufferDurationsMs(15_000, 60_000, 1000, 2500).setTargetBufferBytes(48 << 20).build())
                .setSeekBackIncrementMs(STEP).setSeekForwardIncrementMs(STEP).build();
        player.setAudioAttributes(new AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build(), true);
        player.setHandleAudioBecomingNoisy(true);
        player.addListener(events);
        view.setPlayer(player);

        List<MediaItem.SubtitleConfiguration> subs = new ArrayList<>();
        JSONArray given = item.optJSONArray("subs");
        for (int i = 0; given != null && i < given.length(); i++) {
            String name = given.optJSONObject(i).optString("name");
            subs.add(new MediaItem.SubtitleConfiguration.Builder(Uri.parse(given.optJSONObject(i).optString("url")))
                    .setMimeType(name.toLowerCase(Locale.ROOT).endsWith(".vtt") ? MimeTypes.TEXT_VTT : MimeTypes.APPLICATION_SUBRIP)
                    .setLabel(name).setSelectionFlags(i == 0 ? C.SELECTION_FLAG_DEFAULT : 0).build());
        }
        player.setMediaItem(new MediaItem.Builder().setUri(item.optString("url")).setSubtitleConfigurations(subs).build(),
                (long) (item.optDouble("from", 0) * 1000));
        player.setPlaybackSpeed(speed);
        player.setPlayWhenReady(wasPlaying);
        player.prepare();
        busySince = System.currentTimeMillis();
        main.removeCallbacks(tick);
        tick();
        show(true);
    }

    private void release() {
        main.removeCallbacks(tick);
        if (player == null) return;
        wasPlaying = player.getPlayWhenReady();
        view.setPlayer(null);
        player.release();
        player = null;
    }

    private void go(int to) {
        if (to < 0 || to >= items.length()) return;
        remember();
        release();
        at = to;
        wasPlaying = true;
        start();
    }

    private void toggle() {
        if (player == null) return;
        if (player.getPlaybackState() == Player.STATE_ENDED) player.seekTo(0);
        if (player.isPlaying()) player.pause();
        else player.play();
    }

    private void jump(long by) {
        if (player == null) return;
        long end = player.getDuration() == C.TIME_UNSET ? Long.MAX_VALUE : player.getDuration();
        player.seekTo(Math.max(0, Math.min(end, player.getCurrentPosition() + by)));
    }

    /** So that the video goes on here the next time. */
    private void remember() {
        if (player == null || failed || player.getDuration() == C.TIME_UNSET) return;
        double where = player.getPlaybackState() == Player.STATE_ENDED ? 0 : player.getCurrentPosition() / 1000.0, length = player.getDuration() / 1000.0;
        String fid = item().optString("fid");
        try {
            item().put("from", where > length - 5 ? 0 : where);
        } catch (JSONException ignored) { }
        python("place", fid, where, length);
    }

    private void python(String function, Object... args) {
        work.execute(() -> {
            try {
                Python.getInstance().getModule("tgvault.phone_view").callAttr(function, args);
            } catch (RuntimeException e) {
                Log.w("golder", function, e);
            }
        });
    }

    private final Player.Listener events = new Player.Listener() {
        @Override
        public void onIsPlayingChanged(boolean playing) {
            root.setKeepScreenOn(playing || player != null && player.getPlayWhenReady() && player.getPlaybackState() == Player.STATE_BUFFERING);
            play.setImageDrawable(new Shape(playing ? PAUSE : PLAY, true));
            play.setContentDescription(playing ? "Pause" : "Play");
            if (isInPictureInPictureMode()) setPictureInPictureParams(small());
            if (playing) later();
            else {
                remember();
                if (player != null && player.getPlaybackState() == Player.STATE_READY && !locked) show(true);
            }
        }

        @Override
        public void onPlaybackStateChanged(int state) {
            busySince = state == Player.STATE_BUFFERING ? System.currentTimeMillis() : 0;
            if (state != Player.STATE_BUFFERING) status.setVisibility(View.GONE);
            if (state == Player.STATE_ENDED) {
                remember();
                if (at < items.length() - 1) go(at + 1);
                else show(true);
            }
        }

        @Override
        public void onVideoSizeChanged(VideoSize s) {
            if (s.width == 0 || isInPictureInPictureMode()) return;
            boolean wide = s.width * s.pixelWidthHeightRatio >= s.height;
            if (wide == landscape && getRequestedOrientation() != ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED) return;
            turn(wide);
        }

        @Override
        public void onTracksChanged(Tracks tracks) {
            texts.setVisibility(choices(tracks, C.TRACK_TYPE_TEXT).isEmpty() ? View.GONE : View.VISIBLE);
            sounds.setVisibility(choices(tracks, C.TRACK_TYPE_AUDIO).size() < 2 ? View.GONE : View.VISIBLE);
            if (tracks.containsType(C.TRACK_TYPE_VIDEO) && !tracks.isTypeSupported(C.TRACK_TYPE_VIDEO))
                fail("This phone cannot play the format of this video.", true);
        }

        @Override
        public void onPlayerError(PlaybackException e) {
            Log.w("golder", "player", e);
            int code = e.getCause() instanceof HttpDataSource.InvalidResponseCodeException r ? r.responseCode : 0;
            if (code == 404) fail("This file is no longer there. It may have been deleted on another device.", false);
            else if (code == 502) fail("This file is damaged on Telegram and cannot be played to the end.", false);
            else if (e.errorCode >= 2000 && e.errorCode < 3000) fail("No connection to Telegram. Check the internet connection and try again.", false);
            else fail("This video cannot be played here. It may be damaged or in a format this phone does not know.", true);
        }
    };

    private void fail(String why, boolean elsewhere) {
        remember();                                         // before `failed`: "Try again" goes on here
        failed = true;
        if (player != null) player.pause();
        status.setVisibility(View.GONE);
        problemText.setText(why);
        openElsewhere.setVisibility(elsewhere ? View.VISIBLE : View.GONE);
        problem.setVisibility(View.VISIBLE);
        if (locked) lock(false);
        show(true);
    }

    // ---------------------------------------------------------------- what moves by itself
    private int ticks;

    private void tick() {
        main.postDelayed(tick, 400);
        if (player == null) return;
        long length = player.getDuration();
        if (length != C.TIME_UNSET) {
            if (!dragging) bar.setProgress((int) (1000 * player.getCurrentPosition() / Math.max(1, length)));
            bar.setSecondaryProgress((int) (1000 * player.getBufferedPosition() / Math.max(1, length)));
            total.setText(clock(length));
            if (!dragging) now.setText(clock(player.getCurrentPosition()));
        }
        if (++ticks % 25 == 0 && player.isPlaying()) remember();        // every 10 seconds, if Android stops the app
        if (busySince > 0 && !failed && System.currentTimeMillis() - busySince > 600) {
            if (status.getVisibility() != View.VISIBLE) status.setText("Loading");
            status.setVisibility(View.VISIBLE);
            if (ticks % 2 == 0) askProgress(item().optString("load"));
        }
    }

    private void askProgress(String address) {
        work.execute(() -> {
            try {
                HttpURLConnection c = (HttpURLConnection) new URL(address).openConnection();
                c.setConnectTimeout(2000);
                c.setReadTimeout(2000);
                try {
                    byte[] b = new byte[200];
                    JSONObject o = new JSONObject(new String(b, 0, Math.max(0, c.getInputStream().read(b)), StandardCharsets.UTF_8));
                    long done = o.optLong("done"), of = o.optLong("of");
                    if (of > 0 && done > 0) main.post(() -> status.setText("Loading " + Math.min(99, 100 * done / of) + " %"));
                } finally {
                    c.disconnect();
                }
            } catch (IOException | JSONException ignored) { }
        });
    }

    private static String clock(long ms) {
        long s = ms / 1000;
        return s >= 3600 ? String.format(Locale.ROOT, "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String.format(Locale.ROOT, "%d:%02d", s / 60, s % 60);
    }

    private void show(boolean on) {
        main.removeCallbacks(hide);
        shown = on;
        View v = locked ? unlock : controls, other = locked ? controls : unlock;
        other.animate().cancel();
        other.setVisibility(View.GONE);
        v.animate().cancel();
        if (on) {
            if (v.getVisibility() != View.VISIBLE) v.setAlpha(0);
            v.setVisibility(View.VISIBLE);
            v.animate().alpha(1).setDuration(150).withEndAction(null);
            later();
        } else v.animate().alpha(0).setDuration(150).withEndAction(() -> v.setVisibility(View.GONE));
        if (!isInPictureInPictureMode()) immerse();
    }

    private void later() {
        main.removeCallbacks(hide);
        if (shown && !dragging && !failed && panel.getVisibility() != View.VISIBLE && (locked || player != null && player.isPlaying()))
            main.postDelayed(hide, HIDE);
    }

    private void lock(boolean on) {
        controls.animate().cancel();
        locked = on;
        show(true);
    }

    private void turn(boolean wide) {
        landscape = wide;
        setRequestedOrientation(wide ? ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE : ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT);
    }

    // ---------------------------------------------------------------- small window
    private PictureInPictureParams small() {
        VideoSize s = player == null ? VideoSize.UNKNOWN : player.getVideoSize();
        float ratio = s.width == 0 || s.height == 0 ? 16f / 9 : s.width * s.pixelWidthHeightRatio / s.height;
        ratio = Math.max(.42f, Math.min(2.39f, ratio));             // Android allows nothing else
        boolean playing = player != null && player.isPlaying();
        PendingIntent press = PendingIntent.getBroadcast(this, 1, new Intent(TOGGLE).setPackage(getPackageName()), PendingIntent.FLAG_IMMUTABLE);
        Bitmap b = Bitmap.createBitmap(dp(24), dp(24), Bitmap.Config.ARGB_8888);
        Shape shape = new Shape(playing ? PAUSE : PLAY, true);
        shape.setBounds(0, 0, b.getWidth(), b.getHeight());
        shape.draw(new Canvas(b));
        String name = playing ? "Pause" : "Play";
        return new PictureInPictureParams.Builder().setAspectRatio(new Rational((int) (ratio * 1000), 1000))
                .setActions(List.of(new RemoteAction(Icon.createWithBitmap(b), name, name, press))).build();
    }

    private void shrink() {
        if (player == null || failed || !getPackageManager().hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) return;
        boolean done = false;
        ours.setVisibility(View.GONE);                      // already while the window shrinks
        try {
            done = enterPictureInPictureMode(small());
        } catch (IllegalStateException | IllegalArgumentException e) {      // switched off in Android's settings
            Log.i("golder", "small window: " + e);
        }
        if (!done) ours.setVisibility(View.VISIBLE);
    }

    @Override
    protected void onUserLeaveHint() {                      // the home button
        super.onUserLeaveHint();
        if (player != null && player.isPlaying()) shrink();
    }

    @Override
    public void onPictureInPictureModeChanged(boolean on, Configuration c) {
        super.onPictureInPictureModeChanged(on, c);
        ours.setVisibility(on ? View.GONE : View.VISIBLE);
        if (on) {
            closePanel();
            Lock.it.shrunk();
        } else {
            if (Lock.it.grown(this)) {
                remember();
                release();
            }
            show(true);
            begin();                                        // another video was chosen meanwhile
        }
    }

    // ---------------------------------------------------------------- choices
    private record Choice(String name, boolean on, Runnable run) { }

    private static List<Tracks.Group> choices(Tracks tracks, int type) {
        List<Tracks.Group> out = new ArrayList<>();
        for (Tracks.Group g : tracks.getGroups()) if (g.getType() == type && g.isSupported()) out.add(g);
        return out;
    }

    private static String name(Tracks.Group g, int number) {
        Format f = g.getTrackFormat(0);
        String language = f.language == null || f.language.equals("und") ? "" : Locale.forLanguageTag(f.language).getDisplayLanguage(Locale.ENGLISH);
        if (f.label != null && !f.label.isEmpty()) return language.isEmpty() || f.label.contains(language) ? f.label : f.label + ", " + language;
        return language.isEmpty() ? "Track " + number : language;
    }

    private void chooseTrack(int type) {
        if (player == null) return;
        List<Choice> list = new ArrayList<>();
        TrackSelectionParameters p = player.getTrackSelectionParameters();
        boolean any = false;
        for (Tracks.Group g : choices(player.getCurrentTracks(), type)) {
            any |= g.isSelected();
            list.add(new Choice(name(g, list.size() + 1), g.isSelected(), () -> player.setTrackSelectionParameters(p.buildUpon()
                    .setTrackTypeDisabled(type, false).setOverrideForType(new TrackSelectionOverride(g.getMediaTrackGroup(), 0)).build())));
        }
        if (type == C.TRACK_TYPE_TEXT) list.add(0, new Choice("Off", !any, () -> player.setTrackSelectionParameters(
                p.buildUpon().setTrackTypeDisabled(type, true).build())));
        choose(type == C.TRACK_TYPE_TEXT ? "Subtitles" : "Sound", list);
    }

    private void chooseSpeed() {
        List<Choice> list = new ArrayList<>();
        for (float f : new float[]{.5f, .75f, 1, 1.25f, 1.5f, 1.75f, 2}) {
            list.add(new Choice(f == 1 ? "Normal" : (f == (int) f ? String.valueOf((int) f) : String.valueOf(f)) + "×", f == speed, () -> {
                speed = f;
                if (player != null) player.setPlaybackSpeed(f);
            }));
        }
        choose("Speed", list);
    }

    private void choose(String heading, List<Choice> list) {
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(8), dp(16), dp(8), dp(12));
        TextView h = words(heading, 18, Color.WHITE);
        h.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        h.setPadding(dp(16), 0, dp(16), dp(8));
        column.addView(h);
        for (Choice c : list) {
            TextView t = words(c.name, 16, c.on ? light : Color.WHITE);
            t.setMinHeight(dp(48));
            t.setGravity(Gravity.CENTER_VERTICAL);
            t.setPadding(dp(16), dp(4), dp(16), dp(4));
            t.setBackground(ripple(dp(14)));
            t.setSelected(c.on);
            t.setOnClickListener(v -> {
                c.run.run();
                closePanel();
            });
            column.addView(t, new LinearLayout.LayoutParams(-1, -2));
        }
        ScrollView box = new ScrollView(this);
        box.setBackground(round(slab, dp(26)));
        box.setClipToOutline(true);
        box.addView(column);
        FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(dp(300), -2, Gravity.CENTER);
        p.setMargins(0, dp(16), 0, dp(16));
        panel.removeAllViews();
        panel.addView(box, p);
        panel.setAlpha(0);
        panel.setVisibility(View.VISIBLE);
        panel.animate().alpha(1).setDuration(150);
        box.setTranslationY(dp(24));
        box.animate().translationY(0).setDuration(230).setInterpolator(OUT);
        main.removeCallbacks(hide);
    }

    private void closePanel() {
        if (panel.getVisibility() != View.VISIBLE) return;
        panel.setVisibility(View.GONE);
        panel.removeAllViews();
        later();
    }

    // ---------------------------------------------------------------- the screen
    private int dp(float n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    private static GradientDrawable round(int color, int radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(radius);
        return d;
    }

    private static Drawable ripple(int radius) {
        return new RippleDrawable(ColorStateList.valueOf(0x33FFFFFF), null, round(Color.WHITE, radius));
    }

    private TextView words(String text, int sp, int color) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(sp);
        t.setTextColor(color);
        return t;
    }

    private ImageButton button(String path, String name, Runnable run) {
        ImageButton b = new ImageButton(this);
        b.setImageDrawable(new Shape(path, path.equals(NEXT) || path.equals(LAST) || path.equals(PLAY)));
        b.setContentDescription(name);
        if (Build.VERSION.SDK_INT >= 26) b.setTooltipText(name);
        b.setBackground(ripple(dp(24)));
        b.setPadding(dp(12), dp(12), dp(12), dp(12));
        b.setMinimumWidth(dp(48));
        b.setMinimumHeight(dp(48));
        b.setOnClickListener(v -> {
            run.run();
            later();
        });
        return b;
    }

    /** An icon of icons.svg. */
    private final class Shape extends Drawable {
        private final Path path;
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);

        Shape(String data, boolean filled) {
            path = PathParser.createPathFromPathData(data);
            paint.setColor(Color.WHITE);
            paint.setStyle(filled ? Paint.Style.FILL : Paint.Style.STROKE);
            paint.setStrokeWidth(1.8f);
            paint.setStrokeCap(Paint.Cap.ROUND);
            paint.setStrokeJoin(Paint.Join.ROUND);
        }

        @Override
        public void draw(Canvas c) {
            c.save();
            c.translate(getBounds().left, getBounds().top);
            c.scale(getBounds().width() / 24f, getBounds().height() / 24f);
            c.drawPath(path, paint);
            c.restore();
        }

        @Override
        public int getIntrinsicWidth() { return dp(24); }

        @Override
        public int getIntrinsicHeight() { return dp(24); }

        @Override
        public void setAlpha(int a) { paint.setAlpha(a); }

        @Override
        public void setColorFilter(ColorFilter f) { paint.setColorFilter(f); }

        @Override
        public int getOpacity() { return PixelFormat.TRANSLUCENT; }
    }

    private void build() {
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        view = new PlayerView(this);
        view.setUseController(false);
        view.setShutterBackgroundColor(Color.BLACK);
        view.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        root.addView(view, new FrameLayout.LayoutParams(-1, -1));
        View touch = new View(this);
        touch.setContentDescription("Video. Tap to show the buttons.");
        Gestures gestures = new Gestures(touch);
        touch.setOnTouchListener(gestures);
        touch.setOnClickListener(v -> tapped());            // for screen readers and keyboards
        root.addView(touch, new FrameLayout.LayoutParams(-1, -1));

        status = words("", 14, Color.WHITE);
        status.setPadding(dp(16), dp(8), dp(16), dp(8));
        status.setBackground(round(0xB3000000, dp(14)));
        status.setVisibility(View.GONE);
        FrameLayout.LayoutParams below = new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER);
        below.topMargin = dp(140);
        hint = words("", 16, Color.WHITE);
        hint.setPadding(dp(16), dp(10), dp(16), dp(10));
        hint.setBackground(round(0xB3000000, dp(14)));
        hint.setVisibility(View.GONE);

        ours = new FrameLayout(this);
        root.addView(ours, new FrameLayout.LayoutParams(-1, -1));
        controls = new FrameLayout(this);
        buildTop();
        buildMiddle();
        buildBottom();
        ours.addView(controls, new FrameLayout.LayoutParams(-1, -1));
        ours.addView(status, below);
        ours.addView(hint, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));

        unlock = button(LOCK, "Unlock the screen", () -> lock(false));
        unlock.setBackground(round(0xB3000000, dp(24)));
        unlock.setVisibility(View.GONE);
        FrameLayout.LayoutParams u = new FrameLayout.LayoutParams(dp(48), dp(48), Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        u.bottomMargin = dp(40);
        ours.addView(unlock, u);

        buildProblem();
        panel = new FrameLayout(this);
        panel.setBackgroundColor(0x80000000);
        panel.setVisibility(View.GONE);
        panel.setOnClickListener(v -> closePanel());
        ours.addView(panel, new FrameLayout.LayoutParams(-1, -1));

        ViewCompat.setOnApplyWindowInsetsListener(root, (v, in) -> {
            Insets i = in.getInsets(WindowInsetsCompat.Type.displayCutout());
            int side = dp(12), left = Math.max(i.left, side), right = Math.max(i.right, side);
            top.setPadding(left, Math.max(i.top, dp(8)), right, dp(28));
            bottom.setPadding(left + dp(4), dp(28), right + dp(4), dp(16) + i.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
    }

    private static Drawable veil(GradientDrawable.Orientation way) {
        return new GradientDrawable(way, new int[]{0xB3000000, 0x00000000});
    }

    private void buildTop() {
        top = new LinearLayout(this);
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.setBackground(veil(GradientDrawable.Orientation.TOP_BOTTOM));
        top.addView(button(BACK, "Back", this::finish));
        title = words("", 16, Color.WHITE);
        title.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        title.setSingleLine();
        title.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        title.setPadding(dp(4), 0, dp(8), 0);
        top.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        sounds = button(SOUND, "Sound", () -> chooseTrack(C.TRACK_TYPE_AUDIO));
        sounds.setVisibility(View.GONE);
        texts = button(TEXT, "Subtitles", () -> chooseTrack(C.TRACK_TYPE_TEXT));
        texts.setVisibility(View.GONE);
        top.addView(sounds);
        top.addView(texts);
        if (getPackageManager().hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) top.addView(button(SMALL, "Small window", this::shrink));
        controls.addView(top, new FrameLayout.LayoutParams(-1, -2, Gravity.TOP));
    }

    private void buildMiddle() {
        LinearLayout middle = new LinearLayout(this);
        middle.setGravity(Gravity.CENTER);
        before = button(LAST, "Previous video", () -> go(at - 1));
        after = button(NEXT, "Next video", () -> go(at + 1));
        play = button(PLAY, "Play", this::toggle);
        play.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33FFFFFF), round(fill, dp(22)), null));
        play.setPadding(dp(18), dp(18), dp(18), dp(18));
        play.setScaleType(ImageButton.ScaleType.FIT_CENTER);
        LinearLayout.LayoutParams big = new LinearLayout.LayoutParams(dp(68), dp(68));
        big.setMargins(dp(32), 0, dp(32), 0);
        middle.addView(before);
        middle.addView(play, big);
        middle.addView(after);
        controls.addView(middle, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
    }

    private void buildBottom() {
        bottom = new LinearLayout(this);
        bottom.setOrientation(LinearLayout.VERTICAL);
        bottom.setBackground(veil(GradientDrawable.Orientation.BOTTOM_TOP));
        LinearLayout line = new LinearLayout(this);
        line.setGravity(Gravity.CENTER_VERTICAL);
        now = words("0:00", 13, Color.WHITE);
        total = words("0:00", 13, SOFT);
        now.setFontFeatureSettings("tnum");
        total.setFontFeatureSettings("tnum");
        bar = new SeekBar(this);
        bar.setMax(1000);
        bar.setProgressTintList(ColorStateList.valueOf(light));
        bar.setThumbTintList(ColorStateList.valueOf(light));
        bar.setSecondaryProgressTintList(ColorStateList.valueOf(0x99FFFFFF));
        bar.setProgressBackgroundTintList(ColorStateList.valueOf(0x66FFFFFF));
        bar.setContentDescription("Position");
        bar.setMinimumHeight(dp(48));
        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            private long to(SeekBar b) { return player == null || player.getDuration() == C.TIME_UNSET ? 0 : player.getDuration() * b.getProgress() / 1000; }

            @Override
            public void onProgressChanged(SeekBar b, int n, boolean byHand) {
                if (!byHand) return;
                now.setText(clock(to(b)));
                if (dragging) tell(clock(to(b)));
                else if (player != null) player.seekTo(to(b));      // the arrow keys
            }

            @Override
            public void onStartTrackingTouch(SeekBar b) {
                dragging = true;
                main.removeCallbacks(hide);
            }

            @Override
            public void onStopTrackingTouch(SeekBar b) {
                dragging = false;
                hint.setVisibility(View.GONE);
                if (player != null) player.seekTo(to(b));
                later();
            }
        });
        line.addView(now);
        line.addView(bar, new LinearLayout.LayoutParams(0, -2, 1));
        line.addView(total);
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(button(LOCK, "Lock the screen", () -> lock(true)));
        row.addView(new View(this), new LinearLayout.LayoutParams(0, 1, 1));
        row.addView(button(SPEED, "Speed", this::chooseSpeed));
        row.addView(button(EXPAND, "Fill the screen", () -> {
            boolean fill = view.getResizeMode() == AspectRatioFrameLayout.RESIZE_MODE_FIT;
            view.setResizeMode(fill ? AspectRatioFrameLayout.RESIZE_MODE_ZOOM : AspectRatioFrameLayout.RESIZE_MODE_FIT);
            say(fill ? "Filled" : "Whole picture");
        }));
        row.addView(button(TURN, "Turn the screen", () -> turn(!landscape)));
        bottom.addView(line);
        bottom.addView(row);
        controls.addView(bottom, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
    }

    private void buildProblem() {
        problem = new LinearLayout(this);
        problem.setOrientation(LinearLayout.VERTICAL);
        problem.setPadding(dp(20), dp(20), dp(20), dp(12));
        problem.setBackground(round(slab, dp(26)));
        problem.setVisibility(View.GONE);
        problemText = words("", 16, Color.WHITE);
        problem.addView(problemText);
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.END);
        row.setPadding(0, dp(12), 0, 0);
        TextView open = textButton("Open with another app", () -> {
            python("open_elsewhere", item().optString("fid"));
            finish();
        });
        openElsewhere = open;
        row.addView(open);
        row.addView(textButton("Try again", () -> {
            release();
            wasPlaying = true;
            start();
        }));
        problem.addView(row, new LinearLayout.LayoutParams(-1, -2));
        ours.addView(problem, new FrameLayout.LayoutParams(dp(330), -2, Gravity.CENTER));
    }

    private TextView textButton(String text, Runnable run) {
        TextView t = words(text, 15, light);
        t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        t.setGravity(Gravity.CENTER);
        t.setMinHeight(dp(48));
        t.setPadding(dp(12), 0, dp(12), 0);
        t.setBackground(ripple(dp(14)));
        t.setOnClickListener(v -> run.run());
        return t;
    }

    private void tell(String text) {
        hint.animate().cancel();
        hint.setText(text);
        hint.setAlpha(1);
        hint.setVisibility(View.VISIBLE);
    }

    private void say(String text) {
        tell(text);
        hint.animate().alpha(0).setStartDelay(600).setDuration(150).withEndAction(() -> hint.setVisibility(View.GONE));
    }

    private void tapped() {
        if (failed) return;
        show(!shown);
    }

    // ---------------------------------------------------------------- the finger
    /** One tap: buttons. Two taps on a side: 10 seconds. Up and down: brightness on the left, volume on the right. */
    private final class Gestures extends GestureDetector.SimpleOnGestureListener implements View.OnTouchListener {
        private final View on;
        private final GestureDetector detector = new GestureDetector(PlayerActivity.this, this);
        private final AudioManager audio = getSystemService(AudioManager.class);
        private boolean sliding, ignored;
        private float level;
        private long added, lastJump;

        Gestures(View on) { this.on = on; }

        @Override
        public boolean onTouch(View v, MotionEvent e) {
            if (e.getActionMasked() == MotionEvent.ACTION_DOWN) sliding = ignored = false;
            boolean used = detector.onTouchEvent(e);
            if ((e.getActionMasked() == MotionEvent.ACTION_UP || e.getActionMasked() == MotionEvent.ACTION_CANCEL) && sliding) say(hint.getText().toString());
            return used;
        }

        @Override
        public boolean onDown(MotionEvent e) { return true; }

        @Override
        public boolean onSingleTapUp(MotionEvent e) {
            if (System.currentTimeMillis() - lastJump < 700 && side(e) != 0) step(side(e));     // a third tap goes on
            return true;
        }

        @Override
        public boolean onSingleTapConfirmed(MotionEvent e) {
            if (System.currentTimeMillis() - lastJump > 700) tapped();
            return true;
        }

        private int side(MotionEvent e) {
            return e.getX() < on.getWidth() * .38f ? -1 : e.getX() > on.getWidth() * .62f ? 1 : 0;
        }

        @Override
        public boolean onDoubleTap(MotionEvent e) {
            if (locked || failed) return true;
            if (side(e) == 0) toggle();
            else {
                if (System.currentTimeMillis() - lastJump >= 700) added = 0;
                step(side(e));
            }
            return true;
        }

        private void step(int way) {
            if (Math.signum(added) != way) added = 0;
            added += way * STEP;
            lastJump = System.currentTimeMillis();
            on.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
            jump(way * STEP);
            say((added > 0 ? "+" : "−") + Math.abs(added) / 1000 + " s");
        }

        @Override
        public boolean onScroll(MotionEvent first, MotionEvent e, float dx, float dy) {
            if (first == null || locked || ignored) return true;
            // Swipes from the edges belong to Android.
            if (!sliding) {
                if (Math.abs(dx) > Math.abs(dy) || first.getY() < dp(48) || first.getY() > on.getHeight() - dp(48)) {
                    ignored = true;
                    return true;
                }
                sliding = true;
                level = left(first) ? brightness() : (float) audio.getStreamVolume(AudioManager.STREAM_MUSIC) / audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
            }
            level = Math.max(0, Math.min(1, level + dy / (on.getHeight() * .8f)));
            if (left(first)) {
                WindowManager.LayoutParams p = getWindow().getAttributes();
                p.screenBrightness = Math.max(.01f, level);
                getWindow().setAttributes(p);
                tell("Brightness " + Math.round(100 * level) + " %");
            } else {
                try {
                    audio.setStreamVolume(AudioManager.STREAM_MUSIC, Math.round(level * audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)), 0);
                } catch (SecurityException ignored) { }     // Do not disturb
                tell("Volume " + Math.round(100 * level) + " %");
            }
            return true;
        }

        private boolean left(MotionEvent first) { return first.getX() < on.getWidth() / 2f; }

        private float brightness() {
            float own = getWindow().getAttributes().screenBrightness;
            if (own >= 0) return own;
            return android.provider.Settings.System.getInt(getContentResolver(), android.provider.Settings.System.SCREEN_BRIGHTNESS, 128) / 255f;
        }
    }
}
