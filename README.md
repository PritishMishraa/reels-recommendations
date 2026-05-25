# Reels Recommendations Pipeline

A local-first pipeline for turning saved Instagram reels and posts into structured recommendation records.

It collects saved post URLs, downloads media, extracts audio and visual context, transcribes speech, asks an AI model to identify recommendations, normalizes categories, and exposes the results in a small browser UI.

![Web UI Screenshot](docs/screenshots/web-ui.png)

## What It Does

- Collects Instagram `/p/` and `/reel/` URLs from a saved collection.
- Downloads post media with `yt-dlp` using your local Chrome Instagram session.
- Extracts audio, frame contact sheets, and transcripts.
- Uses AI over transcript plus frame evidence to identify recommendations.
- Normalizes specific categories into broad buckets such as `Music`, `TV Shows`, `Books`, and `Podcasts`.
- Rebuilds a browsable recommendation index with cost and token usage metadata.

## Privacy Model

This repo is designed to keep personal runtime data out of Git. The following paths are ignored:

```text
downloads/
processed/
output/
debug/
models/
data/items/
data/queue/
```

Those folders can contain Instagram metadata, temporary CDN URLs, transcripts, generated AI output, model binaries, and your saved-post queue. Commit source code, docs, schemas, and sanitized fixtures only.

## Requirements

Install these tools before running the pipeline:

- `uv`
- `yt-dlp`
- `ffmpeg`
- `whisper-cli`
- `opencode` with the `opencode-go` provider
- An [OpenCode Go](https://opencode.ai/go) account/subscription with local `opencode` access configured
- Chrome logged in to Instagram
- A local whisper.cpp model at `models/ggml-large-v3-turbo-q5_0.bin`

The Whisper model is intentionally not committed. Download the expected whisper.cpp model:

```sh
mkdir -p models
curl -L \
  -o models/ggml-large-v3-turbo-q5_0.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
```

AI extraction uses OpenCode Go by default:

```text
opencode-go/qwen3.6-plus
opencode-go/deepseek-v4-flash
```

Make sure your `opencode` CLI is authenticated and that your [OpenCode Go](https://opencode.ai/go) subscription can access those models before running the pipeline.

## Setup

```sh
uv sync
```

Check that the Python code is clean:

```sh
uv run ruff check .
```

## Quick Start

Process one Instagram post or reel directly:

```sh
uv run python scripts/pipeline.py run-url "https://www.instagram.com/p/POST_ID/"
```

Process a saved queue:

```sh
uv run python scripts/pipeline.py import data/queue/instagram_saved.jsonl
uv run python scripts/pipeline.py run
```

Rebuild the combined recommendation index:

```sh
uv run python scripts/pipeline.py index
```

## Collect Saved URLs

Use [scripts/instagram_collect_saved_urls.js](scripts/instagram_collect_saved_urls.js) from Chrome DevTools on an Instagram saved collection page. The script scrolls the collection, extracts post and reel URLs, and copies JSONL to your clipboard.

Save that JSONL to:

```text
data/queue/instagram_saved.jsonl
```

Then import it:

```sh
uv run python scripts/pipeline.py import data/queue/instagram_saved.jsonl
```

## Web UI

Start the local recommendation browser:

```sh
python web_ui/server.py
```

Open:

```text
http://localhost:8000
```

The UI reads from `output/recommendations.json` and lets you browse records, filter by category, inspect extracted recommendations, review source frames, and see AI usage.

## Useful Commands

```sh
# Process one queued item
uv run python scripts/pipeline.py run --limit 1

# Stop a batch on the first failure
uv run python scripts/pipeline.py run --fail-fast

# Re-run a post that was already marked done
uv run python scripts/pipeline.py run-url --force "https://www.instagram.com/p/POST_ID/"

# Re-extract recommendations from existing transcripts
uv run python scripts/pipeline.py refresh

# Format and lint
uv run ruff format .
uv run ruff check .
```

## Outputs

Per-item artifacts are written under:

```text
downloads/<item_id>/
processed/<item_id>/
output/items/<item_id>.json
```

Combined outputs are written to:

```text
output/recommendations.json
output/recommendations.md
data/categories.json
```

The public recommendation record shape is documented in [schemas/recommendation-record.schema.json](schemas/recommendation-record.schema.json). The web UI data contract is documented in [docs/WEB_UI_CONTRACT.md](docs/WEB_UI_CONTRACT.md).

## How The Pipeline Works

```mermaid
flowchart TD
    A[Chrome saved collection] --> B[Collect post and reel URLs]
    B --> C[Import JSONL queue]
    C --> D[Create item checkpoints]
    D --> E[Download media with yt-dlp]
    E --> F[Extract audio and frame sheets]
    F --> G[Transcribe audio with whisper-cli]
    G --> H[AI extraction from transcript and frames]
    H --> I[Refine raw category]
    I --> J[Write per-item recommendation JSON]
    J --> K[Rebuild combined index]
    K --> L[Browse in local web UI]

    D -. resume .-> E
    F -. reuse artifacts .-> G
    J -. refresh .-> H
```

```text
1. Collect saved Instagram post and reel URLs.
2. Import URLs into item checkpoint records.
3. Download media with `yt-dlp`.
4. Extract audio and frame contact sheets.
5. Transcribe audio with `whisper-cli`.
6. Extract recommendations using AI over transcript and frames.
7. Refine raw categories into broad UI categories.
8. Write per-item output and rebuild the combined index.
```

The pipeline is checkpointed. If a run is interrupted, rerun the same command and completed work will be reused.

## More Documentation

See [PIPELINE.md](PIPELINE.md) for detailed setup, configuration, storage behavior, category rules, and operational notes.
