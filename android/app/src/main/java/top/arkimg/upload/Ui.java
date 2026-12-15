package top.arkimg.upload;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

final class Ui {
    private Ui() {
    }

    static int dp(Activity activity, int value) {
        return (int) (activity.getResources().getDisplayMetrics().density * value);
    }

    static TextView text(Activity activity, String value, float sp, String color,
                         boolean bold, int topDp, int bottomDp) {
        TextView view = new TextView(activity);
        view.setText(value);
        view.setTextSize(sp);
        view.setTextColor(Color.parseColor(color));
        if (bold) {
            view.setTypeface(Typeface.DEFAULT_BOLD);
        }
        view.setLineSpacing(0, 1.2f);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(activity, topDp);
        lp.bottomMargin = dp(activity, bottomDp);
        view.setLayoutParams(lp);
        return view;
    }

    static EditText input(Activity activity, String hint, String value, int inputType) {
        EditText input = new EditText(activity);
        input.setHint(hint);
        input.setText(value);
        input.setInputType(inputType);
        input.setSingleLine(true);
        input.setTextSize(15);
        input.setTextColor(Color.parseColor("#E7E9EE"));
        input.setHintTextColor(Color.parseColor("#5A6375"));
        input.setPadding(dp(activity, 12), dp(activity, 11), dp(activity, 12), dp(activity, 11));
        input.setBackground(rounded("#1B1F27", dp(activity, 10), "#2A3242", dp(activity, 1)));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(activity, 12);
        input.setLayoutParams(lp);
        return input;
    }

    static Button button(Activity activity, String label) {
        Button button = new Button(activity);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextSize(15);
        button.setTextColor(Color.WHITE);
        button.setBackgroundTintList(ColorStateList.valueOf(Color.parseColor("#2F6FED")));
        button.setPadding(dp(activity, 14), dp(activity, 10), dp(activity, 14), dp(activity, 10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(activity, 10);
        button.setLayoutParams(lp);
        return button;
    }

    static GradientDrawable rounded(String color, int radiusPx, String strokeColor, int strokePx) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(Color.parseColor(color));
        drawable.setCornerRadius(radiusPx);
        if (strokePx > 0) {
            drawable.setStroke(strokePx, Color.parseColor(strokeColor));
        }
        return drawable;
    }
}
