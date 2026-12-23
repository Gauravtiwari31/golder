package app.golder;

import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import android.util.Log;
import android.webkit.MimeTypeMap;
import android.widget.Toast;

import androidx.core.content.FileProvider;

import com.chaquo.python.PyException;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileNotFoundException;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.ArrayList;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** What phone.py and android.py need from Android. Called from Python's threads. */
public class Native {
    private static final ExecutorService python = Executors.newSingleThreadExecutor();      // Python may be busy
    private static Native bridge;
    static volatile boolean ready;                      // phone.py has started and knows about the transfers
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());

    Native(Context context) {
        this.context = context.getApplicationContext();
    }

    // ---------------------------------------------------------------- the start of Python
    static PyObject phone() {
        return Python.getInstance().getModule("tgvault.phone");
    }

    /** The slow part, about two seconds. GolderApp begins with it before there is a window. */
    static synchronized PyObject load(Context c) {
        long t = SystemClock.elapsedRealtime();
        if (!Python.isStarted()) {
            Python.start(new AndroidPlatform(c.getApplicationContext()));
            Python.getInstance().getModule("gc").callAttr("disable");       // phone.start() turns it on again:
        }                                                                   // nothing of what is loaded is ever thrown away
        long started = SystemClock.elapsedRealtime();
        PyObject phone = phone();
        if (!ready) Log.i("golder", "start: python " + (started - t) + " ms, modules " + (SystemClock.elapsedRealtime() - started) + " ms");
        return phone;
    }

    /** Returns the address of the page. */
    static synchronized String start(Context c) {
        PyObject phone = load(c);
        if (bridge == null) bridge = new Native(c);
        String url = phone.callAttr("start", c.getFilesDir().getPath(), c.getCacheDir().getPath(), bridge).toString();
        ready = true;
        return url;
    }

    private ContentResolver files() {
        return context.getContentResolver();
    }

    /** Tells phone.py what happened: network, button, timed_out or opened_again. */
    static void tell(String what, Object... args) {
        if (!ready) return;
        Object[] all = new Object[args.length + 1];
        all[0] = what;
        System.arraycopy(args, 0, all, 1, args.length);
        python.execute(() -> {
            try {
                phone().callAttr("tell", all);
            } catch (PyException e) {
                Log.w("golder", what, e);
            }
        });
    }

    // ---------------------------------------------------------------- the network
    /** Reports free (no data limit), metered or none, now and after every change. */
    public void watch() {
        ConnectivityManager m = context.getSystemService(ConnectivityManager.class);
        if (m.getActiveNetwork() == null) tell("network", "none");
        m.registerDefaultNetworkCallback(new ConnectivityManager.NetworkCallback() {
            private String kind = "none", told = "";
            private boolean blocked;

            private void report() {
                String now = blocked ? "none" : kind;
                if (!now.equals(told)) tell("network", told = now);
            }

            @Override
            public void onCapabilitiesChanged(Network n, NetworkCapabilities c) {
                kind = !c.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) ? "none"
                        : c.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED) ? "free" : "metered";
                report();
            }

            @Override
            public void onBlockedStatusChanged(Network n, boolean now) {        // data saver or battery saver
                blocked = now;
                report();
            }

            @Override
            public void onLost(Network n) {
                kind = "none";
                report();
            }
        }, main);
    }

    // ---------------------------------------------------------------- reading and writing files
    public void pick(String folder) {
        main.post(() -> {
            if (MainActivity.current != null) MainActivity.current.pick(folder);
        });
    }

    public String describe(String uri) throws Exception {
        JSONObject out = new JSONObject();
        try (Cursor c = files().query(Uri.parse(uri), null, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                int i = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (i >= 0 && !c.isNull(i)) out.put("name", c.getString(i));
                i = c.getColumnIndex(OpenableColumns.SIZE);
                if (i >= 0 && !c.isNull(i) && c.getLong(i) > 0) out.put("size", c.getLong(i));
                i = c.getColumnIndex(DocumentsContract.Document.COLUMN_LAST_MODIFIED);
                if (i >= 0 && !c.isNull(i) && c.getLong(i) > 0) out.put("mtime", c.getLong(i) / 1000.0);
            }
        }
        return out.toString();
    }

    /** Android remembers only some hundred picked files for an app. */
    public void release(String uri) {
        try {
            files().releasePersistableUriPermission(Uri.parse(uri), Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } catch (SecurityException ignored) { }     // it was shared by another app, or is released already
    }

    private int open(String uri, String mode) throws Exception {
        ParcelFileDescriptor fd = files().openFileDescriptor(Uri.parse(uri), mode);
        if (fd == null) throw new FileNotFoundException(uri);
        return fd.detachFd();
    }

    public int openRead(String uri) throws Exception {
        return open(uri, "r");
    }

    public int openWrite(String uri) throws Exception {
        return open(uri, "w");
    }

    public String createDownload(String name, String mime, String folder) throws Exception {
        // Android adds another ending when it thinks that the name does not fit the type. So it says the type.
        String known = MimeTypeMap.getSingleton().getMimeTypeFromExtension(name.substring(name.lastIndexOf('.') + 1).toLowerCase(Locale.ROOT));
        ContentValues v = new ContentValues();
        v.put(MediaStore.Downloads.DISPLAY_NAME, name);
        v.put(MediaStore.Downloads.MIME_TYPE, known == null || !name.contains(".") ? "application/octet-stream" : known);
        v.put(MediaStore.Downloads.RELATIVE_PATH, "Download/Golder" + (folder.isEmpty() ? "" : "/" + folder));
        v.put(MediaStore.Downloads.IS_PENDING, 1);
        Uri uri = files().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
        if (uri == null) throw new FileNotFoundException(name);
        return uri.toString();
    }

    public void finishDownload(String uri, boolean ok) {
        if (!ok) {
            files().delete(Uri.parse(uri), null, null);
            return;
        }
        ContentValues v = new ContentValues();
        v.put(MediaStore.Downloads.IS_PENDING, 0);
        files().update(Uri.parse(uri), v, null, null);
    }

    // ---------------------------------------------------------------- the look
    /** system, light or dark. Kept here too, because the window is drawn before the page is there. */
    public void theme(String name) {
        Look.choices(context).edit().putString("theme", name).apply();
        repaint();
    }

    /** The colours of the page as JSON, see Look.java. */
    public void look(String colors) {
        if (Look.keep(context, colors)) repaint();
    }

    private void repaint() {
        main.post(() -> {
            if (MainActivity.current != null) MainActivity.current.colors();
        });
    }

    public void back(boolean on) {
        main.post(() -> {
            if (MainActivity.current != null) MainActivity.current.canGoBack(on);
        });
    }

    // ---------------------------------------------------------------- the app lock
    public boolean locked() {
        return Lock.it.locked();
    }

    public int lockAfter() {
        return Lock.it.after();
    }

    public boolean hidden() {
        return Lock.it.hidden();
    }

    /** Whether the phone itself has a screen lock. Without one there is nothing to ask for. */
    public boolean canLock() {
        return Lock.secure(context);
    }

    public void lock(int seconds) {
        main.post(() -> Lock.it.change(seconds));
    }

    public void hide(boolean on) {
        main.post(() -> Lock.it.hide(on));
    }

    // ---------------------------------------------------------------- other apps
    public void view(String path, String mime) {
        send(new Intent(Intent.ACTION_VIEW).setDataAndType(shared(path), mime));
    }

    public void share(String path, String mime) {
        Uri uri = shared(path);
        Intent i = new Intent(Intent.ACTION_SEND).setType(mime).putExtra(Intent.EXTRA_STREAM, uri);
        i.setClipData(ClipData.newRawUri(null, uri));
        send(Intent.createChooser(i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null));
    }

    public void shareMany(String paths, String mime) throws JSONException {
        JSONArray all = new JSONArray(paths);
        ArrayList<Uri> uris = new ArrayList<>();
        for (int n = 0; n < all.length(); n++) uris.add(shared(all.getString(n)));
        ClipData clip = ClipData.newRawUri(null, uris.get(0));
        for (Uri u : uris.subList(1, uris.size())) clip.addItem(new ClipData.Item(u));
        Intent i = new Intent(Intent.ACTION_SEND_MULTIPLE).setType(mime).putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris);
        i.setClipData(clip);
        send(Intent.createChooser(i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null));
    }

    public void shareText(String text) {
        send(Intent.createChooser(new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), null));
    }

    public void browse(String address) {
        send(new Intent(Intent.ACTION_VIEW, Uri.parse(address)));
    }

    /** Not in every build, see build.gradle. */
    public void game() {
        main.post(() -> {
            try {
                context.startActivity(new Intent().setClassName(context, "app.golder.GameActivity").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } catch (ActivityNotFoundException ignored) { }
        });
    }

    private Uri shared(String path) {
        return FileProvider.getUriForFile(context, context.getPackageName() + ".files", new File(path));
    }

    private void send(Intent i) {
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        main.post(() -> Lock.it.whenOpen(() -> {        // Android lets only an app that is on the screen open another one
            try {
                context.startActivity(i);
            } catch (ActivityNotFoundException e) {
                Toast.makeText(context, "No app on this phone can open this file. Save it to the phone instead.", Toast.LENGTH_LONG).show();
            }
        }));
    }

    /** What the notification shows while files move, see TransferService. Empty when done. */
    public void busy(String text) {
        main.post(() -> TransferService.update(context, text));
    }

    public void ended(String title, String text) {
        main.post(() -> TransferService.ended(context, title, text));
    }

    // ---------------------------------------------------------------- the vault key
    private SecretKey keystoreKey() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey) store.getKey("golder", null);
        if (key != null) return key;
        KeyGenerator g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        g.init(new KeyGenParameterSpec.Builder("golder", KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build());
        return g.generateKey();
    }

    public String seal(String text) throws Exception {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.ENCRYPT_MODE, keystoreKey());
        byte[] sealed = c.doFinal(text.getBytes(StandardCharsets.UTF_8));
        return Base64.encodeToString(c.getIV(), Base64.NO_WRAP) + ":" + Base64.encodeToString(sealed, Base64.NO_WRAP);
    }

    public String unseal(String sealed) throws Exception {
        String[] p = sealed.split(":");
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.DECRYPT_MODE, keystoreKey(), new GCMParameterSpec(128, Base64.decode(p[0], Base64.NO_WRAP)));
        return new String(c.doFinal(Base64.decode(p[1], Base64.NO_WRAP)), StandardCharsets.UTF_8);
    }
}
