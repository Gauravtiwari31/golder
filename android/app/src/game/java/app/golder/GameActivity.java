package app.golder;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;

/** A small game that is hidden in the app. It is a page on the internet, so it gets a window of its own that knows
 *  nothing about the vault. Only in builds without -Pplay, see build.gradle. */
public class GameActivity extends Activity {
    private static final String HOST = "play.notwork.world";
    private static final int SUN = 0xFFF2A81D;              // the sky of the game, while it loads
    private WebView page;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(SUN);
        View wheel = new ProgressBar(this);
        page = new WebView(this);
        page.setBackgroundColor(SUN);
        page.setOverScrollMode(View.OVER_SCROLL_NEVER);
        page.getSettings().setJavaScriptEnabled(true);
        page.getSettings().setDomStorageEnabled(true);      // the stars somebody has won
        page.getSettings().setAllowFileAccess(false);
        page.getSettings().setAllowContentAccess(false);
        page.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageCommitVisible(WebView v, String url) {
                root.removeView(wheel);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                if (HOST.equals(r.getUrl().getHost()) && "https".equals(r.getUrl().getScheme())) return false;
                if ("https".equals(r.getUrl().getScheme()) && r.hasGesture()) try {
                    startActivity(new Intent(Intent.ACTION_VIEW, r.getUrl()));
                } catch (ActivityNotFoundException ignored) { }
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (!r.isForMainFrame() || isFinishing()) return;
                Toast.makeText(GameActivity.this, "This needs an internet connection.", Toast.LENGTH_SHORT).show();
                finish();
            }

            @Override
            public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
                finish();
                return true;                                // otherwise Android would stop the uploads too
            }
        });
        root.addView(page, new FrameLayout.LayoutParams(-1, -1));
        root.addView(wheel, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
        ViewCompat.setOnApplyWindowInsetsListener(root, (v, in) -> {
            Insets b = in.getInsets(WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout() | WindowInsetsCompat.Type.ime());
            v.setPadding(b.left, b.top, b.right, b.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        setContentView(root);
        var bars = WindowCompat.getInsetsController(getWindow(), root);
        bars.setAppearanceLightStatusBars(true);
        bars.setAppearanceLightNavigationBars(true);
        page.loadUrl("https://" + HOST + "/");
    }

    @Override
    protected void onPause() {
        super.onPause();
        page.onPause();                                     // the game stops itself when it cannot be seen
    }

    @Override
    protected void onResume() {
        super.onResume();
        page.onResume();
    }

    @Override
    protected void onDestroy() {
        ((ViewGroup) page.getParent()).removeView(page);
        page.destroy();
        super.onDestroy();
    }
}
