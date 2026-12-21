import type { Meta, StoryObj } from "@storybook/react-vite";
import type { CarriedTagsReport } from "../../lib/api-types";
import { CarriedTagsPanel } from "../../pages/CarriedTagsPanel";

const report: CarriedTagsReport = {
  checked: 2,
  written: false,
  preview: true,
  note: "Fill a blank BPM, key, or cue list from a rekordbox collection.",
  lines: ["filled from rekordbox.xml (path): Night Drive bpm 128"],
  skipped: [],
  tracks: [
    {
      id: 7,
      title: "Night Drive",
      artist: "Ada",
      path: "Music/night.mp3",
      source: "rekordbox.xml",
      method: "path",
      weak: false,
      apply_by_default: true,
      fills: [{ field: "bpm", value: "128" }],
      lines: ["filled from rekordbox.xml (path): Night Drive bpm 128"],
    },
  ],
};

const meta = {
  title: "Pages/CarriedTagsPanel",
  component: CarriedTagsPanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
} satisfies Meta<typeof CarriedTagsPanel>;

export default meta;

type Story = StoryObj<typeof meta>;

export const Listed: Story = {
  args: {
    payload: report,
    accepted: new Set([7]),
    confirmApply: false,
    confirmRestore: false,
    writable: true,
    stored: false,
    onToggle: () => undefined,
  },
};

export const Confirm: Story = {
  args: {
    payload: report,
    accepted: new Set([7]),
    confirmApply: true,
    confirmRestore: false,
    writable: true,
    stored: false,
    onToggle: () => undefined,
  },
};
