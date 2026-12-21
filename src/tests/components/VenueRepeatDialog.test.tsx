/**
 * Venue repeats lists last-played dates and writes a Fresh crate only after confirm.
 */

import { createElement } from "react";
import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const openConfirm = vi.hoisted(() => vi.fn());

vi.mock("../../lib/ui/shared-dialog", async () => {
  const actual = await vi.importActual<typeof import("../../lib/ui/shared-dialog")>(
    "../../lib/ui/shared-dialog",
  );
  return { ...actual, openConfirm };
});

import { AppProviders } from "../../app/providers";
import { VenueRepeatDialog } from "../../components/VenueRepeatDialog";
import { t } from "../../lib/i18n";
import { drainReactScheduler, installPage } from "../test-page";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

describe("VenueRepeatDialog", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    installPage();
    openConfirm.mockReset();
    openConfirm.mockResolvedValue(false);
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    root.unmount();
    host.remove();
    vi.unstubAllGlobals();
    await drainReactScheduler();
  });

  it("shows the last-played date and does not write until confirm", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith("/api/venue-repeat?") && url.includes("crate=")) {
        return json({
          venues: ["Thekla"],
          venue: "Thekla",
          repeats: [
            { id: 1, name: "Night Drive", artist: "Example", last_played: "2026-12-01" },
          ],
          fresh: [{ id: 2, name: "Harbor", artist: "Example", last_played: null }],
          fresh_count: 1,
          snapshot_id: null,
          written: false,
        });
      }
      if (url.startsWith("/api/venue-repeat")) {
        return json({
          venues: ["Thekla"],
          sessions: [{ id: 1, name: "Friday", venue: "Thekla", tagged: true }],
          bookings: [],
          snapshot_id: null,
        });
      }
      return json({});
    });
    vi.stubGlobal("fetch", fetchMock);

    flushSync(() => {
      root.render(
        createElement(AppProviders, {
          children: createElement(VenueRepeatDialog, {
            open: true,
            space: "Serato Library",
            crate: 2,
            onClose: () => {},
          }),
        }),
      );
    });

    await vi.waitFor(() => {
      expect(document.body.textContent).toContain("Last played at this venue: 2026-12-01");
    });
    expect(document.body.textContent).toContain("Night Drive");
    expect(document.body.textContent).toContain("Harbor");

    const build = document.querySelector<HTMLButtonElement>("#venue-repeat-build");
    if (!build) throw new Error("missing build button");
    expect(build.getAttribute("aria-label")).toBe(t("venueRepeat.build"));
    expect(build.getAttribute("data-tooltip-key")).toBe("tooltip.venueRepeatBuild");
    build.click();

    await vi.waitFor(() => {
      expect(openConfirm).toHaveBeenCalledTimes(1);
    });
    const postedCreate = fetchMock.mock.calls.some((call) => {
      const init = call[1];
      return Boolean(init && typeof init.body === "string" && init.body.includes('"create"'));
    });
    expect(postedCreate).toBe(false);
  });

  it("asks for a crate and does not guess a venue", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        json({
          venues: [],
          sessions: [{ id: 1, name: "Friday", venue: null, tagged: false }],
          bookings: [],
        }),
      ),
    );
    flushSync(() => {
      root.render(
        createElement(AppProviders, {
          children: createElement(VenueRepeatDialog, {
            open: true,
            space: "Serato Library",
            crate: null,
            onClose: () => {},
          }),
        }),
      );
    });
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain(t("venueRepeat.needsCrate"));
    });
    const field = document.querySelector<HTMLInputElement>("#venue-repeat-venue");
    expect(field?.value).toBe("");
    expect(document.body.textContent).not.toContain("Friday");
  });
});
