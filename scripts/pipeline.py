import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
QUEUE_DIR = ROOT / "data" / "queue"
ITEMS_DIR = ROOT / "data" / "items"
DOWNLOADS_DIR = ROOT / "downloads"
PROCESSED_DIR = ROOT / "processed"
OUTPUT_DIR = ROOT / "output"
WHISPER_MODEL = ROOT / "models" / "ggml-large-v3-turbo-q5_0.bin"
EXTRACTION_SCHEMA = ROOT / "schemas" / "extraction.schema.json"
CATEGORIES_PATH = ROOT / "data" / "categories.json"
DEFAULT_AI_BACKEND = "opencode"
DEFAULT_OPENCODE_MODEL = "opencode-go/qwen3.6-plus"
DEFAULT_CATEGORY_MODEL = "opencode-go/deepseek-v4-flash"
DEFAULT_AI_TIMEOUT = 300
CATEGORY_REFINEMENT_ATTEMPTS = 2
BROAD_CATEGORIES = [
    "Music",
    "TV Shows",
    "Movies",
    "Anime",
    "Books",
    "Articles",
    "YouTube",
    "Podcasts",
    "Apps",
    "Tools",
    "Products",
    "Places",
    "Food & Drink",
    "Fashion",
    "Health & Fitness",
    "Habits",
    "Accounts",
    "Mixed Media",
    "No Clear Recommendation",
    "Other",
]

POST_RE = re.compile(r"instagram\.com/(p|reel)/([^/?#]+)/?")
VIDEO_EXTENSIONS = [".mp4", ".mkv", ".webm", ".mov"]
IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".webp"]

LOG_LABELS = {
    "ai_extraction.done": "AI extraction finished",
    "ai_extraction.start": "AI extraction started",
    "audio.done": "Audio extraction finished",
    "audio.skip": "Audio already exists",
    "audio.start": "Audio extraction started",
    "category_refinement.done": "Category refinement finished",
    "category_refinement.fallback": "Category refinement fallback",
    "category_refinement.retry": "Category refinement retrying",
    "category_refinement.start": "Category refinement started",
    "checkpoint": "Checkpoint saved",
    "cleanup.delete_video": "Deleting downloaded video",
    "cmd": "Running command",
    "download.done": "Download finished",
    "download.skip": "Download already exists",
    "download.start": "Download started",
    "download.thumbnail": "Image post thumbnail selected",
    "frames.done": "Frame sheets finished",
    "frames.skip": "Frame sheets already exist",
    "frames.start": "Frame sheets started",
    "import.done": "Import finished",
    "import.start": "Import started",
    "index.rebuild": "Recommendation index rebuilt",
    "item.done": "Item finished",
    "item.failed": "Item failed",
    "item.interrupted": "Item interrupted",
    "item.start": "Item started",
    "media.done": "Media extraction finished",
    "media.start": "Media extraction started",
    "output.write": "Output written",
    "recommendations.done": "Recommendation extraction finished",
    "recommendations.start": "Recommendation extraction started",
    "refresh.done": "Refresh finished",
    "refresh.item": "Refreshing item",
    "refresh.skip": "Refresh skipped item",
    "refresh.start": "Refresh started",
    "resume": "Resuming item",
    "run.done": "Pipeline finished",
    "run.start": "Pipeline started",
    "transcript.done": "Transcription finished",
    "transcript.skip": "Transcript already exists",
    "transcript.start": "Transcription started",
}

LOG_COLORS = {
    "blue": "\033[34m",
    "cyan": "\033[36m",
    "dim": "\033[2m",
    "green": "\033[32m",
    "red": "\033[31m",
    "yellow": "\033[33m",
    "reset": "\033[0m",
}


def run(cmd, cwd=ROOT):
    log("cmd", " ".join(str(part) for part in cmd))
    try:
        subprocess.run(cmd, cwd=cwd, check=True, text=True, capture_output=True)
    except subprocess.CalledProcessError as exc:
        stderr_tail = text_tail(exc.stderr)
        detail = f"Command exited with status {exc.returncode}"
        if stderr_tail:
            detail += f"; stderr tail: {stderr_tail}"
        raise RuntimeError(detail) from exc


def read_json(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text())


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def now_iso():
    return datetime.now(UTC).isoformat()


def log_timestamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log_color(event):
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return "", ""
    if event.endswith(".done") or event == "item.done":
        return LOG_COLORS["green"], LOG_COLORS["reset"]
    if event.endswith(".start") or event in {"item.start", "run.start"}:
        return LOG_COLORS["cyan"], LOG_COLORS["reset"]
    if event.endswith(".skip") or event == "resume":
        return LOG_COLORS["yellow"], LOG_COLORS["reset"]
    if event.endswith(".failed") or event.endswith(".interrupted"):
        return LOG_COLORS["red"], LOG_COLORS["reset"]
    if event == "cmd":
        return LOG_COLORS["dim"], LOG_COLORS["reset"]
    return LOG_COLORS["blue"], LOG_COLORS["reset"]


def log(event, message=None, item_id=None):
    color, reset = log_color(event)
    prefix = f"{log_timestamp()} | {LOG_LABELS.get(event, event.replace('_', ' ').replace('.', ' ').title())}"
    if item_id:
        prefix += f" | {item_id}"
    line = f"{prefix} | {message}" if message else prefix
    print(f"{color}{line}{reset}", flush=True)


