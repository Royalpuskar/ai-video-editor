#!/usr/bin/env python3
"""Local Frameforge server. Binds to localhost and shells out to FFmpeg safely."""
from __future__ import annotations

from email.parser import BytesParser
from email.policy import default as email_policy
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("FRAMEFORGE_DATA_DIR", ROOT / ".frameforge-data"))
MAX_UPLOAD = int(os.environ.get("FRAMEFORGE_MAX_UPLOAD_MB", "750")) * 1024 * 1024
MAX_AI_TOKENS = min(max(int(os.environ.get("AI_MAX_OUTPUT_TOKENS", "2048")), 1), 16384)
ALLOWED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
VIDEO_ID = re.compile(r"^[0-9a-f]{32}$")


def json_bytes(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "Frameforge/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        print("%s - %s" % (self.address_string(), fmt % args))

    def send_json(self, status: int, value: object) -> None:
        body = json_bytes(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self, limit: int = 32_000) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > limit:
            raise ValueError("Request is too large.")
        raw = self.rfile.read(length)
        value = json.loads(raw or b"{}")
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object.")
        return value

    def do_GET(self) -> None:
        if self.path == "/":
            return self.serve_static(ROOT / "index.html")
        if self.path == "/api/health":
            return self.send_json(200, {
                "ok": True,
                "ffmpeg": shutil.which("ffmpeg") is not None,
                "aiConfigured": bool(os.environ.get("AI_API_KEY") and os.environ.get("AI_BASE_URL") and os.environ.get("AI_MODEL")),
                "maxAiOutputTokens": MAX_AI_TOKENS,
            })
        match = re.fullmatch(r"/api/videos/([0-9a-f]{32})/media", self.path)
        if match:
            return self.serve_media(match.group(1))
        return self.send_json(404, {"error": "Not found."})

    def serve_static(self, path: Path) -> None:
        try:
            data = path.read_bytes()
        except OSError:
            self.send_json(404, {"error": "App file not found."})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def video_source(self, video_id: str) -> Path | None:
        if not VIDEO_ID.fullmatch(video_id):
            return None
        matches = list((DATA / video_id).glob("source.*"))
        return matches[0] if len(matches) == 1 and matches[0].is_file() else None

    def serve_media(self, video_id: str) -> None:
        path = self.video_source(video_id)
        if path is None:
            return self.send_json(404, {"error": "Video not found."})
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        header = self.headers.get("Range")
        if header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
            if not match or (not match.group(1) and not match.group(2)):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            if match.group(1):
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else size - 1
            else:
                suffix = int(match.group(2))
                start, end = max(0, size - suffix), size - 1
            if start >= size or start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            end = min(end, size - 1)
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        with path.open("rb") as source:
            source.seek(start)
            remaining = length
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_POST(self) -> None:
        if self.path == "/api/upload":
            return self.upload()
        if self.path == "/api/export":
            return self.export_trim()
        if self.path == "/api/ai/plan":
            return self.ai_plan()
        return self.send_json(404, {"error": "Not found."})

    def upload(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_UPLOAD + 2_000_000:
                return self.send_json(413, {"error": f"Upload must be under {MAX_UPLOAD // (1024 * 1024)} MB."})
            raw = self.rfile.read(length)
            boundary_message = (
                b"Content-Type: " + self.headers.get("Content-Type", "").encode("ascii", "replace")
                + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw
            )
            form = BytesParser(policy=email_policy).parsebytes(boundary_message)
            item = next((part for part in form.iter_parts()
                         if part.get_content_disposition() == "form-data"
                         and part.get_param("name", header="content-disposition") == "video"), None)
            if item is None or not item.get_filename():
                return self.send_json(400, {"error": "Choose a video file."})
            filename = Path(item.get_filename()).name
            ext = Path(filename).suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                return self.send_json(415, {"error": "Use MP4, MOV, MKV, WebM, AVI, or M4V."})
            video_id = uuid.uuid4().hex
            folder = DATA / video_id
            folder.mkdir(parents=True, exist_ok=False)
            source = folder / ("source" + ext)
            media = item.get_payload(decode=True) or b""
            written = len(media)
            if written == 0 or written > MAX_UPLOAD:
                shutil.rmtree(folder, ignore_errors=True)
                return self.send_json(413, {"error": "Video is empty or exceeds the upload limit."})
            source.write_bytes(media)
            duration = None
            probe = shutil.which("ffprobe")
            if probe:
                try:
                    result = subprocess.run(
                        [probe, "-v", "error", "-show_entries", "format=duration",
                         "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
                        capture_output=True, text=True, timeout=30, check=True,
                    )
                    duration = float(result.stdout.strip())
                except (subprocess.SubprocessError, ValueError):
                    duration = None
            return self.send_json(201, {
                "id": video_id, "name": filename, "bytes": written, "duration": duration,
                "mediaUrl": f"/api/videos/{video_id}/media",
            })
        except (KeyError, ValueError, OSError) as exc:
            return self.send_json(400, {"error": str(exc) or "Could not read this upload."})

    def export_trim(self) -> None:
        try:
            payload = self.read_json()
            video_id = str(payload.get("videoId", ""))
            if not VIDEO_ID.fullmatch(video_id):
                return self.send_json(400, {"error": "Invalid video ID."})
            source = self.video_source(video_id)
            if source is None:
                return self.send_json(404, {"error": "Video not found."})
            start, end = float(payload.get("start", 0)), float(payload.get("end", 0))
            if start < 0 or end <= start or end - start > 60 * 60 * 8:
                return self.send_json(400, {"error": "Choose a valid trim range."})
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                return self.send_json(503, {"error": "FFmpeg is required for export. Install FFmpeg and restart Frameforge."})
            fd, output_name = tempfile.mkstemp(suffix=".mp4", prefix="frameforge-")
            os.close(fd)
            try:
                result = subprocess.run(
                    [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
                     "-i", str(source), "-t", f"{end-start:.3f}", "-map", "0:v:0", "-map", "0:a?",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac",
                     "-movflags", "+faststart", output_name],
                    capture_output=True, text=True, timeout=60 * 60, check=False,
                )
                if result.returncode != 0:
                    raise RuntimeError(result.stderr[-1200:] or "FFmpeg could not export this video.")
                size = os.path.getsize(output_name)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", 'attachment; filename="frameforge-export.mp4"')
                self.end_headers()
                with open(output_name, "rb") as exported:
                    shutil.copyfileobj(exported, self.wfile, 1024 * 1024)
            finally:
                try:
                    os.unlink(output_name)
                except OSError:
                    pass
        except (ValueError, json.JSONDecodeError) as exc:
            self.send_json(400, {"error": str(exc) or "Invalid export request."})
        except subprocess.TimeoutExpired:
            self.send_json(504, {"error": "Export timed out. Try a shorter clip."})
        except (OSError, RuntimeError) as exc:
            self.send_json(500, {"error": str(exc)})

    def ai_plan(self) -> None:
        config = [os.environ.get(key) for key in ("AI_API_KEY", "AI_BASE_URL", "AI_MODEL")]
        if not all(config):
            return self.send_json(503, {"error": "Configure AI_API_KEY, AI_BASE_URL, and AI_MODEL on the local server first."})
        try:
            payload = self.read_json(24_000)
            prompt = str(payload.get("prompt", "")).strip()
            if not prompt or len(prompt) > 12_000:
                return self.send_json(400, {"error": "Prompt must be 1 to 12,000 characters."})
            wanted = int(payload.get("maxTokens", MAX_AI_TOKENS))
            limit = min(max(wanted, 1), MAX_AI_TOKENS)
            base = config[1].rstrip("/")
            url = base if base.endswith("/chat/completions") else base + "/chat/completions"
            body = json_bytes({
                "model": config[2],
                "messages": [{"role": "system", "content": "You are a concise video editing assistant. Suggest practical edits and never claim to have changed a video."},
                             {"role": "user", "content": prompt}],
                "max_tokens": limit,
            })
            request = Request(url, data=body, headers={
                "Authorization": "Bearer " + config[0],
                "Content-Type": "application/json",
            }, method="POST")
            try:
                with urlopen(request, timeout=90) as response:
                    result = json.loads(response.read(2_000_000))
            except HTTPError as exc:
                message = exc.read(2000).decode("utf-8", "replace")
                return self.send_json(exc.code if 400 <= exc.code < 500 else 502, {"error": f"Provider error: {message}"})
            text = result.get("choices", [{}])[0].get("message", {}).get("content", "")
            return self.send_json(200, {"text": text, "model": result.get("model", config[2]), "maxTokens": limit})
        except (ValueError, json.JSONDecodeError) as exc:
            self.send_json(400, {"error": str(exc) or "Invalid AI request."})
        except (URLError, TimeoutError) as exc:
            self.send_json(502, {"error": f"Could not reach AI provider: {exc}"})


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    host = os.environ.get("FRAMEFORGE_HOST", "127.0.0.1")
    port = int(os.environ.get("FRAMEFORGE_PORT", "4173"))
    print(f"Frameforge running at http://{host}:{port}")
    if not shutil.which("ffmpeg"):
        print("Warning: FFmpeg is not installed. Preview works, but export is disabled.")
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
