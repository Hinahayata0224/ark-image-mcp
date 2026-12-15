package top.arkimg.upload;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Handles images shared from other apps and uploads them to the configured server. */
public class UploadActivity extends Activity {
    static final String EXTRA_URIS = "upload_uris";

    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private TextView title;
    private TextView message;
    private Button settingsButton;
    private Button doneButton;
    private String server;
    private String token;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        SharedPreferences prefs = getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE);
        server = prefs.getString(MainActivity.KEY_SERVER, "").trim();
        token = prefs.getString(MainActivity.KEY_TOKEN, "").trim();
        while (server.endsWith("/")) {
            server = server.substring(0, server.length() - 1);
        }
        setContentView(buildUi());

        List<Uri> uris = collectUris(getIntent());
        if (server.isEmpty() || token.isEmpty()) {
            title.setText("需要先配置");
            message.setText("还没有设置服务器地址或上传 Token。");
            settingsButton.setVisibility(View.VISIBLE);
            return;
        }
        if (uris.isEmpty()) {
            title.setText("没有收到图片");
            message.setText("请从相册重新分享图片，或者回到 Ark 上传里选择图片。");
            return;
        }
        startUpload(uris);
    }

    private View buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.parseColor("#15171C"));
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = Ui.dp(this, 20);
        root.setPadding(pad, Ui.dp(this, 28), pad, Ui.dp(this, 28));
        scroll.addView(root);

        title = Ui.text(this, "正在上传", 22, "#E7E9EE", true, 0, 10);
        root.addView(title);
        message = Ui.text(this, "", 14, "#B7BFCE", false, 0, 10);
        root.addView(message);

        settingsButton = Ui.button(this, "打开设置");
        settingsButton.setVisibility(View.GONE);
        settingsButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                startActivity(new Intent(UploadActivity.this, MainActivity.class));
                finish();
            }
        });
        root.addView(settingsButton);

        doneButton = Ui.button(this, "完成");
        doneButton.setVisibility(View.GONE);
        doneButton.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                finish();
            }
        });
        root.addView(doneButton);
        return scroll;
    }

    private void startUpload(List<Uri> uris) {
        final List<Uri> copy = new ArrayList<>(uris);
        title.setText("正在上传");
        message.setText("正在上传 0/" + copy.size() + "…");
        io.execute(new Runnable() {
            @Override
            public void run() {
                int success = 0;
                final List<String> errors = new ArrayList<>();
                for (int i = 0; i < copy.size(); i++) {
                    final int number = i + 1;
                    main.post(new Runnable() {
                        @Override
                        public void run() {
                            message.setText("正在上传 " + number + "/" + copy.size() + "…");
                        }
                    });
                    try {
                        uploadOne(copy.get(i));
                        success++;
                    } catch (Exception e) {
                        String reason = e.getMessage();
                        errors.add(reason == null || reason.isEmpty() ? e.toString() : reason);
                    }
                }
                final int ok = success;
                main.post(new Runnable() {
                    @Override
                    public void run() {
                        if (ok == copy.size()) {
                            title.setText("上传成功");
                            message.setText("已上传 " + ok + " 张。可以在对话里直接使用最新上传的图片。");
                        } else {
                            title.setText("上传未完成");
                            StringBuilder sb = new StringBuilder("成功 " + ok + " / " + copy.size());
                            for (String error : errors) {
                                sb.append("\n").append(error);
                            }
                            message.setText(sb.toString());
                        }
                        doneButton.setVisibility(View.VISIBLE);
                    }
                });
            }
        });
    }

    private void uploadOne(Uri uri) throws Exception {
        ContentResolver resolver = getContentResolver();
        String mime = resolver.getType(uri);
        boolean supported = "image/jpeg".equals(mime) || "image/jpg".equals(mime)
                || "image/png".equals(mime) || "image/webp".equals(mime)
                || "image/gif".equals(mime) || "image/bmp".equals(mime);

        // Prepare the body first so the request has a Content-Length. Chunked
        // uploads are much slower through the Cloudflare tunnel and risk the
        // ~100 s proxy timeout on multi-megabyte photos.
        File temp = File.createTempFile("ark_upload_", ".img", getCacheDir());
        try {
            if (supported) {
                try (InputStream in = openStream(uri);
                     OutputStream out = new FileOutputStream(temp)) {
                    copy(in, out);
                }
            } else {
                Bitmap bitmap;
                try (InputStream in = openStream(uri)) {
                    bitmap = BitmapFactory.decodeStream(in);
                }
                if (bitmap == null) {
                    throw new IOException("无法读取这种图片格式，请换成 JPG/PNG 再试");
                }
                mime = "image/jpeg";
                try (OutputStream out = new FileOutputStream(temp)) {
                    if (!bitmap.compress(Bitmap.CompressFormat.JPEG, 92, out)) {
                        throw new IOException("图片压缩失败");
                    }
                } finally {
                    bitmap.recycle();
                }
            }

            long length = temp.length();
            if (length <= 0) {
                throw new IOException("图片内容为空");
            }
            if (length > 25L * 1024 * 1024) {
                throw new IOException("图片超过 25 MB，请先压缩后再上传");
            }

            URL url = new URL(server + "/upload?token="
                    + URLEncoder.encode(token, StandardCharsets.UTF_8.name()));
            HttpURLConnection connection = (HttpURLConnection) url.openConnection();
            connection.setRequestMethod("POST");
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(300000);
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", mime);
            connection.setFixedLengthStreamingMode(length);

            try (OutputStream out = connection.getOutputStream();
                 InputStream in = new FileInputStream(temp)) {
                copy(in, out);
            }

            int code = connection.getResponseCode();
            InputStream response = code >= 400 ? connection.getErrorStream() : connection.getInputStream();
            String body = response == null ? "" : readAll(response);
            connection.disconnect();

            if (code != HttpURLConnection.HTTP_OK) {
                String detail = body;
                try {
                    detail = new JSONObject(body).optString("error", body);
                } catch (Exception ignored) {
                    // Keep the raw response text.
                }
                throw new IOException("服务器返回 HTTP " + code + (detail.isEmpty() ? "" : "：" + detail));
            }
            boolean ok = false;
            try {
                ok = new JSONObject(body).optBoolean("ok", false);
            } catch (Exception ignored) {
                // Treated as an unrecognised response below.
            }
            if (!ok) {
                throw new IOException("服务器没有确认上传成功");
            }
        } finally {
            //noinspection ResultOfMethodCallIgnored
            temp.delete();
        }
    }

    private InputStream openStream(Uri uri) throws IOException {
        InputStream in = getContentResolver().openInputStream(uri);
        if (in == null) {
            throw new IOException("无法打开图片");
        }
        return in;
    }

    private static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buffer = new byte[64 * 1024];
        int read;
        while ((read = in.read(buffer)) > 0) {
            out.write(buffer, 0, read);
        }
    }

    private static String readAll(InputStream in) throws IOException {
        try (InputStream stream = in) {
            byte[] buffer = new byte[4096];
            StringBuilder sb = new StringBuilder();
            int read;
            while ((read = stream.read(buffer)) > 0) {
                sb.append(new String(buffer, 0, read, StandardCharsets.UTF_8));
            }
            return sb.toString();
        }
    }

    @SuppressWarnings("deprecation")
    private List<Uri> collectUris(Intent intent) {
        List<Uri> uris = new ArrayList<>();
        if (intent == null) {
            return uris;
        }
        ArrayList<String> internal = intent.getStringArrayListExtra(EXTRA_URIS);
        if (internal != null) {
            for (String value : internal) {
                Uri uri = Uri.parse(value);
                if (uri != null) {
                    uris.add(uri);
                }
            }
            return uris;
        }
        if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            ArrayList<Uri> list;
            if (Build.VERSION.SDK_INT >= 33) {
                list = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri.class);
            } else {
                list = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            }
            if (list != null) {
                uris.addAll(list);
            }
        } else {
            Uri single;
            if (Build.VERSION.SDK_INT >= 33) {
                single = intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class);
            } else {
                single = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            }
            if (single != null) {
                uris.add(single);
            }
        }
        if (uris.isEmpty() && intent.getClipData() != null) {
            for (int i = 0; i < intent.getClipData().getItemCount(); i++) {
                Uri uri = intent.getClipData().getItemAt(i).getUri();
                if (uri != null) {
                    uris.add(uri);
                }
            }
        }
        return uris;
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        io.shutdownNow();
    }
}
