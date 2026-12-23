package app.golder;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Configuration;

import org.json.JSONException;
import org.json.JSONObject;

/** The colours chosen in the settings of the page. Kept here too, because the app draws before the page is there. */
final class Look {
    private Look() { }

    /** The few choices that Android needs before Python and the page are ready. */
    static SharedPreferences choices(Context c) {
        return c.getSharedPreferences("choices", Context.MODE_PRIVATE);
    }

    static boolean dark(Context c) {
        String theme = choices(c).getString("theme", "system");
        if (!theme.equals("system")) return theme.equals("dark");
        return (c.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
    }

    /** From the page, after each start and each change: {look, black, opening, light: {colours}, dark: {colours}}. */
    static boolean keep(Context c, String all) {
        if (all.equals(choices(c).getString("look", ""))) return false;
        choices(c).edit().putString("look", all).apply();
        return true;
    }

    static JSONObject all(Context c) {
        try {
            return new JSONObject(choices(c).getString("look", "{}"));
        } catch (JSONException e) {
            return new JSONObject();
        }
    }

    /** The style in looks.xml for the start screen and the mark. */
    static int style(Context c) {
        JSONObject all = all(c);
        boolean black = all.optBoolean("black");
        String name = "Look." + all.optString("look", "blue") + switch (choices(c).getString("theme", "system")) {
            case "light" -> ".light";
            case "dark" -> black ? ".black" : ".dark";
            default -> black ? ".auto" : "";
        } + (all.optBoolean("opening", true) ? "" : ".still");
        int id = c.getResources().getIdentifier(name, "style", c.getPackageName());
        return id == 0 ? R.style.Golder : id;
    }

    /** bg: the page, fill: filled buttons (white text), slab: the drive at the bottom, light: its light, edge: its border. */
    static int color(Context c, String name) {
        return color(c, name, dark(c));
    }

    static int color(Context c, String name, boolean dark) {
        JSONObject colors = all(c).optJSONObject(dark ? "dark" : "light");
        if (colors != null && colors.has(name)) return 0xFF000000 | Integer.parseInt(colors.optString(name).substring(1), 16);
        return switch (name) {
            case "bg" -> dark ? 0xFF0E1526 : 0xFFF5F7FB;
            case "slab" -> dark ? 0xFF1F2B4D : 0xFF14213D;
            case "edge" -> dark ? 0xFF34436C : 0xFF14213D;
            case "light" -> 0xFF7BA6FF;
            default -> 0xFF155EEF;
        };
    }

    /** Text on bg. */
    static int ink(Context c) {
        return dark(c) ? 0xFFEAF0FB : 0xFF14213D;
    }

    static int soft(Context c) {
        return dark(c) ? 0xFFA3B0CA : 0xFF56617A;
    }
}
