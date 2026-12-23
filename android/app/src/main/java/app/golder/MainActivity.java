package app.golder;

import android.Manifest;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Process;
import android.os.SystemClock;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.ComponentActivity;
import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.content.IntentCompat;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;

import java.util.ArrayList;
import java.util.List;

/** One WebView showing the page that phone.py serves on this phone only. */
public class MainActivity extends ComponentActivity {
    static MainActivity current;
    private FrameLayout root;
    private Opening opening;
    private WebView page;
    private String home;                // the page's address, null while Python starts
    private float top, bottom;          // the status bar and the gesture bar, in the page's pixels
    private String folder = "/";
    private final List<Runnable> later = new ArrayList<>();

    private final ActivityResultLauncher<String[]> picker = registerForActivityResult(
            new ActivityResultContracts.OpenMultipleDocuments(), uris -> add(uris, folder, true));
    private final OnBackPressedCallback back = new OnBackPressedCallback(Build.VERSION.SDK_INT < 31) {
        @Override
        public void handleOnBackPressed() {
            if (home == null || Lock.it.locked()) moveTaskToBack(true);
            else page.evaluateJavascript("window.golderBack ? golderBack() : false", r -> {
                if (!"true".equals(r)) moveTaskToBack(true);
            });
        }
    };
    private final ActivityResultLauncher<String> permission = registerForActivityResult(
            new ActivityResultContracts.RequestPermission(), granted -> { });

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        current = this;
        if (state != null) folder = state.getString("folder", "/");
        if ((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0)        // the test build, for long tests
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        root = new FrameLayout(this);
        opening = new Opening(this);
        root.addView(opening);
        setContentView(root);
        if (Build.VERSION.SDK_INT >= 31) getSplashScreen().setOnExitAnimationListener(start -> {
            var began = start.getIconAnimationStart();          // the arrow may finish landing
            var takes = start.getIconAnimationDuration();
            long left = began == null || takes == null ? 0 : began.plus(takes).toEpochMilli() - System.currentTimeMillis();
            start.postDelayed(() -> {
                opening.run();
                start.remove();
                colors();                                       // Android forgets the colour of the status bar here
            }, Math.max(0, Math.min(left, 500)));
        });
        else opening.run();
        float dp = getResources().getDisplayMetrics().density;
        colors();
        ViewCompat.setOnApplyWindowInsetsListener(root, (v, in) -> {        // the page fills the space behind the bars
            Insets b = in.getInsets(WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout());
            Insets k = in.getInsets(WindowInsetsCompat.Type.ime());
            v.setPadding(b.left, 0, b.right, k.bottom);
            top = b.top / dp;
            bottom = (k.bottom > 0 ? 0 : b.bottom) / dp;
            tellInsets();
            return WindowInsetsCompat.CONSUMED;
        });
        root.post(this::makePage);
        getOnBackPressedDispatcher().addCallback(this, back);
        if (state == null) receive(getIntent());
        new Thread(() -> {
            try {
                String url = Native.start(this);
                runOnUiThread(() -> show(url));
            } catch (Throwable e) {
                Log.e("golder", "start", e);
                runOnUiThread(() -> {
                    TextView t = new TextView(this);
                    t.setPadding(48, 48, 48, 48);
                    t.setText("Golder could not start.\n\n" + e.getMessage());
                    t.setTextColor(Look.ink(this));
                    t.setGravity(Gravity.CENTER);
                    root.removeAllViews();
                    root.addView(t);
                });
            }
        }).start();
    }

    void canGoBack(boolean on) {
        back.setEnabled(on || Build.VERSION.SDK_INT < 31);      // older versions would close the page
    }

