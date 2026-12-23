package app.golder;

import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ImageDecoder;
import android.graphics.Matrix;
import android.graphics.drawable.ColorDrawable;
import android.graphics.pdf.LoadParams;
import android.graphics.pdf.PdfRenderer;
import android.media.MediaMetadataRetriever;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.util.Log;
import android.util.Size;
import android.view.ViewGroup;

import androidx.core.view.WindowCompat;

import org.json.JSONArray;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.util.HashMap;

/** Pictures of files, made with Android's own readers, for phone_view.py. Called from Python's threads.
 *  A method that returns null could not read the file. */
public class Media {
    private static final int THUMB = 512;
    private static final int LISTED = 3000;             // pages that are measured when a PDF opens
    private static boolean black;                       // something is shown on a black page

    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private PdfRenderer pdf;

    public Media(Context context) {
        this.context = context.getApplicationContext();
    }

    private static byte[] jpeg(Bitmap b, int quality) {
        if (b == null) return null;
        if (b.hasAlpha()) {                             // JPEG would make transparent parts black
            Bitmap white = Bitmap.createBitmap(b.getWidth(), b.getHeight(), Bitmap.Config.ARGB_8888);
            Canvas c = new Canvas(white);
            c.drawColor(Color.WHITE);
            c.drawBitmap(b, 0, 0, null);
            b.recycle();
            b = white;
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        b.compress(Bitmap.CompressFormat.JPEG, quality, out);
        b.recycle();
        return out.toByteArray();
    }

    // ---------------------------------------------------------------- photos
    /** Turned the right way and scaled down while it is read, so that a huge photo needs little memory. */
    private static Bitmap photo(ImageDecoder.Source source, long pixels) throws IOException {
        return ImageDecoder.decodeBitmap(source, (d, info, s) -> {
            Size size = info.getSize();
            double scale = Math.min(1, Math.sqrt((double) pixels / size.getWidth() / size.getHeight()));
            d.setTargetSize(Math.max(1, (int) (size.getWidth() * scale)), Math.max(1, (int) (size.getHeight() * scale)));
            d.setAllocator(ImageDecoder.ALLOCATOR_SOFTWARE);
        });
    }

    private static Bitmap fit(Bitmap b) {
        double scale = Math.min(1, (double) THUMB / Math.max(b.getWidth(), b.getHeight()));
        if (scale == 1) return b;
        return Bitmap.createScaledBitmap(b, Math.max(1, (int) (b.getWidth() * scale)), Math.max(1, (int) (b.getHeight() * scale)), true);
    }

    public byte[] thumbOfPhoto(byte[] data) {
        try {
            return jpeg(fit(photo(ImageDecoder.createSource(ByteBuffer.wrap(data)), 4L * THUMB * THUMB)), 82);
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            Log.w("golder", "photo", e);
            return null;
        }
    }

    /** "width height" as stored, before turning. */
    public String sizeOfPhoto(byte[] data) {
        BitmapFactory.Options o = new BitmapFactory.Options();
        o.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, o);
        return o.outWidth > 0 ? o.outWidth + " " + o.outHeight : null;
    }

    /** As a JPEG of at most so many pixels, for formats the page cannot show and for photos that are too large for it. */
    public byte[] smaller(byte[] data, int pixels) {
        try {
            return jpeg(photo(ImageDecoder.createSource(ByteBuffer.wrap(data)), pixels), 92);
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            Log.w("golder", "photo", e);
            return null;
        }
    }

