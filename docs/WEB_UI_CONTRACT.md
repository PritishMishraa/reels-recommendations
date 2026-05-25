# Web UI Build Contract

This contract is for agents building a web UI on top of the local Instagram recommendations pipeline.

## Goal

Build a read-only recommendation browser from generated pipeline outputs. The UI should not run downloads, transcription, AI extraction, or mutate pipeline state unless a separate write contract is added later.

## Stable Data Sources

Use these files as the public interface:

```text
output/recommendations.json
output/run_summary.json
output/recommendations.md
output/items/<item_id>.json
data/categories.json
processed/<item_id>/frames/sheet_*.jpg
processed/<item_id>/transcripts/<item_id>.txt
```

Do not depend on:

```text
downloads/
data/items/
output/ai_raw/
processed/<item_id>/audio/
```

Those are pipeline internals and may change.

## Primary Collection Shape

`output/recommendations.json` is an array of recommendation records:

```ts
type RecommendationRecord = {
  id: string;
  url: string;
  category: BroadCategory;
  category_source?: {
    category: BroadCategory;
    raw_category?: string | null;
    model?: string;
  };
  summary: string;
  recommendations: Recommendation[];
  needs_review: boolean;
  review_notes: string;
  artifacts: {
    media_type?: "video" | "image";
    media?: string;
    audio?: string;
    frames: string;
    transcript_txt: string;
    transcript_srt?: string;
    transcript_json?: string;
  };
  transcript_excerpt: string;
  ai_usage?: AiUsage;
};

type AiUsage = {
  cost: number;
  tokens: {
    total?: number;
    input?: number;
    output?: number;
    reasoning?: number;
    cache?: {
      read?: number;
      write?: number;
    };
  };
  calls: AiUsageCall[];
};

type AiUsageCall = {
  stage: "extraction" | "category_refinement" | string;
  backend: string;
  model: string;
  session_id?: string | null;
  cost: number;
  tokens: AiUsage["tokens"];
};

type Recommendation = {
  name: string;
  type: string;
  creator: string | null;
  context: string;
  evidence: "transcript" | "frames" | "both";
  confidence: "high" | "medium" | "low";
};

type BroadCategory =
  | "Music"
  | "TV Shows"
  | "Movies"
  | "Anime"
  | "Books"
  | "Articles"
  | "YouTube"
  | "Podcasts"
  | "Apps"
  | "Tools"
  | "Products"
  | "Places"
  | "Food & Drink"
  | "Fashion"
  | "Health & Fitness"
  | "Habits"
  | "Accounts"
  | "Mixed Media"
  | "No Clear Recommendation"
  | "Other";
```

## Run Summary Shape

`output/run_summary.json` describes the most recent pipeline invocation and aggregate AI usage for the current indexed collection:

```ts
type RunSummary = {
  run_id: string;
  command: "run" | "refresh" | string;
  created_at: string;
  items_processed: number;
  processed_item_ids: string[];
  run_ai_usage: AiUsage;
  indexed_items: number;
  indexed_ai_usage: AiUsage;
};
```

Use `run_ai_usage.cost` for the latest run total shown in the UI. Use `indexed_ai_usage.cost` when showing the total cost represented by all records currently loaded from `output/recommendations.json`.

## UI Requirements

Minimum useful UI:

1. Load `output/recommendations.json`.
2. Load `output/run_summary.json` when present.
3. Show the latest run AI cost and indexed AI cost when summary data exists.
4. Show a searchable list of records.
5. Filter by `category`.
6. Show record detail with:
   - summary
   - Instagram URL
   - extracted recommendations
   - per-item AI cost/token usage when `ai_usage` exists
   - confidence/evidence
   - review notes when `needs_review` is true
   - frame contact sheets from `artifacts.frames`
   - transcript excerpt, with a link or panel for full transcript

## Routing Contract

Recommended routes:

```text
/                         list all records
/category/:category       filtered category view
/item/:id                 item detail view
```

The UI may also be a single-page app if routing is unnecessary.

## Asset Resolution

Artifact paths are repository-relative. A local dev server should expose the repo root or copy selected files into a public/static directory.

Example:

```ts
const frameUrl = `/${record.artifacts.frames}/sheet_01.jpg`;
const transcriptUrl = `/${record.artifacts.transcript_txt}`;
```

If the chosen framework cannot serve files outside its public directory, add a build step that copies:

```text
output/
processed/*/frames/
processed/*/transcripts/*.txt
```

into the UI app's public data directory.

## Refresh Behavior

The UI should tolerate the pipeline rewriting `output/recommendations.json` while the dev server is running. A simple manual refresh button is enough. Live watching is optional.

## Empty And Error States

Handle these cases:

1. `output/recommendations.json` is missing.
2. The file exists but contains `[]`.
3. A record points to missing frame sheets.
4. A record points to a missing transcript.
5. `needs_review` is true.

## Category Contract

`category` is a broad normalized category intended for UI filtering.

`category_source.raw_category` preserves the extractor model's original free-form category. Use this only for debugging or small metadata text. Do not use it for filters.
