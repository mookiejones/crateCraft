/**
 * Will-mix suggestions (#543): words, URL, and the panel flow.
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MixCompat } from "../components/MixCompat";
import { setLocale, t } from "../lib/i18n";
import { mixCompatUrl, mixReason, type MixCompatReply, type MixSuggestion } from "../lib/tracks/mix-compat";
import { installPage } from "./test-page";

function row(partial: Partial<MixSuggestion> = {}): MixSuggestion {
  return {
    asset_id: 2,
    path: "/Music/b.mp3",
    title: "Night Drive",
    artist: "DJ",
    bpm: 126,
    key: "9A",
    length_ms: 300_000,
    score: 68,
    key_relation: "adjacent",
    tempo_relation: "tempo",
    tempo_delta: 1.6,
    ...partial,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function settle(): Promise<void> {
  for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

describe("mix compat words", () => {
  beforeEach(() => {
    setLocale("en");
  });

  it("names the key fit, the tempo fit, and the score", () => {
    expect(mixReason(row())).toBe("Adjacent key · 1.6% tempo · 68% match");
    expect(mixReason(row({ key_relation: "same", tempo_relation: "half", score: 100 }))).toBe(
      "Same key · Half time · 100% match",
    );
    expect(mixReason(row({ key_relation: "relative", tempo_relation: "double" }))).toBe(
      "Relative key · Double time · 68% match",
    );
  });

  it("adds a crate only when one is chosen", () => {
    expect(mixCompatUrl("/a b.mp3", "Serato Library", null)).toBe("/api/mix-compat?path=%2Fa+b.mp3&space=Serato+Library");
    expect(mixCompatUrl("/a.mp3", "Serato Library", 4)).toBe("/api/mix-compat?path=%2Fa.mp3&space=Serato+Library&crate=4");
  });
});

describe("mix compat panel", () => {
  let host: HTMLDivElement;
  let root: Root;
  const urls: string[] = [];
  const posts: unknown[] = [];

  beforeEach(() => {
    installPage();
    setLocale("en");
    urls.length = 0;
    posts.length = 0;
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
    vi.unstubAllGlobals();
  });

  it("lists tracks that mix, then rebuilds and asks again", async () => {
    const reply: MixCompatReply = { path: "/a.mp3", cached: false, built_at: 1, suggestions: [row()] };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") {
          posts.push(JSON.parse(String(init.body)));
          return json({ cleared: 1 });
        }
        urls.push(String(url));
        return json(reply);
      }),
    );
    flushSync(() => {
      root.render(<MixCompat trackId={1} path="/a.mp3" space="Serato Library" crate={null} />);
    });
    await settle();
    expect(urls).toEqual(["/api/mix-compat?path=%2Fa.mp3&space=Serato+Library"]);
    expect(host.textContent).toContain(t("mixCompat.intro"));
    expect(host.textContent).toContain("Night Drive · DJ");
    const prelisten = host.querySelector<HTMLButtonElement>('[data-mix-play="2"]');
    expect(prelisten?.getAttribute("aria-label")).toBe(t("mixCompat.prelistenNamed", { name: "Night Drive" }));
    expect(prelisten?.getAttribute("data-tooltip")).toBe(t("tooltip.mixPrelisten", { name: "Night Drive" }));
    expect(prelisten?.getAttribute("data-tooltip")).not.toBe(prelisten?.getAttribute("aria-label"));

    host.querySelector<HTMLButtonElement>("[data-mix-rebuild]")?.click();
    await settle();
    expect(posts).toEqual([{ action: "rebuild" }]);
    expect(urls).toHaveLength(2);
  });

  it("says when nothing fits and shows a load failure", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ path: "/a.mp3", cached: true, built_at: 1, suggestions: [] })));
    flushSync(() => {
      root.render(<MixCompat trackId={1} path="/a.mp3" space="Serato Library" crate={3} />);
    });
    await settle();
    expect(host.textContent).toContain(t("mixCompat.none"));

    vi.stubGlobal("fetch", vi.fn(async () => json({ error: "x" }, 500)));
    flushSync(() => {
      root.render(<MixCompat trackId={2} path="/b.mp3" space="Serato Library" crate={3} />);
    });
    await settle();
    expect(host.textContent).toContain(t("mixCompat.loadFailed"));
  });
});