def empty_ai_usage():
    return {
        "cost": 0.0,
        "tokens": {
            "total": 0,
            "input": 0,
            "output": 0,
            "reasoning": 0,
            "cache": {
                "read": 0,
                "write": 0,
            },
        },
        "calls": [],
    }


def add_ai_usage(target, source):
    target["cost"] += float(source.get("cost") or 0)
    target_tokens = target["tokens"]
    source_tokens = source.get("tokens") or {}
    for key in ["total", "input", "output", "reasoning"]:
        target_tokens[key] += int(source_tokens.get(key) or 0)
    source_cache = source_tokens.get("cache") or {}
    target_tokens["cache"]["read"] += int(source_cache.get("read") or 0)
    target_tokens["cache"]["write"] += int(source_cache.get("write") or 0)


def finalize_ai_usage(usage):
    usage["cost"] = round(usage["cost"], 8)
    return usage


def checkpoint(path, item, status, **extra):
    item["status"] = status
    item["updated_at"] = now_iso()
    history = item.setdefault("checkpoints", [])
    history.append({"status": status, "at": item["updated_at"], **extra})
    item.update(extra)
    write_json(path, item)
    log("checkpoint", status, item.get("id"))


def text_tail(value, limit=2000):
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    value = str(value).strip()
    return value[-limit:]


def slug_for_url(url):
    match = POST_RE.search(url)
    if match:
        return f"{match.group(1)}_{match.group(2)}"
    digest = hashlib.sha1(url.encode()).hexdigest()[:12]
    return f"url_{digest}"


def ensure_tools():
    missing = [tool for tool in ["yt-dlp", "ffmpeg", "whisper-cli"] if not shutil.which(tool)]
    if missing:
        raise SystemExit(f"Missing required tools: {', '.join(missing)}")
    if not WHISPER_MODEL.exists():
        raise SystemExit(f"Missing Whisper model: {WHISPER_MODEL}")
    if not EXTRACTION_SCHEMA.exists():
        raise SystemExit(f"Missing extraction schema: {EXTRACTION_SCHEMA}")


def ensure_ai_tool(backend):
    if backend == "opencode":
        if not shutil.which("opencode"):
            raise SystemExit("Missing required tool for AI extraction: opencode")
    else:
        raise SystemExit(f"Unsupported AI backend: {backend}")


def iter_input_rows(path):
    rows = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))

    out = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"Expected JSONL object in {path}: {row}")
        url = row.get("url")
        if not url:
            continue
        out.append({**row, "url": url})
    return out


def import_queue(args):
    log("import.start", f"Reading queue from {args.file}")
    QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    ITEMS_DIR.mkdir(parents=True, exist_ok=True)
    rows = iter_input_rows(Path(args.file))
    imported = 0
    for row in rows:
        slug = slug_for_url(row["url"])
        item_path = ITEMS_DIR / f"{slug}.json"
        item = read_json(item_path, default={})
        if item.get("status") == "done" and not args.force:
            continue
        status = "queued" if args.force and item.get("status") == "done" else item.get("status", "queued")
        item.update(
            {
                "id": slug,
                "url": row["url"],
                "source": row.get("source"),
                "discovered_at": row.get("discovered_at") or now_iso(),
                "collector": {k: v for k, v in row.items() if k not in {"url", "source", "discovered_at"}},
                "status": status,
            }
        )
        write_json(item_path, item)
        imported += 1
    log("import.done", f"Imported {imported} item(s) into {ITEMS_DIR}")


def upsert_item_from_url(url, *, source=None, force=False, collector=None):
    ITEMS_DIR.mkdir(parents=True, exist_ok=True)
    slug = slug_for_url(url)
    item_path = ITEMS_DIR / f"{slug}.json"
    item = read_json(item_path, default={})
    status = "queued" if force or item.get("status") != "done" else item.get("status", "queued")
    item.update(
        {
            "id": slug,
            "url": url,
            "source": source,
            "discovered_at": item.get("discovered_at") or now_iso(),
            "collector": collector or item.get("collector") or {},
            "status": status,
        }
    )
    write_json(item_path, item)
    return item_path, item


def queued_items():
    ITEMS_DIR.mkdir(parents=True, exist_ok=True)
    for path in sorted(ITEMS_DIR.glob("*.json")):
        item = read_json(path, default={})
        if item.get("status") != "done":
            yield path, item


def media_path_for(item_id):
    base = DOWNLOADS_DIR / item_id / item_id
    for ext in [*VIDEO_EXTENSIONS, *IMAGE_EXTENSIONS]:
        path = base.with_suffix(ext)
        if path.exists():
            return path
    matches = []
    for pattern in [*(f"*{ext}" for ext in VIDEO_EXTENSIONS), *(f"*{ext}" for ext in IMAGE_EXTENSIONS)]:
        matches.extend((DOWNLOADS_DIR / item_id).glob(f"{item_id}.{pattern}"))
    return matches[0] if matches else base.with_suffix(".mp4")


def is_image_media(media):
    return media.suffix.lower() in IMAGE_EXTENSIONS


def is_video_media(media):
    return media.suffix.lower() in VIDEO_EXTENSIONS


def best_thumbnail(info):
    thumbnails = info.get("thumbnails") or []
    candidates = [thumb for thumb in thumbnails if isinstance(thumb, dict) and thumb.get("url")]
    if candidates:
        return max(candidates, key=lambda thumb: int(thumb.get("width") or 0) * int(thumb.get("height") or 0))
    url = info.get("thumbnail")
    return {"url": url} if url else None