    void colors() {
        boolean dark = Look.dark(this);
        int color = Look.color(this, "bg");
        root.setBackgroundColor(color);
        getWindow().setBackgroundDrawable(new ColorDrawable(color));
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);
        var bars = WindowCompat.getInsetsController(getWindow(), root);
        bars.setAppearanceLightStatusBars(!dark);
        bars.setAppearanceLightNavigationBars(!dark);
        if (Build.VERSION.SDK_INT >= 31) getSplashScreen().setSplashScreenTheme(Look.style(this));      // for the next start
        Media.paint(this);
    }

    private void tellInsets() {
        if (home != null) page.evaluateJavascript("window.golderInsets && golderInsets(" + top + "," + bottom + ")", null);
    }

    /** The page shows what has changed now, not up to a second later. */
    void refresh() {
        if (home != null) page.evaluateJavascript("window.refresh && refresh()", null);
    }

    @Override
    public void onConfigurationChanged(Configuration c) {
        super.onConfigurationChanged(c);
        colors();
    }

    /** Made while Python starts, because the first WebView of an app takes a while. */
    private void makePage() {
        if (page != null || isDestroyed()) return;
        page = new WebView(this);
        page.getSettings().setJavaScriptEnabled(true);
        page.getSettings().setAllowFileAccess(false);
        page.getSettings().setAllowContentAccess(false);
        page.setBackgroundColor(Color.TRANSPARENT);
        page.setOverScrollMode(View.OVER_SCROLL_NEVER);
        page.setVerticalScrollBarEnabled(false);                    // long lists have a handle of their own
        // Otherwise password managers offer to keep the passphrase, and one wrong tap puts the key to all files online.
        page.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        page.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageCommitVisible(WebView v, String url) {        // it shows the same mark in the same place
                v.postVisualStateCallback(0, new WebView.VisualStateCallback() {
                    @Override
                    public void onComplete(long id) {
                        Log.i("golder", "start: page after " + (SystemClock.uptimeMillis() - Process.getStartUptimeMillis()) + " ms");
                        root.removeView(opening);
                    }
                });
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                tellInsets();
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                if (r.getUrl().toString().startsWith(home)) return false;
                if ("https".equals(r.getUrl().getScheme())) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, r.getUrl()));
                    } catch (android.content.ActivityNotFoundException ignored) { }
                }
                return true;
            }

            @Override
            public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
                root.removeView(v);
                v.destroy();
                page = null;
                makePage();
                if (home != null) show(home);
                return true;
            }
        });
        root.addView(page, 0, new FrameLayout.LayoutParams(-1, -1));
    }

    private void show(String url) {
        if (isDestroyed()) return;
        makePage();
        home = url;
        page.loadUrl(url + "?top=" + top + "&bottom=" + bottom + "&light=" + opening.run());
        Native.tell("opened_again");
        List<Runnable> now = new ArrayList<>(later);
        later.clear();
        now.forEach(Runnable::run);
    }

    void pick(String where) {
        folder = where;
        Lock.it.picking();
        picker.launch(new String[]{"*/*"});
    }

    private void add(List<Uri> uris, String where, boolean keep) {
        if (uris.isEmpty()) return;
        if (home == null) {                         // Python is not running yet, for example because Android stopped
            later.add(() -> add(uris, where, keep));        // the app while the file picker was open
            return;
        }
        if (Build.VERSION.SDK_INT >= 33) permission.launch(Manifest.permission.POST_NOTIFICATIONS);
        List<String> kept = new ArrayList<>(), once = new ArrayList<>();
        for (Uri u : uris) {
            if (!"content".equals(u.getScheme()) || (getPackageName() + ".files").equals(u.getAuthority())) continue;
            boolean ok = keep;
            if (keep) try {                         // so uploads can go on after the app was closed
                getContentResolver().takePersistableUriPermission(u, Intent.FLAG_GRANT_READ_URI_PERMISSION);
            } catch (SecurityException e) {
                ok = false;
            }
            (ok ? kept : once).add(u.toString());
        }
        new Thread(() -> {
            if (!kept.isEmpty()) Native.phone().callAttr("picked", String.join("\n", kept), where, true);
            if (!once.isEmpty()) Native.phone().callAttr("picked", String.join("\n", once), where, false);
        }).start();
    }

    /** "Share" from another app. */
    private void receive(Intent i) {
        if (i == null) return;
        List<Uri> uris = new ArrayList<>();
        if (Intent.ACTION_SEND.equals(i.getAction())) {
            Uri u = IntentCompat.getParcelableExtra(i, Intent.EXTRA_STREAM, Uri.class);
            if (u != null) uris.add(u);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(i.getAction())) {
            List<Uri> many = IntentCompat.getParcelableArrayListExtra(i, Intent.EXTRA_STREAM, Uri.class);
            if (many != null) uris.addAll(many);
        } else return;
        Toast.makeText(this, uris.isEmpty() ? "Golder can only upload files." : "Added to uploads", Toast.LENGTH_SHORT).show();
        add(uris, "/", false);
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        receive(i);
    }

    @Override
    protected void onStart() {
        super.onStart();
        TransferService.seen(this);
        Native.tell("opened_again");
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.putString("folder", folder);
    }

    @Override
    protected void onDestroy() {
        if (current == this) current = null;
        if (page != null) page.destroy();
        super.onDestroy();
    }
}
