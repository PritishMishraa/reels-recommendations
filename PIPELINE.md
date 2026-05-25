# Instagram Recommendations Pipeline

This repo contains a local pipeline for saved Instagram reels/posts:

1. Collect post/reel URLs from Chrome.
2. Import the URLs into a queue.
3. Download media with `yt-dlp` using Chrome cookies.
4. Extract audio and frame contact sheets.
5. Transcribe audio with `whisper-cli`.
6. Extract recommendations from transcript plus frame sheets with AI.
7. Refine the extractor's free-form category into a broad UI category with a fast text-only model.
8. Write categorized recommendation records.

## Requirements

Installed on this machine:

- `uv`
- `yt-dlp`
- `ffmpeg`
- `whisper-cli`
- `models/ggml-large-v3-turbo-q5_0.bin`
- `opencode` with the `opencode-go` provider
- An [OpenCode Go](https://opencode.ai/go) account/subscription with local `opencode` access configured
- Chrome logged in to Instagram

The Whisper model is a local binary and is intentionally not committed. Download the expected whisper.cpp model and place it at:

```sh
mkdir -p models
curl -L \
  -o models/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

AI extraction uses OpenCode Go by default. Make sure the `opencode` CLI is authenticated and that your [OpenCode Go](https://opencode.ai/go) subscription can access:

```text
opencode-go/qwen3.6-plus
opencode-go/deepseek-v4-flash
```

Install Python project tooling:

```sh
uv sync
```

Run linting and formatting:

```sh
uv run ruff check .
uv run ruff format .
```

## Collect URLs

Open this page in Chrome:

`https://www.instagram.com/pritish__mishraa/saved/reccos/17942692820252542/`

Open DevTools, paste and run:

```js
// contents of scripts/instagram_collect_saved_urls.js
```

The script scrolls the collection, collects `/p/` and `/reel/` URLs, and copies JSONL to the clipboard.

Save the clipboard to:

```text
data/queue/instagram_saved.jsonl
```

## Import Queue

```sh
uv run python scripts/pipeline.py import data/queue/instagram_saved.jsonl
```

This creates one queue record per URL under:

```text
data/items/
```

## Run Pipeline

Process everything queued:

```sh
uv run python scripts/pipeline.py run
```

Process only one item:

```sh
uv run python scripts/pipeline.py run --limit 1
```

Process one Instagram post/reel link directly:

```sh
uv run python scripts/pipeline.py run-url "https://www.instagram.com/p/POST_ID/"
```

Re-run a link that is already marked done:

```sh
uv run python scripts/pipeline.py run-url --force "https://www.instagram.com/p/POST_ID/"
```

By default extraction uses an OpenCode Go model with documented structured-output support:

```sh
uv run python scripts/pipeline.py run --ai-backend opencode --ai-model opencode-go/qwen3.6-plus
```

Category refinement uses a cheaper text-only model by default:

```sh
uv run python scripts/pipeline.py run --category-model opencode-go/deepseek-v4-flash
```

The extractor may output a specific category such as `Japanese City pop playlist`; the refiner maps that to one broad UI category such as `Music`. The original extractor category is preserved in each output record as `category_source.raw_category`.

## Outputs

Per item:

```text
downloads/<item_id>/
processed/<item_id>/audio/
processed/<item_id>/frames/
processed/<item_id>/transcripts/
output/items/<item_id>.json
```

Combined:

```text
output/recommendations.json
output/recommendations.md
data/categories.json
```

The web UI contract is documented at:

```text
docs/WEB_UI_CONTRACT.md
```

The public record schema is documented at:

```text
schemas/recommendation-record.schema.json
```

## Resumability

Every item under `data/items/` stores status checkpoints:

- `queued`
- `downloading`
- `downloaded`
- `extracting_media`
- `media_extracted`
- `video_deleted`
- `extracting_recommendations`
- `done`
- `failed`

If the process is interrupted, rerun `uv run python scripts/pipeline.py run`; completed items are skipped and intermediate items reuse files that already exist.

## Storage

Downloaded video files are deleted after audio, transcript, and frame sheets are extracted. Runtime artifacts under `downloads/`, `processed/`, `output/`, `debug/`, `models/`, `data/items/`, and `data/queue/` are local-only and ignored by Git because they can contain private saved-post data, generated transcripts, model binaries, and temporary metadata.

## Categories

Extraction categories are created by AI, then normalized by a cheaper category-refinement model into fixed broad buckets for UI filtering. New broad categories are tracked in:

```text
data/categories.json
```

The pipeline never uses `uncategorized`; if nothing concrete is recommended, it uses `No Clear Recommendation`.

Current broad category set:

```text
Music
TV Shows
Movies
Anime
Books
Articles
YouTube
Podcasts
Apps
Tools
Products
Places
Food & Drink
Fashion
Health & Fitness
Habits
Accounts
Mixed Media
No Clear Recommendation
Other
```
