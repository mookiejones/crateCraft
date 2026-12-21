import type { Meta, StoryObj } from "@storybook/react-vite";
import type { EngineCratesPlan } from "../../lib/api-types";
import { EngineCratesPanel } from "../../pages/EngineCratesPanel";

const report: EngineCratesPlan = {
  checked: 3,
  in_sync: 1,
  missing: 1,
  stale: 1,
  unreadable: 0,
  crates: [
    {
      id: 8,
      name: "Warmup",
      path: "Warmup",
      filename: "Warmup.crate",
      folder: "Music",
      status: "missing",
      tracks: 2,
    },
    {
      id: 9,
      name: "Peak",
      path: "Peak",
      filename: "Peak.crate",
      folder: "Music",
      status: "stale",
      tracks: 4,
    },
  ],
  databases: [{ folder: "Music", status: "stale", missing_tracks: 1 }],
  database_stale: true,
  unverified: "Whether Serato 4 or 5 still writes these legacy files for a new crate is unverified.",
};

const meta = {
  title: "Pages/EngineCratesPanel",
  component: EngineCratesPanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
} satisfies Meta<typeof EngineCratesPanel>;

export default meta;

type Story = StoryObj<typeof meta>;

export const Listed: Story = {
  args: {
    payload: report,
    pending: false,
    writable: true,
  },
};

export const ConfirmRepair: Story = {
  args: {
    payload: report,
    pending: true,
    writable: true,
  },
};
