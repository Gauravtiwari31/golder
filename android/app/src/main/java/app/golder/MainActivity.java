package app.golder;

import android.Manifest;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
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

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.util.ArrayList;
import java.util.List;

/** One WebView showing the page that phone.py serves on this phone only. */
public class MainActivity extends ComponentActivity {
    static MainActivity current;
    private static Native bridge;
    private FrameLayout root;
    private WebView page;
    private String home;
    private String folder = "/";
    private final List<Uri> shared = new ArrayList<>();

    private final ActivityResultLauncher<String[]> picker = registerForActivityResult(
            new ActivityResultContracts.OpenMultipleDocuments(), uris -> add(uris, folder, true));
    private final ActivityResultLauncher<String> permission = registerForActivityResult(
            new ActivityResultContracts.RequestPermission(), granted -> { });

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        current = this;
        if (state != null) folder = state.getString("folder", "/");
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        root = new FrameLayout(this);
        root.addView(new ProgressBar(this), new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
        setContentView(root);
        colors();
        ViewCompat.setOnApplyWindowInsetsListener(root, (v, in) -> {
            Insets i = in.getInsets(WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout() | WindowInsetsCompat.Type.ime());
            v.setPadding(i.left, i.top, i.right, i.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (page == null) moveTaskToBack(true);
                else page.evaluateJavascript("window.golderBack ? golderBack() : false", r -> {
                    if (!"true".equals(r)) moveTaskToBack(true);
                });
            }
        });
        if (state == null) receive(getIntent());
        new Thread(() -> {
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));
                if (bridge == null) bridge = new Native(this);
                String url = phone().callAttr("start", getFilesDir().getPath(), getCacheDir().getPath(), bridge).toString();
                runOnUiThread(() -> show(url));
            } catch (Throwable e) {
                Log.e("golder", "start", e);
                runOnUiThread(() -> {
                    TextView t = new TextView(this);
                    t.setPadding(48, 48, 48, 48);
                    t.setText("Golder could not start.\n\n" + e.getMessage());
                    root.removeAllViews();
                    root.addView(t);
                });
            }
        }).start();
    }

    private static PyObject phone() {
        return Python.getInstance().getModule("tgvault.phone");
    }

    private void colors() {
        boolean dark = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        root.setBackgroundColor(dark ? 0xFF17203A : Color.WHITE);
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);
        var bars = WindowCompat.getInsetsController(getWindow(), root);
        bars.setAppearanceLightStatusBars(!dark);
        bars.setAppearanceLightNavigationBars(!dark);
    }

    @Override
    public void onConfigurationChanged(Configuration c) {
        super.onConfigurationChanged(c);
        colors();
    }

    private void show(String url) {
        if (isDestroyed()) return;
        home = url;
        page = new WebView(this);
        page.getSettings().setJavaScriptEnabled(true);
        page.getSettings().setAllowFileAccess(false);
        page.getSettings().setAllowContentAccess(false);
        page.setBackgroundColor(Color.TRANSPARENT);
        page.setOverScrollMode(View.OVER_SCROLL_NEVER);
        page.setWebViewClient(new WebViewClient() {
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
                root.removeAllViews();
                v.destroy();
                show(home);
                return true;
            }
        });
        root.removeAllViews();
        root.addView(page, new FrameLayout.LayoutParams(-1, -1));
        page.loadUrl(url);
        if (!shared.isEmpty()) {
            List<Uri> now = new ArrayList<>(shared);
            shared.clear();
            add(now, "/", false);
        }
    }

    void pick(String where) {
        folder = where;
        picker.launch(new String[]{"*/*"});
    }

    private void add(List<Uri> uris, String where, boolean keep) {
        if (uris.isEmpty()) return;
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
            if (!kept.isEmpty()) phone().callAttr("picked", String.join("\n", kept), where, true);
            if (!once.isEmpty()) phone().callAttr("picked", String.join("\n", once), where, false);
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
        if (page == null) shared.addAll(uris);
        else add(uris, "/", false);
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        receive(i);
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
