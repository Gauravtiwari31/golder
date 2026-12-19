package app.golder;

import android.content.ActivityNotFoundException;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import android.widget.Toast;

import androidx.core.content.FileProvider;

import org.json.JSONObject;

import java.io.File;
import java.io.FileNotFoundException;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** What phone.py and android.py need from Android. Called from Python's threads. */
public class Native {
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());

    Native(Context context) {
        this.context = context.getApplicationContext();
    }

    private ContentResolver files() {
        return context.getContentResolver();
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
        ContentValues v = new ContentValues();
        v.put(MediaStore.Downloads.DISPLAY_NAME, name);
        v.put(MediaStore.Downloads.MIME_TYPE, mime);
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

    // ---------------------------------------------------------------- other apps
    public void view(String path, String mime) {
        send(new Intent(Intent.ACTION_VIEW).setDataAndType(shared(path), mime));
    }

    public void share(String path, String mime) {
        Uri uri = shared(path);
        Intent i = new Intent(Intent.ACTION_SEND).setType(mime).putExtra(Intent.EXTRA_STREAM, uri);
        i.setClipData(android.content.ClipData.newRawUri(null, uri));
        send(Intent.createChooser(i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null));
    }

    private Uri shared(String path) {
        return FileProvider.getUriForFile(context, context.getPackageName() + ".files", new File(path));
    }

    private void send(Intent i) {
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        main.post(() -> {
            try {
                context.startActivity(i);
            } catch (ActivityNotFoundException e) {
                Toast.makeText(context, "No app on this phone can open this file. Save it to the phone instead.", Toast.LENGTH_LONG).show();
            }
        });
    }

    /** Progress text while files move, empty when done. */
    public void busy(String text) {
        main.post(() -> TransferService.update(context, text));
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