def thumbnail_extension(url):
    path = urlparse(url).path.lower()
    for ext in IMAGE_EXTENSIONS:
        if path.endswith(ext):
            return ext
    return ".jpg"


def download_image_url(item, url):
    ext = thumbnail_extension(url)
    out = DOWNLOADS_DIR / item["id"] / f"{item['id']}{ext}"
    if out.exists():
        log("download.thumbnail", f"Using existing image {out.relative_to(ROOT)}", item["id"])
        return out
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-headers",
        "User-Agent: Mozilla/5.0\r\n",
        "-i",
        url,
        "-frames:v",
        "1",
        str(out),
    ]
    run(cmd)
    log("download.thumbnail", f"Saved image to {out.relative_to(ROOT)}", item["id"])
    return out


def download_thumbnail(item, info):
    thumbnail = best_thumbnail(info)
    if not thumbnail:
        return None
    return download_image_url(item, thumbnail["url"])


def image_candidates_from_instagram_data(data):
    found = []

    def visit(value):
        if isinstance(value, dict):
            candidates = value.get("image_versions2", {}).get("candidates", [])
            if isinstance(candidates, list):
                found.extend(
                    candidate for candidate in candidates if isinstance(candidate, dict) and candidate.get("url")
                )
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(data)
    return found


def download_image_from_page_dump(item):
    out_dir = DOWNLOADS_DIR / item["id"]
    before = set(out_dir.glob("*.dump"))
    cmd = [
        "yt-dlp",
        "--cookies-from-browser",
        "chrome",
        "--write-pages",
        "--skip-download",
        "--ignore-no-formats-error",
        "-o",
        f"{item['id']}.%(ext)s",
        item["url"],
    ]
    run(cmd, cwd=out_dir)
    dump_paths = sorted(set(out_dir.glob("*.dump")) - before or set(out_dir.glob("*.dump")))
    candidates = []
    for dump_path in dump_paths:
        data = read_json(dump_path, default=None)
        if data is not None:
            candidates.extend(image_candidates_from_instagram_data(data))
        dump_path.unlink(missing_ok=True)
    if not candidates:
        return None
    best = max(candidates, key=lambda candidate: int(candidate.get("width") or 0) * int(candidate.get("height") or 0))
    return download_image_url(item, best["url"])


def download_item(item):
    existing = media_path_for(item["id"])
    if existing.exists():
        log("download.skip", f"Using existing media at {existing.relative_to(ROOT)}", item["id"])
        return existing
    log("download.start", item["url"], item["id"])
    out_dir = DOWNLOADS_DIR / item["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(out_dir / f"{item['id']}.%(ext)s")
    cmd = [
        "yt-dlp",
        "--cookies-from-browser",
        "chrome",
        "--write-info-json",
        "--ignore-no-formats-error",
        "--no-playlist",
        "-o",
        output_template,
        item["url"],
    ]
    info_path = out_dir / f"{item['id']}.info.json"
    try:
        run(cmd)
    except subprocess.CalledProcessError:
        if not info_path.exists():
            raise
        log("download.thumbnail", "yt-dlp found no video formats; falling back to image metadata", item["id"])
    media = media_path_for(item["id"])
    if not media.exists():
        info = read_json(info_path, default={}) or {}
        media = download_thumbnail(item, info)
    if not media:
        media = download_image_from_page_dump(item)
    if not media:
        raise RuntimeError(f"Download did not produce video or image media for {item['id']}")
    log("download.done", f"Saved media to {media.relative_to(ROOT)}", item["id"])
    return media


def delete_video_file(media):
    if not is_video_media(media):
        return
    if media.exists():
        log("cleanup.delete_video", f"Removing {media.relative_to(ROOT)}")
        media.unlink()
    # Keep yt-dlp metadata, but remove orphaned media fragments if any remain.
    for path in media.parent.glob(f"{media.stem}.f*.mp4"):
        path.unlink(missing_ok=True)
    for path in media.parent.glob(f"{media.stem}.f*.m4a"):
        path.unlink(missing_ok=True)


def extract_media(item_id, media):
    log("media.start", f"Processing {media.relative_to(ROOT)}", item_id)
    item_dir = PROCESSED_DIR / item_id
    audio_dir = item_dir / "audio"
    frames_dir = item_dir / "frames"
    transcript_dir = item_dir / "transcripts"
    audio_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    transcript_dir.mkdir(parents=True, exist_ok=True)

    if is_image_media(media):
        return extract_image_media(item_id, media, frames_dir, transcript_dir)
    if not is_video_media(media):
        raise RuntimeError(f"Unsupported media type for {item_id}: {media}")

    wav = audio_dir / f"{item_id}.wav"
    if not wav.exists():
        log("audio.start", f"Writing {wav.relative_to(ROOT)}", item_id)
        run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(media),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                str(wav),
            ]
        )
        log("audio.done", f"Wrote {wav.relative_to(ROOT)}", item_id)
    else:
        log("audio.skip", f"Using existing {wav.relative_to(ROOT)}", item_id)

    sheet_pattern = frames_dir / "sheet_%02d.jpg"
    if not list(frames_dir.glob("sheet_*.jpg")):
        log("frames.start", f"Writing {frames_dir.relative_to(ROOT)}/sheet_*.jpg", item_id)
        vf = "fps=1/3,scale=270:-1,tile=3x4"
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(media), "-vf", vf, str(sheet_pattern)])
        log("frames.done", f"Wrote frame sheets in {frames_dir.relative_to(ROOT)}", item_id)
    else:
        log("frames.skip", f"Using existing frame sheets in {frames_dir.relative_to(ROOT)}", item_id)

    transcript_base = transcript_dir / item_id
    txt = transcript_base.with_suffix(".txt")
    if not txt.exists():
        log("transcript.start", f"Writing {txt.relative_to(ROOT)}", item_id)
        run(
            [
                "whisper-cli",
                "-m",
                str(WHISPER_MODEL),
                "-l",
                "en",
                "-otxt",
                "-osrt",
                "-oj",
                "-np",
                "-of",
                str(transcript_base),
                str(wav),
            ]
        )
        log("transcript.done", f"Wrote {txt.relative_to(ROOT)}", item_id)
    else:
        log("transcript.skip", f"Using existing {txt.relative_to(ROOT)}", item_id)
    log("media.done", f"Artifacts are in {item_dir.relative_to(ROOT)}", item_id)
    return {
        "media_type": "video",
        "media": str(media.relative_to(ROOT)),
        "audio": str(wav.relative_to(ROOT)),
        "frames": str(frames_dir.relative_to(ROOT)),
        "transcript_txt": str(txt.relative_to(ROOT)),
        "transcript_srt": str(transcript_base.with_suffix(".srt").relative_to(ROOT)),
        "transcript_json": str(transcript_base.with_suffix(".json").relative_to(ROOT)),
    }


