/*
Run this in Chrome DevTools on an Instagram saved collection page.

It scrolls the page, collects /p/ and /reel/ links, and copies JSONL to the
clipboard. Save the clipboard contents to data/queue/instagram_saved.jsonl,
then run:

  uv run python scripts/pipeline.py import data/queue/instagram_saved.jsonl
  uv run python scripts/pipeline.py run
*/

async function collectInstagramSavedUrls(options = {}) {
  const maxScrolls = options.maxScrolls ?? 250;
  const settleMs = options.settleMs ?? 1200;
  const stopAfterNoNew = options.stopAfterNoNew ?? 8;
  const source = location.href;
  const seen = new Map();
  let stale = 0;

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const normalize = (href) => {
    try {
      const url = new URL(href, location.origin);
      if (
        url.hostname !== "www.instagram.com" &&
        url.hostname !== "instagram.com"
      )
        return null;
      const match = url.pathname.match(/^\/(p|reel)\/([^/]+)\/?/);
      if (!match) return null;
      return `https://www.instagram.com/${match[1]}/${match[2]}/`;
    } catch {
      return null;
    }
  };

  const scan = () => {
    for (const anchor of document.querySelectorAll(
      'a[href*="/p/"], a[href*="/reel/"]',
    )) {
      const url = normalize(anchor.href);
      if (!url || seen.has(url)) continue;
      const text = anchor.innerText.trim().replace(/\s+/g, " ");
      const img = anchor.querySelector("img");
      seen.set(url, {
        url,
        source,
        discovered_at: new Date().toISOString(),
        page_text: text || null,
        alt: img?.alt || null,
      });
    }
  };

  for (let i = 0; i < maxScrolls; i += 1) {
    const before = seen.size;
    scan();
    window.scrollTo(0, document.body.scrollHeight);
    await sleep(settleMs);
    scan();
    stale = seen.size === before ? stale + 1 : 0;
    console.log(
      `Instagram collector: ${seen.size} urls after ${i + 1} scrolls`,
    );
    if (stale >= stopAfterNoNew) break;
  }

  const rows = Array.from(seen.values());
  const jsonl = rows.map((row) => JSON.stringify(row)).join("\n");
  window.__instagramSavedUrls = rows;
  window.__instagramSavedUrlsJsonl = jsonl;
  try {
    await navigator.clipboard.writeText(jsonl);
    console.log(`Copied ${rows.length} Instagram URLs as JSONL to clipboard.`);
  } catch (error) {
    console.warn(
      "Clipboard write failed. The data is available as window.__instagramSavedUrlsJsonl.",
      error,
    );
    console.log(
      "Run this after focusing the page, or right-click the value and copy it:",
    );
    console.log("window.__instagramSavedUrlsJsonl");
  }
  return rows;
}

collectInstagramSavedUrls();
