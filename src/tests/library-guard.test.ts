import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { LibraryGuardReport } from "../lib/library-guard";
import { openLibraryGuard, unmountLibraryGuard } from "../lib/library-guard";
import { setLocale } from "../lib/i18n";
import { drainReactScheduler, installPage } from "./test-page";

const postJSON = vi.hoisted(() => vi.fn());

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, postJSON };
});

const live = {
  database_size: 0,
  crate_count: 0,
  serato_mtime: null,
  offline_drive: null,
};

const emptyReport: LibraryGuardReport = {
  status: "empty",
  message: "Your library looks empty or moved.",
  snapshot: {
    id: "snap-1",
    created: "2026-01-01T00:00:00.000000Z",
    label: "before the move",
    database_size: 9000,
    crate_count: 4,
  },
  live,
  hits: [
    { path: "/Music/_Serato_", size: 9000, crate_count: 4, different_library: false },
    { path: "/Other/_Serato_", size: 100, crate_count: 1, different_library: true },
  ],
  written: false,
};

function reply(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

async function open(body: LibraryGuardReport): Promise<void> {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(reply(body))));
  await openLibraryGuard();
  await drainReactScheduler();
}

describe("library guard", () => {
  beforeEach(() => {
    installPage();
    setLocale("en");
    postJSON.mockReset();
    postJSON.mockResolvedValue({ written: true });
  });

  afterEach(() => {
    unmountLibraryGuard();
  });

  it("shows an empty library and does not write", async () => {
    await open(emptyReport);
    expect(fetch).toHaveBeenCalledWith("/api/library-guard");
    expect(document.getElementById("library-guard-title")!.textContent).toBe("Your library looks empty or moved.");
    expect(document.body.textContent).toContain("before the move");
    expect(postJSON).not.toHaveBeenCalled();
  });

  it("closes without writing", async () => {
    await open(emptyReport);
    document.getElementById("library-guard-dismiss")!.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
    expect(document.getElementById("library-guard-title")).toBeNull();
  });

  it("restores only after confirm", async () => {
    await open(emptyReport);
    document.getElementById("library-guard-restore")!.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("Nothing is written until you confirm. Quit Serato first.");
    document.getElementById("library-guard-confirm-restore")!.click();
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/library-guard", {
      action: "restore",
      confirm: true,
      snapshot_id: "snap-1",
    });
  });

  it("shows a retry sentence and no restore when the file cannot be read", async () => {
    await open({ ...emptyReport, status: "unreadable", hits: [] });
    expect(document.getElementById("library-guard-title")!.textContent).toBe("Couldn't read your library. Retry.");
    expect(document.getElementById("library-guard-restore")).toBeNull();
    expect(document.getElementById("library-guard-retry")).not.toBeNull();
    expect(postJSON).not.toHaveBeenCalled();
  });

  it("names an unplugged drive and does not restore", async () => {
    await open({
      ...emptyReport,
      status: "offline",
      snapshot: null,
      hits: [],
      live: { ...live, offline_drive: "GIGSTICK" },
    });
    expect(document.getElementById("library-guard-title")!.textContent).toContain("GIGSTICK");
    expect(document.getElementById("library-guard-restore")).toBeNull();
    expect(postJSON).not.toHaveBeenCalled();
  });

  it("writes nothing when restore is armed and then closed", async () => {
    await open(emptyReport);
    document.getElementById("library-guard-restore")!.click();
    await drainReactScheduler();
    document.getElementById("library-guard-dismiss")!.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
  });

  it("names a different library and offers no use button", async () => {
    await open(emptyReport);
    expect(document.body.textContent).toContain("That folder looks like a different library.");
    expect(document.getElementById("library-guard-use-1")).toBeNull();
    expect(document.getElementById("library-guard-use-0")).not.toBeNull();
    expect(postJSON).not.toHaveBeenCalled();
  });

  it("recreates an empty parent only after confirm, and before restore", async () => {
    await open({
      ...emptyReport,
      orphans: {
        orphans: [{ path: "Subcrates/Parent%%Child.crate", name: "Child", missing: ["Subcrates/Parent.crate"] }],
        stubs: ["Subcrates/Parent.crate"],
        wrote: false,
        sqlite_hiding: "unverified",
      },
    });
    const recreate = document.getElementById("library-guard-recreate")!;
    const restore = document.getElementById("library-guard-restore")!;
    expect(recreate.compareDocumentPosition(restore) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(document.body.textContent).toContain("Child is hidden in Serato.");
    recreate.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
    document.getElementById("library-guard-confirm-recreate")!.click();
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/library-guard", {
      action: "recreate-parents",
      confirm: true,
    });
  });

  it("remembers a folder only after confirm", async () => {
    await open(emptyReport);
    document.getElementById("library-guard-use-0")!.click();
    await drainReactScheduler();
    expect(postJSON).not.toHaveBeenCalled();
    document.getElementById("library-guard-confirm-0")!.click();
    await drainReactScheduler();
    expect(postJSON).toHaveBeenCalledWith("/api/library-guard", {
      action: "use-folder",
      confirm: true,
      path: "/Music/_Serato_",
    });
  });
});