def extract_image_media(item_id, media, frames_dir, transcript_dir):
    sheet = frames_dir / "sheet_01.jpg"
    if not sheet.exists():
        log("frames.start", f"Writing {sheet.relative_to(ROOT)}", item_id)
        run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(media),
                "-frames:v",
                "1",
                str(sheet),
            ]
        )
        log("frames.done", f"Wrote image frame in {frames_dir.relative_to(ROOT)}", item_id)
    else:
        log("frames.skip", f"Using existing image frame in {frames_dir.relative_to(ROOT)}", item_id)

    transcript_base = transcript_dir / item_id
    txt = transcript_base.with_suffix(".txt")
    if not txt.exists():
        log("transcript.start", f"Writing empty transcript {txt.relative_to(ROOT)}", item_id)
        txt.write_text("")
        log("transcript.done", f"Wrote {txt.relative_to(ROOT)}", item_id)
    else:
        log("transcript.skip", f"Using existing {txt.relative_to(ROOT)}", item_id)

    log("media.done", f"Artifacts are in {(PROCESSED_DIR / item_id).relative_to(ROOT)}", item_id)
    return {
        "media_type": "image",
        "media": str(media.relative_to(ROOT)),
        "frames": str(frames_dir.relative_to(ROOT)),
        "transcript_txt": str(txt.relative_to(ROOT)),
    }


def read_categories():
    data = read_json(CATEGORIES_PATH, default={"categories": []})
    return data if isinstance(data, dict) else {"categories": []}


def normalize_category_label(category):
    normalized = " ".join((category or "").strip().replace("_", " ").split())
    if not normalized or normalized.lower() == "uncategorized":
        normalized = "No Clear Recommendation"
    for known in BROAD_CATEGORIES:
        if normalized.lower() == known.lower():
            return known
    return normalized


def write_category(category):
    normalized = normalize_category_label(category)
    data = read_categories()
    categories = data.setdefault("categories", [])
    if normalized not in categories:
        categories.append(normalized)
        categories.sort()
    write_json(CATEGORIES_PATH, data)
    return normalized


def fallback_category(ai):
    category = normalize_category_label(ai.get("category"))
    if category in BROAD_CATEGORIES:
        return category
    if not ai.get("recommendations"):
        return "No Clear Recommendation"
    return "Other"


def category_refinement_prompt(ai):
    rec_lines = []
    for rec in ai.get("recommendations", []):
        if not isinstance(rec, dict):
            continue
        name = rec.get("name", "")
        rec_type = rec.get("type", "")
        context = rec.get("context", "")
        rec_lines.append(f"- {name} | type: {rec_type} | context: {context}")
    recommendations = "\n".join(rec_lines) or "- none"
    categories = ", ".join(BROAD_CATEGORIES)
    return f"""
Map the extracted recommendation set to one broad UI category.

Rules:
- Return only JSON: {{"category":"<one category from the allowed list>"}}
- Use exactly one allowed category.
- Prefer broad categories over specific descriptions.
- Example: "Japanese City pop playlist" -> "Music".
- Use "Mixed Media" when the item intentionally recommends several different media types.
- Use "No Clear Recommendation" only when no concrete recommendation exists.

Allowed categories:
{categories}

Extractor category:
{ai.get("category", "")}

Summary:
{ai.get("summary", "")}

Recommendations:
{recommendations}
""".strip()


