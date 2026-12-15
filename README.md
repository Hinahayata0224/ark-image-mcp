# ark-image-mcp

MCP server for 火山方舟 (Volcano Ark) **Doubao-Seedream** image generation and editing,
plus a vision helper for text-only agents.

- **One generation tool** (`generate_image`) covers text-to-image, instruction-based editing,
  multi-image fusion, revisions and portraits. Seedream receives the prompt **and every
  reference image directly** — there is no intermediate vision-model prompt rewrite.
- **Character creation** (`create_character`): from photos of one person, the server extracts
  an identity profile, picks an anchor photo and generates reusable character templates.
- **One vision tool** (`inspect_image`) asks a vision model about 1–5 images (describe,
  locate, compare/verify, scene or identity profiles).
- **Chatbox/phone friendly**: streamable HTTP, a browser upload page, a static bearer token
  (header or `?token=`), auto-deferred jobs for slow calls, and optional image hosting that
  returns ready-to-use Markdown image links.
- Built on **FastMCP 4 / MCP Python SDK v2**; serves the `2026-07-28` protocol and negotiates
  older revisions per connection. Tools advertise annotations and output schemas; desktop
  results include native MCP image content.
- Offline unit tests (no API calls).

> Version 0.11 merges the old scenario tools. See [Migration from 0.10](#migration-from-010).

## Models

| Role | Default model | Override env var |
|---|---|---|
| Generation / editing | `doubao-seedream-5-5-261028` | `ARK_MODEL` |
| Coordinate-scoped edits (`region`) | `doubao-seedream-5-0-pro-260628` | `ARK_COORD_MODEL` |
| Vision (`inspect_image`) | `doubao-seed-2-1-pro-260915` | `ARK_VISION_MODEL` |

Use `model="doubao-seedream-5-0-flash-260915"` on a call for faster drafts. Seedream 5.5 /
5.0 pro / 5.0 flash accept up to 10 reference images; Seedream 4.0 accepts 14 (set
`ARK_MAX_REF_IMAGES=14`). Coordinate tags (`<bbox>`) are supported by 5.0 pro/flash, not 5.5,
so `region` edits route to `ARK_COORD_MODEL` automatically unless you pass `model`.

## Install

```bash
uv sync
```

Then either use the installed console script (`.venv/Scripts/ark-image-mcp.exe` on Windows):

```json
{
  "mcpServers": {
    "ark-image-gen": {
      "command": "C:\\path\\to\\ark-image-mcp\\.venv\\Scripts\\ark-image-mcp.exe",
      "env": { "ARK_API_KEY": "ark-..." }
    }
  }
}
```

or run it straight from git with `uvx` (no clone needed, the CLI is executable):

```json
{
  "mcpServers": {
    "ark-image-gen": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/Hinahayata0224/ark-image-mcp", "ark-image-mcp"],
      "env": { "ARK_API_KEY": "ark-..." }
    }
  }
}
```

The root `server.py` is kept as a compatibility entry point: existing configs that run
`python server.py` (including `run-http.bat` / `run-public.bat`) keep working. `python -m
ark_image_mcp.server` is equivalent.

> **Tool-call timeout (stdio)**: some hosts cancel a silent tool call. The DeepSeek Harness MCP
> client defaults to 60 s (`toolCallTimeoutMs`). A 2K Seedream call can take longer. Set that
> per-server timeout to 180–300 s when your host exposes it. Over HTTP slow calls return a job
> handle instead (see [Long calls](#long-calls-and-jobs)).

Environment variables are read from the process environment. The `run-*.bat` scripts load a
gitignored `.env.http` file next to them before starting the server; the server itself does not
read `.env` files.

## Tools

| Tool | Purpose |
|---|---|
| `generate_image` | Text-to-image / edit / multi-image fusion / revision / portrait |
| `create_character` | Photos → identity profile + anchor + standard character templates |
| `inspect_image` | Ask a vision model about 1–5 images |
| `ark_job_status` | Poll an HTTP background job |
| `ark_upload_image` | Send client-only image bytes over MCP (single or chunked base64) |
| `ark_recent_uploads` | List recent uploads (for the phone upload page flow) |
| `ark_show_image` | Return a Markdown image line (Chatbox/phone display) |

### `generate_image`

```text
generate_image(prompt, images?, size="2K", model?, region?, watermark=false, output_dir?)
```

- `images`: ordered list of upload refs (`upload:...`), local paths, public http(s) URLs or
  `data:`/`b64:` payloads. Up to 10 by default. Refer to them as **图1, 图2…** in the prompt.
  URLs are passed to Ark as-is; local files are normalized (EXIF orientation, >5000px halved)
  and sent as data URIs.
- `size`: `1K`, `1.5K`, `2K`, `4K`, or `WIDTHxHEIGHT` each side 512–4096 with area ≥ 921600.
- `model`: optional override; otherwise `ARK_MODEL` (or `ARK_COORD_MODEL` for `region`).
- `region`: `"[x1,y1,x2,y2]"` in 0–1000 coordinates. It is converted into Seedream's
  official `<bbox>x1 y1 x2 y2</bbox>` prompt tag; everything outside is requested to stay
  unchanged. Ark has no pixel-mask parameter. (The old `mask` argument was removed.)
- `output_dir`: where result files are written (default `ARK_OUTPUT_DIR`, then the server's
  working directory). Relative paths resolve against the server process.
- `watermark`: adds the "AI generated" mark.

Recipes:

```text
# text to image
generate_image(prompt="a red apple on a wooden table, soft window light")

# edit one image
generate_image(prompt="把背景换成海边，人物、衣服和构图保持不变", images=["C:/photos/a.jpg"])

# revise a previous result (previous result first, then the original)
generate_image(
  prompt="图1 是上一轮结果，只修改：手指数量不对；其余人物、服装、背景、构图与图1完全一致。",
  images=["C:/out/previous.jpg", "C:/photos/original.jpg"])

# portrait: image1 = identity template, image2 = style reference
generate_image(
  prompt="图1 中人物的脸与身份必须保持；图2 的姿势、服装、场景与光线作为参考；不要照搬图2的脸。",
  images=["C:/templates/id_front.jpg", "C:/refs/style.jpg"])

# region edit (0-1000 box); automatically uses the coordinate model
generate_image(prompt="把帽子换成红色", images=["C:/photos/a.jpg"], region="[300,80,700,420]")
```

The model sees the images, so describe *what changes* and *what must stay*; prompts over
about 300 Chinese characters / 600 English words tend to lose details.

### `inspect_image`

```text
inspect_image(images, question, max_tokens=1600)
```

`images` is 1–5 images (upload refs, paths, URLs or data URIs). The answer is plain text;
structured content also carries `{"ok": true, "answer": ...}`. Ask for JSON explicitly when
you need machine-readable output. Put all sub-questions in one call: each call takes 30–70 s.

```text
inspect_image(images=["orig.jpg", "edited.jpg"],
              question="对比原图与结果，按 intent 验收。只输出 JSON：{\"passed\": bool, \"reasons\": [...], \"summary\": \"...\"}")

inspect_image(images=["photo.jpg"], question="返回图中杯子的 [x1,y1,x2,y2]，0-1000 归一化坐标，只输出 JSON 数组")

inspect_image(images=["a.jpg", "b.jpg"], question="提取两人的身份特征并分别描述")
```

### `create_character`

```text
create_character(images, count=3, size="1024x1536", model?)
```

One server-side flow: the vision model extracts an identity profile and picks the best anchor
photo; Seedream then generates up to 5 standard templates with a neutral background and plain
clothing. Template order: `count=1` front half-body, `2` 45° side half-body, `3` front smile,
`4` 45° smile, `5` full body.

- `images`: 1–10 photos of one person (upload refs, paths, URLs or data URIs). The profile
  samples at most `ARK_MAX_VISION_IMAGES` (5) photos for the vision step; all photos are still
  sent to Seedream.
- Returns `identity_profile`, `anchor_index`, and `templates`: each has a `preset`, a reusable
  `upload:...` ref, plus `markdown`/`share_urls` when image hosting is configured.
- Over HTTP it takes 1–3 minutes and returns a job handle; poll `ark_job_status` with
  `wait_seconds=25`.

```text
create_character(images=["upload:input_ab12.jpg", "upload:input_cd34.jpg"], count=3)
# -> identity_profile, anchor_index, templates[0].ref = "upload:character_front_half_....jpg"

# Reuse: image1 = character template, image2 = style reference
generate_image(
  prompt="图1 中人物的脸与身份必须保持；图2 的姿势、服装、场景与光线作为参考；不要照搬图2的脸。",
  images=["upload:character_front_half_....jpg", "C:/refs/style.jpg"])
```

Review the templates and keep the best 2–4 as character templates. This is reference-based
identity distillation, not a trained LoRA; extreme pose changes degrade fidelity. You can still
build the same flow manually with `inspect_image` + `generate_image` if you prefer different
presets.

### Jobs, uploads and display

- `ark_job_status(job_id, wait_seconds=25)` — over HTTP, `generate_image` and `inspect_image`
  return `{"ok": true, "job_id": "...", "status": "running"}` immediately; poll with one long
  `wait_seconds=25` call (the default and the HTTP cap) until `status` is `"ok"` or `"error"`.
  On `"ok"`, `result` is the normal tool output; on `"error"` read `error` and `result`.
  Stdio calls do not defer. (25 s fits under Chatbox's ~40 s idle cutoff and cuts 70 s vision
  jobs from ~9 polls to ~3.)
- `ark_upload_image(data, filename?, upload_id?, index?, total?)` — base64 upload over MCP.
  For large images send slices with the same `upload_id`, increasing `index`, `total=N`;
  intermediate replies are `{"ok": true, "pending": true, "received": n}` and the final reply
  returns `{"ok": true, "ref": "upload:..."}`. Pass that ref inside `images` — refs are
  server-side handles and are **not** filesystem paths (passing them to workspace/file tools
  will fail; use them only with `ark_*` image inputs).
- `ark_recent_uploads(limit=5)` — newest uploads with opaque `ref` values, used after the browser
  upload page.
- `ark_show_image(image, max_dim=1024)` — uploads a chat-sized copy through the configured image
  host and returns `![image](...)`; repeat it in the reply. `image` can be an upload ref, a
  server path or an http(s) URL. There is no base64 block mode anymore (Chatbox truncated it);
  native-image hosts already get generated images inline.

On stdio, generation results already include the generated image as an MCP image content block
(disable with `ARK_INLINE_IMAGES=0`). Over HTTP the result is a deferred job (JSON), so
Chatbox uses image hosting + `markdown`.

### Results

Success: `{"ok": true, "files": [...], "prompt": "...", ...}` (only present fields are
included). With hosting configured: `share_urls`, `markdown`, `hosting`. Failure:
`{"ok": false, "error_type": "config|invalid_argument|load|api", "error": "..."}`. Errors are
returned as tool results (the model sees `ok: false`); they are not MCP protocol errors.

`generate_image`, `create_character`, `inspect_image` and `ark_job_status` advertise output
schemas and return `structuredContent` matching them; their text content is the JSON (or the
plain answer for `inspect_image`).

### Migration from 0.10

| Removed | Use instead |
|---|---|
| `ark_generate_image`, `ark_edit_image`, `ark_revise_image`, `ark_portrait_from_ref` | `generate_image` |
| `ark_generate_identity_templates` | `create_character` |
| `ark_analyze_image`, `ark_locate_object`, `ark_verify_edit`, `ark_scene_profile` | `inspect_image` |
| `ark_start_job`, `ark_start_pipeline` | removed; HTTP auto-defers automatically |
| `ark_capture_screen` | removed (use your host's screenshot tool) |

`ark_upload_image`, `ark_recent_uploads`, `ark_show_image` and `ark_job_status` keep their
names. `refined_prompt` became `prompt` (the exact prompt sent to Seedream). `image` arguments
became the `images` list (a comma-separated string is still accepted). `mask`/`scene_profile`
were removed; put the information in `prompt`, and use `region` for boxes. A tool-level error
inside a job now yields job `status: "error"` with `result` still present.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `ARK_API_KEY` | *(required)* | Volcano Ark API key |
| `ARK_API_BASE` | `https://ark.cn-beijing.volces.com/api/v3` | Ark API base URL (proxies/tests) |
| `ARK_MODEL` | `doubao-seedream-5-5-261028` | Generation/editing model |
| `ARK_COORD_MODEL` | `doubao-seedream-5-0-pro-260628` | Model used for `region` edits |
| `ARK_VISION_MODEL` | `doubao-seed-2-1-pro-260915` | Vision model for `inspect_image` |
| `ARK_TIMEOUT` | `300` | Generation request timeout (s) |
| `ARK_MAX_REF_IMAGES` | `10` | Max references per generation call |
| `ARK_MAX_VISION_IMAGES` | `5` | Max images per `inspect_image` call |
| `ARK_API_CONCURRENCY` | `2` | Server-side concurrent Ark requests |
| `ARK_OUTPUT_DIR` | *(server cwd)* | Default directory for generated files |
| `ARK_INLINE_IMAGES` | `1` | Include image blocks in synchronous results (`0` to disable) |
| `ARK_TRANSPORT` | `stdio` | `stdio`, `http` (streamable HTTP) or `sse` |
| `ARK_HOST` / `ARK_PORT` | `127.0.0.1` / `8765` | HTTP bind address / port |
| `ARK_HTTP_PATH` | `/mcp` | Streamable-HTTP endpoint path |
| `ARK_MCP_TOKEN` | *(required for HTTP)* | Bearer token for tool calls |
| `ARK_UPLOAD_TOKEN` | falls back to `ARK_MCP_TOKEN` | Narrower token for `/upload` and `/recent` |
| `ARK_PUBLIC_BASE_URL` | derived from host/port | Public URL used in instructions |
| `ARK_INPUT_DIR` | temp dir | Where uploads are written |
| `ARK_MAX_UPLOAD_MB` | `25` | Max `/upload` body size |
| `ARK_ORIGIN_PROTECTION` | `0` | `1` enables FastMCP's Host/Origin guard |
| `ARK_JOB_POLL_MAX` | `25` | HTTP job poll cap (seconds) |
| `ARK_UPLOAD_PROVIDER` | *(off)* | `aliyun`, `cloudinary` or `smms` |
| `ARK_CLOUDINARY_PRESET` / `ARK_CLOUDINARY_CLOUD` | — | Cloudinary unsigned upload preset / cloud |
| `ARK_SMMS_TOKEN` | — | SM.MS v2 token |
| `ARK_OSS_ACCESS_KEY_ID` / `ARK_OSS_ACCESS_KEY_SECRET` | — | Aliyun RAM credentials |
| `ARK_OSS_BUCKET` / `ARK_OSS_ENDPOINT` | — | OSS bucket and endpoint |
| `ARK_OSS_PREFIX` / `ARK_OSS_URL_TTL` | `ark/` / `604800` | OSS key prefix / signed URL lifetime (s) |

### Optional image hosting (Chatbox / phone)

Set `ARK_UPLOAD_PROVIDER` to upload every generated image and receive `share_urls` plus
`markdown` lines. Local files are still saved. Upload failures are reported in `notes` and
never fail generation.

- **`aliyun`** — Alibaba Cloud OSS with a **private** bucket. Every returned URL is signed and
  expires after `ARK_OSS_URL_TTL` (7 days by default). Keep the bucket private and use a RAM
  sub-account limited to that bucket.
- **`cloudinary`** — unsigned upload preset. Assets are public by default; not suitable for
  private images.
- **`smms`** — SM.MS v2 with `ARK_SMMS_TOKEN`.

## Chatbox / remote setup (HTTP transport)

For clients that cannot spawn a local process (Chatbox on a phone, a browser, another
machine), serve the tools over **streamable HTTP**:

```bash
ARK_API_KEY=ark-... \
ARK_TRANSPORT=http ARK_HOST=0.0.0.0 ARK_PORT=8765 \
ARK_MCP_TOKEN=$(openssl rand -hex 24) \
python server.py
```

The Chatbox flow was verified end-to-end with both the modern `2026-07-28` protocol and the
legacy handshake: streamable HTTP, query-token auth, the upload page, auto-deferred jobs and
job polling all work. Legacy clients negotiate an older revision automatically.

Requests must carry the token as `Authorization: Bearer <token>` or `?token=<token>`. The query
form exists because some phone clients (Chatbox's remote-MCP UI) only offer a URL field.
Anything else gets `401`. The server **refuses to start** in HTTP mode without a token.

Client side: choose remote/streamable-HTTP transport, set the URL to
`https://<your-host>/mcp`, and add `Authorization: Bearer <token>` when a header field is
available (Chatbox's mobile app has one). URL-only clients can use
`https://<your-host>/mcp?token=<token>`; query tokens can leak into proxy logs, so keep the URL
private and always use HTTPS.

Two differences from stdio:

- **Inputs must be reachable by the server** (public URLs or uploads), not the phone's local
  paths. Output files land on the server's disk; configure image hosting so the phone can
  display them.
- **Slow calls are deferred automatically** for `generate_image` and `inspect_image`.

### Long calls and jobs

Chatbox/phone clients cut a silent HTTP request after roughly 40 s (a free Cloudflare tunnel
also cuts a silent proxy request at ~100 s). Over HTTP the two slow tools therefore return a
job handle in milliseconds:

```text
generate_image(...) -> {"ok": true, "job_id": "b3d01b45201c4f4e", "status": "running", "tool": "generate_image", "hint": "..."}

ark_job_status(job_id="b3d01b45201c4f4e", wait_seconds=25)
  -> {"ok": true, "status": "running", "elapsed": 26.0, "hint": "..."}         # repeat
  -> {"ok": true, "status": "ok", "result": {"ok": true, "files": [...], "markdown": [...]}}
  -> {"ok": true, "status": "error", "error": "...", "result": {...}}
```

`wait_seconds` defaults to 25 s and is capped at 25 s over HTTP (60 s over stdio/background use).
Finished jobs are kept for an hour (at most 32). Job state is in-process: run one server worker
(the intended one-machine setup). There is no `ark_start_job`/`ark_start_pipeline` anymore — a
complex flow is just several tool calls, and verification is one `inspect_image` call.
Put every sub-question into that one vision call: vision calls take 30–70 s, so a follow-up
question is expensive. (The server instructions and tool descriptions say this too; the model
should not need a separate system prompt.)

### Images that only exist on the client

0. **Browser upload page (best for phones)** — open
   `https://your-host/upload?token=<ARK_UPLOAD_TOKEN>` in the phone's browser and pick the
   photo. The page posts it directly (no base64 in the conversation), shows the resulting
   opaque ref (e.g. `upload:input_ab12.jpg`) with a copy button and lists recent uploads. Then
   call `ark_recent_uploads()` and pass `files[0].ref` inside the `images` list. Refs are
   server-side handles, not filesystem paths; they work only with `ark_*` tools (do not try to
   open/copy them with workspace/file tools). This is the flow the server instructions suggest
   first.

   **Install it as an app (Android) to skip the browser entirely:** the page is a PWA. In
   Chrome, open it once, then menu → *Install app* / *Add to Home screen*. After that, the
   Android share sheet lists **上传图片**: from the gallery pick a photo → Share → 上传图片 —
   the photo is posted to `POST /share`, saved in the input directory, and the page opens on
   「已收到分享的图片 ✓」. Go back to Chatbox and say 「用刚上传的图」; the model calls
   `ark_recent_uploads()` and picks `files[0].ref` itself — nothing to copy or paste.

   The PWA routes are `/manifest.webmanifest`, `/icon-192.png`, `/icon-512.png`, `/sw.js`
   and `/share` (multipart). They all accept `ARK_UPLOAD_TOKEN`, never the MCP endpoint.
   Share targets are a Chrome-on-Android feature (not iOS Safari).

   **Native Android upload app (optional):** `android/` is a small upload-only app called
   **Ark 上传**. It has no dependency on Chatbox or MCP: configure the server URL and
   `ARK_UPLOAD_TOKEN` (the upload page on Android shows a link that pre-fills both via the
   `arkupload://setup` deep link), then either pick images in the app or share them from the
   gallery through the Android share sheet. It uploads with `POST /upload`, retries transient
   failures and shows the result. Build it with `gradle -p android :app:assembleRelease`; the
   **Android APK** workflow builds a release-signed APK (stable signing key from repository
   secrets) and uploads it as an artifact, so later builds install over the old app.
1. **A public http(s) URL** — pass it straight in `images`.
2. **`ark_upload_image(data=<base64>)`** — carries bytes over the MCP connection; use
   `upload_id`/`index`/`total` chunks when one call cannot hold the payload. Slices may arrive
   out of order.
3. **`POST /upload`** — for callers with shell + internet access:

   ```bash
   curl -sS -X POST 'https://your-host/upload' \
        -H 'Authorization: Bearer <ARK_UPLOAD_TOKEN>' \
        --data-binary @photo.jpg
   # -> {"ok":true,"ref":"upload:input_ab12.jpg","bytes":363258,"filename":"input_ab12.jpg",...}
   ```

   The response returns an opaque `ref` (no server path). Use the ref in `images` of
   `generate_image`/`inspect_image`, or list recent refs with `ark_recent_uploads`.

   The body must decode as JPEG/PNG/WebP/GIF/BMP; the extension comes from the detected
   format. `ARK_UPLOAD_TOKEN` authorizes only the upload surface (`/upload`,
   `/recent`, `/share` and the PWA assets), never tool calls.
4. **`data:` / `b64:` payload** — inline in a tool argument; only sensible below ~100 KB.

Relative paths are rejected with a message listing these options.

### Showing images in the chat

Many clients (Chatbox included) do not render native `image` content blocks. Use the hosting
path: when `ARK_UPLOAD_PROVIDER` is configured, every generation result carries `markdown`
lines such as `![image](https://...)`; repeat them in your reply and any Markdown UI renders
the picture. `ark_show_image` still works for upload refs, local files that were not generated
here, or http(s) URLs (it re-encodes to 1024 px and uploads a copy). The returned URL is for
Markdown display only — it is not a workspace file and should not be fetched/copied by
workspace tools. There is no base64 block mode anymore; Chatbox truncated it, and native-image
hosts already get generated images inline.

### Cloudflare Tunnel (worked example)

Prerequisites: a domain whose nameservers point at Cloudflare, and `cloudflared`.

```bash
cloudflared tunnel login
cloudflared tunnel create ark-image
cloudflared tunnel route dns ark-image mcp.example.com
```

`~/.cloudflared/config.yml`:

```yaml
tunnel: <tunnel-id-from-create>
credentials-file: /path/to/<tunnel-id>.json
ingress:
  - hostname: mcp.example.com
    service: http://127.0.0.1:8765
  - service: http_status:404
```

```bash
cloudflared tunnel run ark-image
```

`run-public.bat` (Windows) loads `.env.http`, starts the Python server, then runs the tunnel;
machine-specific paths (`CLOUDFLARED_BIN`, `TUNNEL_CONFIG`, `TUNNEL_NAME`) live in the
gitignored `.env.http`. The tunnel is an outbound connection from your machine.

Both `run-public.bat` and the provided desktop launcher start cloudflared with
`--protocol http2`. The default QUIC transport stalled multi-megabyte uploads on some
networks and hit Cloudflare's ~100 s request timeout (the phone app then reports
"Software caused connection abort"); http2 completed the same 8 MB test upload reliably.

## Security notes

- Use HTTPS in front of HTTP mode. A query token (`?token=`) is supported for Chatbox but is
  easier to leak; header auth is preferable where possible.
- Use a separate `ARK_UPLOAD_TOKEN` so a remote model can be told the upload credential
  without receiving the main tool-call token.
- The server fetches images from URLs for `inspect_image` (Ark fetches them for generation).
  Only expose the server to people you trust with its token; it can be used to spend Ark
  credits and read arbitrary local image paths/URLs the process can reach.
- `ARK_ORIGIN_PROTECTION` defaults to `0` so reverse proxies/tunnels can forward Host headers;
  set it to `1` when you are not behind a proxy that needs that flexibility.
- Screen capture was removed in 0.11.

## Development

```bash
uv run pytest          # offline unit tests (no API calls)
uv build               # build sdist/wheel (console script ark-image-mcp)
```

Run an end-to-end check against the real API (requires `ARK_API_KEY`):

```bash
uv run python -c "from ark_image_mcp.server import generate_image_core; print(generate_image_core('a red apple'))"
```

The main modules live under `ark_image_mcp/`: `server.py` (FastMCP tools + entry point),
`ark_api.py`, `media.py`, `uploads.py`, `upload_web.py`, `hosting.py`, `jobs.py`,
`http_auth.py` and `config.py`. The root `server.py` and `uploader.py` are compatibility
shims.

## License

[GPL-3.0](LICENSE)