    // ---------------------------------------------------------------- videos
    private static Bitmap frame(MediaMetadataRetriever r) {
        String length = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION);
        long at = length != null && Long.parseLong(length) > 3000 ? 1_000_000 : 0;      // the first picture is often black
        return r.getScaledFrameAtTime(at, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, THUMB, THUMB);
    }

    /** Reads only the parts it needs from our own address. */
    public byte[] thumbOfVideo(String url) {
        MediaMetadataRetriever r = new MediaMetadataRetriever();
        try {
            r.setDataSource(url, new HashMap<>());
            return jpeg(frame(r), 82);
        } catch (RuntimeException | OutOfMemoryError e) {
            Log.w("golder", "video", e);
            return null;
        } finally {
            close(r);
        }
    }

    private static void close(MediaMetadataRetriever r) {
        try {
            r.release();
        } catch (IOException ignored) { }
    }

    /** For a file that was just uploaded: Android often has the picture already. */
    public byte[] thumbOfUri(String address, String mime) {
        Uri uri = Uri.parse(address);
        ContentResolver files = context.getContentResolver();
        try {
            return jpeg(fit(files.loadThumbnail(uri, new Size(THUMB, THUMB), null)), 82);
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            Log.i("golder", "no ready thumbnail: " + e);
        }
        MediaMetadataRetriever r = null;
        try {
            if (mime.startsWith("image/")) return jpeg(fit(photo(ImageDecoder.createSource(files, uri), 4L * THUMB * THUMB)), 82);
            if (mime.equals("application/pdf")) {
                ParcelFileDescriptor fd = files.openFileDescriptor(uri, "r");
                return fd == null ? null : firstPage(fd);
            }
            r = new MediaMetadataRetriever();
            r.setDataSource(context, uri);
            if (mime.startsWith("video/")) return jpeg(frame(r), 82);
            byte[] cover = r.getEmbeddedPicture();
            return cover == null ? null : thumbOfPhoto(cover);
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            Log.w("golder", "thumbnail", e);
            return null;
        } finally {
            if (r != null) close(r);
        }
    }

    // ---------------------------------------------------------------- PDF
    private static byte[] firstPage(ParcelFileDescriptor fd) throws IOException {
        try (fd; PdfRenderer r = new PdfRenderer(fd); PdfRenderer.Page p = r.openPage(0)) {
            double scale = (double) THUMB / Math.max(p.getWidth(), p.getHeight());
            return jpeg(draw(p, scale, 0, 0, Math.max(1, (int) (p.getWidth() * scale)), Math.max(1, (int) (p.getHeight() * scale))), 82);
        }
    }

    public byte[] thumbOfPdf(byte[] data) {
        File f = null;
        try {
            f = File.createTempFile("page", null, context.getCacheDir());
            ParcelFileDescriptor fd = ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_WRITE);
            f.delete();                                 // the content is gone as soon as it is closed
            try (FileOutputStream out = new FileOutputStream(fd.getFileDescriptor())) {
                out.write(data);
                return firstPage(fd.dup());
            } finally {
                fd.close();
            }
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            Log.w("golder", "pdf", e);
            return null;
        } finally {
            if (f != null) f.delete();
        }
    }

    /** Opens the file and deletes it: its content stays readable until closePdf() and no longer.
     *  Returns the size of every page as [[width, height], ...], or "password", "old" (Android before 15 has no
     *  passwords for PDFs) or "broken". */
    public synchronized String openPdf(String path, String password) {
        closePdf();
        File f = new File(path);
        try {
            ParcelFileDescriptor fd = ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY);
            f.delete();
            try {
                if (password.isEmpty()) pdf = new PdfRenderer(fd);
                else if (Build.VERSION.SDK_INT < 35) return "old";
                else pdf = new PdfRenderer(fd, new LoadParams.Builder().setPassword(password).build());
            } catch (SecurityException e) {
                fd.close();
                return Build.VERSION.SDK_INT < 35 ? "old" : "password";
            } catch (IOException | RuntimeException e) {
                fd.close();
                throw e;
            }
            JSONArray sizes = new JSONArray();
            JSONArray last = null;
            for (int i = 0; i < pdf.getPageCount(); i++) {
                if (i < LISTED) try (PdfRenderer.Page p = pdf.openPage(i)) {
                    last = new JSONArray().put(p.getWidth()).put(p.getHeight());
                }
                sizes.put(last);
            }
            return sizes.length() == 0 ? "broken" : sizes.toString();
        } catch (IOException | RuntimeException e) {
            Log.w("golder", "pdf", e);
            closePdf();
            return "broken";
        } finally {
            f.delete();
        }
    }

    private static Bitmap draw(PdfRenderer.Page p, double scale, int x, int y, int width, int height) {
        Bitmap b = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        b.eraseColor(Color.WHITE);
        Matrix m = new Matrix();
        m.setScale((float) scale, (float) scale);
        m.postTranslate(-x, -y);
        p.render(b, null, m, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
        b.setHasAlpha(false);
        return b;
    }

    /** A part of a page: `scale` pixels for each point, cut out at x, y. */
    public synchronized byte[] pdfPart(int page, double scale, int x, int y, int width, int height) {
        if (pdf == null || page < 0 || page >= pdf.getPageCount()) return null;
        try (PdfRenderer.Page p = pdf.openPage(page)) {
            return jpeg(draw(p, scale, x, y, width, height), 90);
        } catch (RuntimeException | OutOfMemoryError e) {
            Log.w("golder", "pdf page", e);
            return null;
        }
    }

    public synchronized void closePdf() {
        if (pdf != null) pdf.close();
        pdf = null;
    }

    // ---------------------------------------------------------------- the screen
    /** A photo is shown on black, up to the edges of the screen. */
    public void screen(boolean dark) {
        black = dark;
        main.post(() -> {
            if (MainActivity.current != null) MainActivity.current.colors();
        });
    }

    /** MainActivity calls this at the end of colors(). */
    static void paint(MainActivity a) {
        if (!black) return;
        ViewGroup content = a.findViewById(android.R.id.content);
        if (content.getChildCount() > 0) content.getChildAt(0).setBackgroundColor(Color.BLACK);
        a.getWindow().setBackgroundDrawable(new ColorDrawable(Color.BLACK));
        var bars = WindowCompat.getInsetsController(a.getWindow(), content);
        bars.setAppearanceLightStatusBars(false);
        bars.setAppearanceLightNavigationBars(false);
    }

    /** Opens the video player. `list` is described in PlayerActivity. */
    public void play(String list) {
        main.post(() -> context.startActivity(new Intent(context, PlayerActivity.class)
                .putExtra("list", list).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)));
    }
}