def run_opencode_json(cmd, prompt, result_path=None, timeout=DEFAULT_AI_TIMEOUT):
    try:
        completed = subprocess.run(
            cmd,
            cwd=ROOT,
            check=True,
            text=True,
            input=prompt,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stderr_tail = text_tail(exc.stderr)
        detail = f"opencode timed out after {timeout} seconds"
        if stderr_tail:
            detail += f"; stderr tail: {stderr_tail}"
        raise RuntimeError(detail) from exc
    except subprocess.CalledProcessError as exc:
        stderr_tail = text_tail(exc.stderr)
        detail = f"opencode exited with status {exc.returncode}"
        if stderr_tail:
            detail += f"; stderr tail: {stderr_tail}"
        raise RuntimeError(detail) from exc

    if result_path:
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(completed.stdout)

    text_chunks = []
    tool_content_chunks = []
    usage = empty_ai_usage()
    session_id = None
    events = []
    for line in completed.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        event = json.loads(line)
        events.append(event)
        session_id = event.get("sessionID") or session_id
        part = event.get("part") or {}
        if event.get("type") == "text" and part.get("text"):
            text_chunks.append(part["text"])
        if event.get("type") == "tool_use" and part.get("tool") == "write":
            state = part.get("state") or {}
            input_data = state.get("input") or {}
            content = input_data.get("content")
            if state.get("status") == "completed" and content:
                tool_content_chunks.append(content)
        if event.get("type") == "step_finish":
            session_id = event.get("sessionID") or part.get("sessionID") or session_id
            add_ai_usage(usage, {"cost": part.get("cost") or 0, "tokens": part.get("tokens") or {}})
    usage["session_id"] = session_id
    finalize_ai_usage(usage)
    usage.pop("calls", None)
    output_chunks = text_chunks or tool_content_chunks
    deduped_chunks = []
    for chunk in output_chunks:
        normalized = chunk.strip()
        if normalized and normalized not in deduped_chunks:
            deduped_chunks.append(normalized)
    return "\n".join(deduped_chunks), usage, events


def refine_category(ai, backend, model, timeout=DEFAULT_AI_TIMEOUT):
    if backend != "opencode":
        raise SystemExit(f"Unsupported category backend: {backend}")
    item_id = ai.get("id")
    prompt = category_refinement_prompt(ai)
    cmd = [
        "opencode",
        "run",
        "--model",
        model,
        "--format",
        "json",
        "--pure",
        "--title",
        f"category-{item_id or 'unknown'}",
        "--dir",
        str(ROOT),
    ]
    log("category_refinement.start", f"Using model {model}", item_id)
    usage = empty_ai_usage()
    last_error = None
    raw = None
    for attempt in range(1, CATEGORY_REFINEMENT_ATTEMPTS + 1):
        try:
            output, attempt_usage, _events = run_opencode_json(cmd, prompt, timeout=timeout)
            add_ai_usage(usage, attempt_usage)
            raw = extract_json_object(output)
            if not isinstance(raw, dict):
                raise ValueError(f"Category refinement returned non-object JSON: {raw}")
            break
        except Exception as exc:
            last_error = exc
            if attempt < CATEGORY_REFINEMENT_ATTEMPTS:
                log("category_refinement.retry", str(exc), item_id)

    finalize_ai_usage(usage)
    usage.pop("calls", None)
    if isinstance(raw, dict):
        category = normalize_category_label(raw.get("category"))
        source = "model"
    else:
        category = fallback_category(ai)
        source = "fallback"
        log("category_refinement.fallback", f"Using {category}; model error: {last_error}", item_id)
    if category not in BROAD_CATEGORIES:
        category = "Other"
    log("category_refinement.done", f"Selected category: {category}", item_id)
    return {
        "category": category,
        "raw_category": ai.get("category"),
        "model": model,
        "source": source,
        "error": str(last_error) if source == "fallback" and last_error else None,
        "usage": usage,
    }


def extraction_prompt(item, transcript):
    categories = read_categories().get("categories", [])
    category_hint = ", ".join(categories) if categories else "none yet"
    schema = EXTRACTION_SCHEMA.read_text()
    collector = item.get("collector") or {}
    collector_context = "\n".join(
        f"{label}: {value}"
        for label, value in [
            ("Instagram alt text", collector.get("alt")),
            ("Collector page text", collector.get("page_text")),
        ]
        if value
    )
    return f"""
You are extracting recommendations from an Instagram saved reel/post.

Use BOTH sources:
1. Transcript text below.
2. Attached frame contact sheets, if any. Read visible overlay text and covers from the images.
3. Instagram metadata below, if present. Treat alt text as helpful context, not as a complete source of truth.

Task:
- Extract every concrete recommendation given in the reel/post.
- A recommendation can be a show, movie, documentary, anime, book, album, song, product, place, tool,
  tip, habit, account, app, or any specific thing.
- Preserve exact names where possible.
- Use creator/author/artist/director only when visible or stated.
- Choose a concise free-form category for the item overall.
- Previously seen categories: {category_hint}
- Reuse a previous category if it fits. If it does not fit, create a new short category.
- Never use the category "uncategorized". If there is truly no recommendation, use "no clear recommendation".
- If transcript and frames disagree, include the uncertainty in review_notes and lower confidence.
- Do not invent names that are not supported by transcript or frames.
- Return only one JSON object, not markdown.
- The top-level object must include: category, summary, recommendations, needs_review, review_notes.
- Every recommendation must include: name, type, creator, context, evidence, confidence.
- confidence must be one of: high, medium, low.
- evidence must be one of: transcript, frames, both.
- Return JSON matching this schema:
{schema}

Instagram URL: {item.get("url")}
Item id: {item.get("id")}

Instagram metadata:
---
{collector_context or "[no metadata text]"}
---

Transcript:
---
{transcript.strip() or "[no transcript text]"}
---
""".strip()


def extract_json_object(text):
    stripped = text.strip()
    decoder = json.JSONDecoder()
    if stripped.startswith("{"):
        try:
            parsed, end = decoder.raw_decode(stripped)
            if not stripped[end:].strip():
                return parsed
        except json.JSONDecodeError:
            pass

    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", stripped, re.I)
    if fenced:
        fenced_text = fenced.group(1).strip()
        if fenced_text.startswith("{"):
            parsed, end = decoder.raw_decode(fenced_text)
            if not fenced_text[end:].strip():
                return parsed

    candidates = []
    for index, char in enumerate(stripped):
        if char != "{":
            continue
        try:
            parsed, end = decoder.raw_decode(stripped[index:])
        except json.JSONDecodeError:
            continue
        candidates.append((parsed, stripped[index + end :].strip()))

    last_error = None
    for parsed, trailing in candidates:
        if not trailing:
            return parsed
        if trailing.startswith("{") or trailing.startswith("["):
            last_error = f"extra JSON value after first object: {trailing[:80]}"
            continue
        return parsed
    if candidates:
        first, _trailing = candidates[0]
        return first
    if last_error:
        raise ValueError(f"JSON found but could not be parsed: {last_error}; output: {stripped[:500]}")
    raise ValueError(f"No JSON object found in AI output: {stripped[:500]}")


def validate_ai_result(raw):
    required = {"category", "summary", "recommendations", "needs_review", "review_notes"}
    if not isinstance(raw, dict):
        raise ValueError(f"AI extraction returned {type(raw).__name__}, expected object")
    missing = required - raw.keys()
    if missing:
        raise ValueError(f"AI extraction missing required keys: {', '.join(sorted(missing))}")
    if not isinstance(raw["recommendations"], list):
        raise ValueError("AI extraction field recommendations must be a list")
    if not isinstance(raw["needs_review"], bool):
        raise ValueError("AI extraction field needs_review must be a boolean")

    recommendation_keys = {"name", "type", "creator", "context", "evidence", "confidence"}
    for index, rec in enumerate(raw["recommendations"]):
        if not isinstance(rec, dict):
            raise ValueError(f"AI recommendation {index} must be an object")
        missing = recommendation_keys - rec.keys()
        if missing:
            raise ValueError(f"AI recommendation {index} missing required keys: {', '.join(sorted(missing))}")
        if rec["evidence"] not in {"transcript", "frames", "both"}:
            raise ValueError(f"AI recommendation {index} has invalid evidence: {rec['evidence']}")
        if rec["confidence"] not in {"high", "medium", "low"}:
            raise ValueError(f"AI recommendation {index} has invalid confidence: {rec['confidence']}")
    return raw


def run_opencode_extraction(item, artifacts, transcript, model, timeout=DEFAULT_AI_TIMEOUT):
    frames_dir = ROOT / artifacts["frames"]
    files = []
    for image in sorted(frames_dir.glob("sheet_*.jpg")):
        files.extend(["--file", str(image)])
    result_path = OUTPUT_DIR / "ai_raw" / f"{item['id']}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = extraction_prompt(item, transcript)
    cmd = [
        "opencode",
        "run",
        "--model",
        model,
        "--format",
        "json",
        "--pure",
        "--title",
        f"extract-{item['id']}",
        "--dir",
        str(ROOT),
        *files,
    ]
    log(
        "ai_extraction.start",
        f"Using model {model} with {len(files) // 2} frame sheet(s); timeout {timeout}s",
        item["id"],
    )
    output, usage, _events = run_opencode_json(cmd, prompt, result_path=result_path, timeout=timeout)
    ai = validate_ai_result(extract_json_object(output))
    ai["id"] = item["id"]
    message = (
        f"Found {len(ai.get('recommendations', []))} recommendation(s); "
        f"raw output saved to {result_path.relative_to(ROOT)}"
    )
    log(
        "ai_extraction.done",
        message,
        item["id"],
    )
    return ai, usage


def run_ai_extraction(item, artifacts, transcript, backend, model, timeout=DEFAULT_AI_TIMEOUT):
    if backend == "opencode":
        return run_opencode_extraction(item, artifacts, transcript, model, timeout=timeout)
    raise SystemExit(f"Unsupported AI backend: {backend}")


def extract_recommendations(item, artifacts, backend, model, category_model, timeout=DEFAULT_AI_TIMEOUT):
    log("recommendations.start", f"Using {backend}", item["id"])
    transcript_path = ROOT / artifacts["transcript_txt"]
    transcript = transcript_path.read_text() if transcript_path.exists() else ""
    text = " ".join(transcript.split())
    ai, extraction_usage = run_ai_extraction(item, artifacts, transcript, backend, model, timeout=timeout)
    refined_category = refine_category(ai, backend, category_model, timeout=timeout)
    ai["category"] = write_category(refined_category["category"])
    usage = empty_ai_usage()
    usage["calls"] = [
        {
            "stage": "extraction",
            "backend": backend,
            "model": model,
            **extraction_usage,
        },
        {
            "stage": "category_refinement",
            "backend": backend,
            "model": category_model,
            **refined_category["usage"],
        },
    ]
    add_ai_usage(usage, extraction_usage)
    add_ai_usage(usage, refined_category["usage"])
    finalize_ai_usage(usage)

    record = {
        "id": item["id"],
        "url": item["url"],
        "category": ai["category"],
        "category_source": {
            "category": refined_category["category"],
            "raw_category": refined_category.get("raw_category"),
            "model": refined_category.get("model"),
            "source": refined_category.get("source"),
            "error": refined_category.get("error"),
        },
        "summary": ai["summary"],
        "recommendations": ai["recommendations"],
        "needs_review": ai["needs_review"],
        "review_notes": ai["review_notes"],
        "artifacts": artifacts,
        "transcript_excerpt": text[:1200],
        "ai_usage": usage,
    }
    message = (
        f"Category: {record['category']}; "
        f"recommendations: {len(record['recommendations'])}; "
        f"needs review: {record['needs_review']}"
    )
    log("recommendations.done", message, item["id"])
    return record


def process_item(path, item):
    log("item.start", item.get("url"), item["id"])
    try:
        artifacts = item.get("artifacts")
        transcript_exists = bool(artifacts and (ROOT / artifacts.get("transcript_txt", "")).exists())
        if transcript_exists:
            log("resume", "Transcript exists, so download and media extraction will be skipped", item["id"])
            checkpoint(path, item, "media_extracted", artifacts=artifacts, resumed=True)
        else:
            checkpoint(path, item, "downloading")
            media = download_item(item)
            checkpoint(path, item, "downloaded", media=str(media.relative_to(ROOT)))

            checkpoint(path, item, "extracting_media")
            artifacts = extract_media(item["id"], media)
            checkpoint(path, item, "media_extracted", artifacts=artifacts)

            delete_video_file(media)
            checkpoint(path, item, "video_deleted", artifacts=artifacts)

        checkpoint(path, item, "extracting_recommendations")
        record = extract_recommendations(
            item,
            artifacts,
            item["ai_backend"],
            item["ai_model"],
            item["category_model"],
            timeout=item.get("ai_timeout", DEFAULT_AI_TIMEOUT),
        )
        write_json(OUTPUT_DIR / "items" / f"{item['id']}.json", record)
        log("output.write", f"Wrote output/items/{item['id']}.json", item["id"])
        checkpoint(path, item, "done", artifacts=artifacts, processed_at=now_iso())
        log("index.rebuild", "Updated output/recommendations.json and output/recommendations.md", item["id"])
        rebuild_index()
        log("item.done", f"Finished with category {record['category']}", item["id"])
        return record
    except Exception as exc:
        log("item.failed", str(exc), item["id"])
        checkpoint(path, item, "failed", error=str(exc))
        raise
    except KeyboardInterrupt:
        log("item.interrupted", "Interrupted by user", item["id"])
        checkpoint(path, item, "failed", error="Interrupted by user")
        raise


def run_pipeline(args):
    log(
        "run.start",
        f"Processing {args.limit or 'all'} queued item(s) with {args.ai_backend}; AI timeout {args.ai_timeout}s",
    )
    ensure_tools()
    ensure_ai_tool(args.ai_backend)
    count = 0
    run_id = now_iso().replace(":", "").replace(".", "")
    processed_records = []
    failed_records = []
    for path, item in queued_items():
        item["ai_backend"] = args.ai_backend
        item["ai_model"] = args.ai_model or DEFAULT_OPENCODE_MODEL
        item["category_model"] = args.category_model or DEFAULT_CATEGORY_MODEL
        item["ai_timeout"] = args.ai_timeout
        try:
            processed_records.append(process_item(path, item))
        except Exception as exc:
            failed_records.append(
                {
                    "id": item.get("id"),
                    "url": item.get("url"),
                    "error": str(exc),
                }
            )
            if args.fail_fast:
                write_run_summary(run_id, "run", processed_records, failed_records)
                raise
        count += 1
        if args.limit and count >= args.limit:
            break
    write_run_summary(run_id, "run", processed_records, failed_records)
    log(
        "run.done",
        (
            f"Processed {len(processed_records)} of {count} item(s); "
            f"failed {len(failed_records)}; summary written to output/run_summary.json"
        ),
    )


def run_single_url(args):
    item_path, item = upsert_item_from_url(args.url, source="cli", force=args.force)
    log("run.start", f"Processing single item {item['id']} with {args.ai_backend}; AI timeout {args.ai_timeout}s")
    ensure_tools()
    ensure_ai_tool(args.ai_backend)
    item["ai_backend"] = args.ai_backend
    item["ai_model"] = args.ai_model or DEFAULT_OPENCODE_MODEL
    item["category_model"] = args.category_model or DEFAULT_CATEGORY_MODEL
    item["ai_timeout"] = args.ai_timeout
    run_id = now_iso().replace(":", "").replace(".", "")
    processed_records = []
    failed_records = []
    try:
        processed_records.append(process_item(item_path, item))
    except Exception as exc:
        failed_records.append(
            {
                "id": item.get("id"),
                "url": item.get("url"),
                "error": str(exc),
            }
        )
        write_run_summary(run_id, "run-url", processed_records, failed_records)
        raise
    write_run_summary(run_id, "run-url", processed_records, failed_records)
    log("run.done", "Processed 1 single-link item; summary written to output/run_summary.json")


def refresh_outputs(args):
    log("refresh.start", f"Refreshing outputs with {args.ai_backend}; AI timeout {args.ai_timeout}s")
    ensure_ai_tool(args.ai_backend)
    count = 0
    run_id = now_iso().replace(":", "").replace(".", "")
    processed_records = []
    for path in sorted(ITEMS_DIR.glob("*.json")):
        item = read_json(path, default={})
        artifacts = item.get("artifacts")
        if not artifacts:
            log("refresh.skip", "Missing artifacts", item.get("id"))
            continue
        transcript = ROOT / artifacts.get("transcript_txt", "")
        if not transcript.exists():
            log("refresh.skip", f"Missing transcript at {transcript}", item.get("id"))
            continue
        model = args.ai_model or DEFAULT_OPENCODE_MODEL
        category_model = args.category_model or DEFAULT_CATEGORY_MODEL
        item["ai_backend"] = args.ai_backend
        item["ai_model"] = model
        item["category_model"] = category_model
        item["ai_timeout"] = args.ai_timeout
        log("refresh.item", f"Using transcript {transcript.relative_to(ROOT)}", item["id"])
        record = extract_recommendations(
            item,
            artifacts,
            args.ai_backend,
            model,
            category_model,
            timeout=args.ai_timeout,
        )
        write_json(OUTPUT_DIR / "items" / f"{item['id']}.json", record)
        processed_records.append(record)
        count += 1
    rebuild_index()
    write_run_summary(run_id, "refresh", processed_records)
    log("refresh.done", f"Refreshed {count} item(s); summary written to output/run_summary.json")


def summarize_ai_usage(records):
    usage = empty_ai_usage()
    for record in records:
        record_usage = record.get("ai_usage") or {}
        add_ai_usage(usage, record_usage)
    return finalize_ai_usage(usage)


def write_run_summary(run_id, command, run_records, failed_records=None):
    failed_records = failed_records or []
    indexed_records = [read_json(path) for path in sorted((OUTPUT_DIR / "items").glob("*.json"))]
    summary = {
        "run_id": run_id,
        "command": command,
        "created_at": now_iso(),
        "items_processed": len(run_records),
        "items_failed": len(failed_records),
        "processed_item_ids": [record["id"] for record in run_records if record],
        "failed_items": failed_records,
        "run_ai_usage": summarize_ai_usage([record for record in run_records if record]),
        "indexed_items": len(indexed_records),
        "indexed_ai_usage": summarize_ai_usage(indexed_records),
    }
    write_json(OUTPUT_DIR / "run_summary.json", summary)


def rebuild_index():
    records = [read_json(path) for path in sorted((OUTPUT_DIR / "items").glob("*.json"))]
    write_json(OUTPUT_DIR / "recommendations.json", records)
    lines = ["# Extracted Recommendations", ""]
    for record in records:
        lines.append(f"## {record['id']}")
        lines.append("")
        lines.append(f"- URL: {record['url']}")
        lines.append(f"- Category: {record['category']}")
        if record.get("category_source", {}).get("raw_category"):
            lines.append(f"- Extractor category: {record['category_source']['raw_category']}")
        lines.append(f"- Frames: `{record['artifacts']['frames']}`")
        lines.append(f"- Transcript: `{record['artifacts']['transcript_txt']}`")
        lines.append("")
        if record.get("summary"):
            lines.append(f"Summary: {record['summary']}")
            lines.append("")
        lines.append("Recommendations:")
        for rec in record["recommendations"]:
            if rec.get("name"):
                creator = f" by {rec['creator']}" if rec.get("creator") else ""
                lines.append(f"- {rec['name']}{creator} [{rec['type']}; {rec['evidence']}; {rec['confidence']}]")
                if rec.get("context"):
                    lines.append(f"  {rec['context']}")
            else:
                lines.append("- REVIEW: unnamed recommendation needs review")
        if record.get("needs_review"):
            lines.append("")
            lines.append(f"Review notes: {record.get('review_notes', '')}")
        lines.append("")
    (OUTPUT_DIR / "recommendations.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description="Instagram recommendations pipeline")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_import = sub.add_parser("import", help="Import collected URLs into the queue")
    p_import.add_argument("file")
    p_import.add_argument("--force", action="store_true")
    p_import.set_defaults(func=import_queue)

    p_run = sub.add_parser("run", help="Download and process queued items")
    p_run.add_argument("--limit", type=int)
    p_run.add_argument("--ai-backend", choices=["opencode"], default=DEFAULT_AI_BACKEND)
    p_run.add_argument("--ai-model", default=None)
    p_run.add_argument("--category-model", default=DEFAULT_CATEGORY_MODEL)
    p_run.add_argument("--ai-timeout", type=int, default=DEFAULT_AI_TIMEOUT)
    p_run.add_argument("--fail-fast", action="store_true", help="Stop the batch on the first item failure")
    p_run.set_defaults(func=run_pipeline)

    p_run_url = sub.add_parser("run-url", help="Download and process one Instagram post/reel URL")
    p_run_url.add_argument("url")
    p_run_url.add_argument("--force", action="store_true", help="Re-run even if this item was already done")
    p_run_url.add_argument("--ai-backend", choices=["opencode"], default=DEFAULT_AI_BACKEND)
    p_run_url.add_argument("--ai-model", default=None)
    p_run_url.add_argument("--category-model", default=DEFAULT_CATEGORY_MODEL)
    p_run_url.add_argument("--ai-timeout", type=int, default=DEFAULT_AI_TIMEOUT)
    p_run_url.set_defaults(func=run_single_url)

    p_index = sub.add_parser("index", help="Rebuild output/recommendations.*")
    p_index.set_defaults(func=lambda args: rebuild_index())

    p_refresh = sub.add_parser("refresh", help="Re-extract recommendations from existing transcripts")
    p_refresh.add_argument("--ai-backend", choices=["opencode"], default=DEFAULT_AI_BACKEND)
    p_refresh.add_argument("--ai-model", default=None)
    p_refresh.add_argument("--category-model", default=DEFAULT_CATEGORY_MODEL)
    p_refresh.add_argument("--ai-timeout", type=int, default=DEFAULT_AI_TIMEOUT)
    p_refresh.set_defaults(func=refresh_outputs)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
