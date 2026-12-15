package top.arkimg.upload;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;

/**
 * Upload-only companion app: configure a server URL and upload token, then pick
 * images or receive them from the Android share sheet.
 */
public class MainActivity extends Activity {
    static final String PREFS = "ark_upload";
    static final String KEY_SERVER = "server";
    static final String KEY_TOKEN = "token";
    static final String DEFAULT_SERVER = "https://mcp.arkimg.top";
    private static final int REQ_PICK = 1001;

    private EditText serverInput;
    private EditText tokenInput;
    private TextView status;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(buildUi());
        loadSettings();
        handleSetupIntent(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleSetupIntent(intent);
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

        root.addView(Ui.text(this, "Ark 上传", 23, "#E7E9EE", true, 0, 6));
        root.addView(Ui.text(this,
                "选择图片上传，或从相册把图片分享到本应用。上传后可以直接在对话里使用最新上传的图片。",
                13, "#8B93A3", false, 0, 6));
        root.addView(Ui.text(this, "版本 1.0.2", 12, "#5F6B80", false, 0, 18));

        root.addView(Ui.text(this, "服务器地址", 13, "#8B93A3", false, 0, 4));
        serverInput = Ui.input(this, "https://mcp.arkimg.top", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        root.addView(serverInput);

        root.addView(Ui.text(this, "上传 Token（ARK_UPLOAD_TOKEN）", 13, "#8B93A3", false, 0, 4));
        tokenInput = Ui.input(this, "上传专用 Token", "",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        root.addView(tokenInput);

        Button paste = Ui.button(this, "从剪贴板填入 Token");
        paste.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                pasteTokenFromClipboard();
            }
        });
        root.addView(paste);

        Button save = Ui.button(this, "保存配置");
        save.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                if (saveSettings()) {
                    toast("已保存");
                }
            }
        });
        root.addView(save);

        Button pick = Ui.button(this, "选择图片上传");
        pick.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                if (!saveSettings()) {
                    return;
                }
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("image/*");
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try {
                    startActivityForResult(intent, REQ_PICK);
                } catch (Exception e) {
                    setStatus("无法打开图片选择器：" + e.getMessage());
                }
            }
        });
        root.addView(pick);

        status = Ui.text(this, "", 13, "#8B93A3", false, 14, 0);
        root.addView(status);

        root.addView(Ui.text(this,
                "提示：从上传网页的「安装 Ark 上传 App 后，点这里自动配置」入口可以直接带入服务器地址和 Token；"
                        + "也可以先在上传网页复制链接，再回到这里点「从剪贴板填入 Token」。",
                12, "#5F6B80", false, 18, 0));
        return scroll;
    }

    private void loadSettings() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        serverInput.setText(prefs.getString(KEY_SERVER, DEFAULT_SERVER));
        tokenInput.setText(prefs.getString(KEY_TOKEN, ""));
    }

    private boolean saveSettings() {
        String server = serverInput.getText().toString().trim();
        String token = tokenInput.getText().toString().trim();
        while (server.endsWith("/")) {
            server = server.substring(0, server.length() - 1);
        }
        if (!server.startsWith("https://")) {
            setStatus("服务器地址需要以 https:// 开头");
            return false;
        }
        if (token.isEmpty()) {
            setStatus("请先填写上传 Token");
            return false;
        }
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                .putString(KEY_SERVER, server)
                .putString(KEY_TOKEN, token)
                .apply();
        serverInput.setText(server);
        setStatus("配置已保存");
        return true;
    }

    private void pasteTokenFromClipboard() {
        String text = readClipboard();
        if (text == null) {
            setStatus("剪贴板是空的");
            return;
        }
        String token = text.trim();
        String server = null;
        try {
            Uri uri = Uri.parse(token);
            String uriToken = uri.getQueryParameter("token");
            if (uriToken != null && !uriToken.isEmpty()) {
                token = uriToken;
                server = uri.getQueryParameter("server");
            }
        } catch (Exception ignored) {
            // Plain text token: use it as-is.
        }
        if (token.contains("://")) {
            setStatus("剪贴板内容里没有找到 Token");
            return;
        }
        if (server != null && server.startsWith("https://")) {
            while (server.endsWith("/")) {
                server = server.substring(0, server.length() - 1);
            }
            serverInput.setText(server);
        }
        tokenInput.setText(token);
        setStatus("已填入 Token");
    }

    private String readClipboard() {
        ClipboardManager manager = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (manager == null || !manager.hasPrimaryClip()) {
            return null;
        }
        ClipData clip = manager.getPrimaryClip();
        if (clip == null || clip.getItemCount() == 0) {
            return null;
        }
        CharSequence text = clip.getItemAt(0).coerceToText(this);
        return text == null ? null : text.toString().trim();
    }

    @Override
    @SuppressWarnings("deprecation")
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_PICK || resultCode != RESULT_OK || data == null) {
            return;
        }
        ArrayList<String> uris = new ArrayList<>();
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                Uri uri = data.getClipData().getItemAt(i).getUri();
                if (uri != null) {
                    uris.add(uri.toString());
                }
            }
        } else if (data.getData() != null) {
            uris.add(data.getData().toString());
        }
        if (uris.isEmpty()) {
            setStatus("没有选择图片");
            return;
        }
        Intent upload = new Intent(this, UploadActivity.class);
        upload.putStringArrayListExtra(UploadActivity.EXTRA_URIS, uris);
        startActivity(upload);
    }

    private void handleSetupIntent(Intent intent) {
        if (intent == null || !Intent.ACTION_VIEW.equals(intent.getAction())
                || intent.getData() == null) {
            return;
        }
        Uri data = intent.getData();
        if (!"arkupload".equals(data.getScheme()) || !"setup".equals(data.getHost())) {
            return;
        }
        String server = data.getQueryParameter("server");
        String token = data.getQueryParameter("token");
        if (server != null && server.startsWith("https://")) {
            while (server.endsWith("/")) {
                server = server.substring(0, server.length() - 1);
            }
            serverInput.setText(server);
        }
        if (token != null && !token.isEmpty()) {
            tokenInput.setText(token);
        }
        if (saveSettings()) {
            setStatus("已从上传页面完成配置，可以开始上传");
        }
        intent.setData(null);
    }

    private void setStatus(String message) {
        status.setText(message);
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }
}
