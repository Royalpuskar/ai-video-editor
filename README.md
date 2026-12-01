# Frameforge (ai-video-editor)

A local-first video trimming app with a small Python server and FFmpeg export. Import a video, preview it, set in/out points, and render an MP4 trim. Media files stay on your machine.

## Run locally

Requirements: Python 3.10+ and FFmpeg with the `ffprobe` companion on your PATH.

1. Clone this repository.
2. Start the server with `python3 server.py`.
3. Open `http://127.0.0.1:4173` in your browser.
4. Import a supported video (MP4, MOV, MKV, WebM, AVI, or M4V), set the trim range, then choose **Export MP4**.

The server binds to localhost by default and stores uploads in `.frameforge-data/`. Set `FRAMEFORGE_DATA_DIR` to change the storage directory. Configure `FRAMEFORGE_MAX_UPLOAD_MB` to adjust the upload limit.

## AI edit planner

The optional planner uses an OpenAI-compatible `/chat/completions` API. Copy `.env.example` values into your shell environment, then restart the server:

```sh
export AI_BASE_URL="https://your-provider.example/v1"
export AI_API_KEY="your-key"
export AI_MODEL="your-model"
export AI_MAX_OUTPUT_TOKENS=2048
python3 server.py
```

The provider API key stays on the server and is never sent to the browser. Set `AI_MAX_OUTPUT_TOKENS` to cap each request (maximum supported cap: 16,384). Provider plans, model limits, and billing control actual token availability; the software does not provide or promise billions of tokens or unlimited use.

## Current scope

This is a working single-clip editor prototype. It does not yet support multi-track timelines, caption burning, project persistence, or AI-driven video changes. The AI endpoint drafts plans only. Keep the server on localhost unless you add authentication and secure deployment controls.
