import type { Meta, StoryObj } from "@storybook/react-vite";
import type { KeyChangesReport } from "../../lib/api-types";
import { KeyChangesPanel } from "../../pages/KeyChangesPanel";

const report: KeyChangesReport = {
  checked: 4,
  changed: 1,
  disagree_only: false,
  note: "Re-scan File Info in Serato, or restore the key crateCraft wrote. This check does not launch Serato.",
  written: false,
  tracks: [
    {
      id: 7,
      title: "Night Drive",
      artist: "Ada",
      path: "Music/night.mp3",
      old: "8A",
      new: "1A",
      file_key: "1A",
      disagree: true,
    },
  ],
};

const meta = {
  title: "Pages/KeyChangesPanel",
  component: KeyChangesPanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
} satisfies Meta<typeof KeyChangesPanel>;

export default meta;

type Story = StoryObj<typeof meta>;

export const Listed: Story = {
  args: {
    payload: report,
    accepted: new Set([7]),
    confirmRestore: false,
    writable: true,
    onToggle: () => undefined,
  },
};

export const Confirm: Story = {
  args: {
    payload: report,
    accepted: new Set([7]),
    confirmRestore: true,
    writable: true,
    onToggle: () => undefined,
  },
};
