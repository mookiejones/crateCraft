/**
 * History venue tags paint untagged sessions and save a typed venue.
 */

import { createElement, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  HistoryProvider,
  type HistoryContextValue,
} from "../../containers/HistoryContext";
import { VenueTagPanel } from "../../components/VenueTagPanel";
import { venueSessionLabel } from "../../lib/history/venue-repeat";

function value(partial: Partial<HistoryContextValue>): HistoryContextValue {
  return {
    sessions: [{ id: 1, name: "Friday", played: 1 }],
    historyId: 1,
    entries: [],
    selectedId: null,
    loadHistory: async () => {},
    openSession: async () => {},
    selectEntry: () => {},
    openInLibrary: async () => {},
    ...partial,
  };
}

function mount(node: ReactNode): { host: HTMLDivElement; unmount: () => void } {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  flushSync(() => {
    root.render(node);
  });
  return {
    host,
    unmount() {
      root.unmount();
      host.remove();
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("venue tag panel", () => {
  it("shows an untagged session and does not guess a venue from the name", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            sessions: [
              {
                id: 1,
                name: "Friday",
                venue: null,
                tagged: false,
                suggested_venue: null,
              },
            ],
            venues: [],
            bookings: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    const { host, unmount } = mount(
      createElement(HistoryProvider, {
        value: value({}),
        children: createElement(VenueTagPanel),
      }),
    );
    await vi.waitFor(() => {
      expect(host.querySelector("#venue-tag-status")?.textContent).toBe("Untagged");
    });
    expect(host.textContent).not.toContain("Friday");
    expect(venueSessionLabel({ id: 1, name: "Friday", venue: null, tagged: false })).toBe("Untagged");
    unmount();
  });

  it("asks for a session once when none is open", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ sessions: [], venues: [], bookings: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    const { host, unmount } = mount(
      createElement(HistoryProvider, {
        value: value({ historyId: null, sessions: [] }),
        children: createElement(VenueTagPanel),
      }),
    );
    await vi.waitFor(() => {
      expect(host.querySelector("#venue-tag-status")?.textContent).toBe("Choose a session.");
    });
    expect(host.textContent?.split("Choose a session.").length).toBe(2);
    unmount();
  });

  it("posts a typed venue for the open session", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo, init?: RequestInit) => {
      if (typeof input === "string" && input.startsWith("/api/venue-repeat") && !init) {
        return new Response(
          JSON.stringify({
            sessions: [{ id: 1, name: "Friday", venue: null, tagged: false }],
            venues: [],
            bookings: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          venue: "Thekla",
          sessions: [{ id: 1, name: "Friday", venue: "Thekla", tagged: true }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    const { host, unmount } = mount(
      createElement(HistoryProvider, {
        value: value({}),
        children: createElement(VenueTagPanel),
      }),
    );
    await vi.waitFor(() => {
      expect(host.querySelector("#venue-tag-name")).toBeTruthy();
    });
    const input = host.querySelector<HTMLInputElement>("#venue-tag-name");
    if (!input) throw new Error("missing venue field");
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    setter?.call(input, "Thekla");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    host.querySelector("form")?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await vi.waitFor(() => {
      const posted = fetchMock.mock.calls.some((call) => {
        const init = call[1];
        return Boolean(init && typeof init.body === "string" && init.body.includes("Thekla"));
      });
      expect(posted).toBe(true);
    });
    unmount();
  });
});
