/**
 * Ready loudness block (#544).
 */

import { flushSync } from "react-dom";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GigLoudness } from "../components/GigLoudness";
import { GigStateProvider } from "../containers/GigContext";
import type { GigLoudness as Payload } from "../lib/api-types";
import { loudnessOutlierLine, loudnessSummary } from "../lib/gig/loudness-view";
import { setLocale, t } from "../lib/i18n";
import { gigValue } from "../lib/storybook/fixtures";

const quiet: Payload = {
  median: -9.4,
  measured: 5,
  unmeasured: 2,
  unreadable: 1,
  gap: 6,
  outliers: [{ path: "/Music/quiet.wav", title: "", artist: "", lufs: -31.2, gap: -21.8 }],
  structure: null,
};

describe("loudness words", () => {
  beforeEach(() => {
    setLocale("en");
  });

  it("names quieter and louder tracks with one decimal", () => {
    expect(loudnessOutlierLine(quiet.outliers[0]!)).toBe("quiet.wav — -31.2 LUFS, 21.8 LU quieter");
    expect(loudnessOutlierLine({ path: "C:\\x\\a.mp3", title: "Hot", artist: "", lufs: -2, gap: 7 })).toBe(
      "Hot — -2.0 LUFS, 7.0 LU louder",
    );
  });

  it("summarises outliers, a typical crate, and too few measurements", () => {
    expect(loudnessSummary(quiet)).toBe("1 track is 6 LU or more from the crate median of -9.4 LUFS.");
    expect(loudnessSummary({ ...quiet, outliers: [] })).toBe("No track sits far from the crate. Median -9.4 LUFS from 5 tracks.");
    expect(loudnessSummary({ ...quiet, median: null, measured: 1, outliers: [] })).toBe(
      "Not enough tracks measured to compare yet (1 of 3 needed).",
    );
  });

  it("has Spanish words", () => {
    setLocale("es");
    expect(loudnessOutlierLine(quiet.outliers[0]!)).toContain("más baja");
    setLocale("en");
  });
});

describe("GigLoudness", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    setLocale("en");
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(() => {
    flushSync(() => {
      root.unmount();
    });
    host.remove();
  });

  function render(payload: Payload, measure = vi.fn()) {
    flushSync(() => {
      root.render(
        <GigStateProvider value={gigValue({ measureLoudness: measure })}>
          <GigLoudness loudness={payload} />
        </GigStateProvider>,
      );
    });
    return measure;
  }

  it("lists the outlier and measures on request", () => {
    const measure = render(quiet);
    expect(host.querySelectorAll(".gig-loudness-list li")).toHaveLength(1);
    expect(host.textContent).toContain(t("gig.loudnessUnmeasured", { count: 2 }));
    expect(host.textContent).toContain(t("gig.loudnessUnreadable", { count: 1 }));
    expect(host.textContent).toContain(t("gig.structureUnavailable"));
    const button = host.querySelector<HTMLButtonElement>("#gig-measure-loudness");
    expect(button?.textContent).toBe(t("gig.measureLoudness"));
    expect(button?.getAttribute("data-tooltip")).toBe(t("tooltip.gigMeasureLoudness"));
    expect(button?.getAttribute("data-tooltip")).not.toBe(button?.textContent);
    button?.click();
    expect(measure).toHaveBeenCalledTimes(1);
  });

  it("hides Measure when every track has a value", () => {
    render({ ...quiet, unmeasured: 0, unreadable: 0, outliers: [] });
    expect(host.querySelector("#gig-measure-loudness")).toBeNull();
    expect(host.querySelector(".gig-loudness-list")).toBeNull();
  });
});
