import type { Meta, StoryObj } from "@storybook/react-vite";
import { GigStateProvider } from "../../containers/GigContext";
import type { StickHealthReport } from "../../lib/api-types";
import { gigValue } from "../../lib/storybook/fixtures";
import { StickHealthPanel } from "../../pages/StickHealthPanel";

const dying: StickHealthReport = {
  drive: "/Volumes/GIG",
  name: "GIG",
  missing_drive: false,
  status: "dying",
  dying: true,
  passed: false,
  slow: true,
  read_errors: 1,
  warning: "This stick is slow or returned read errors. It may be dying. Nothing was changed.",
  partition_map: "mbr",
  filesystem: "exFAT",
  free_bytes: 1_000_000_000,
  total_bytes: 8_000_000_000,
  format_offered: false,
  format_blocked: "serato",
  time_machine: false,
  samples: [{ name: "one.mp3", bytes: 256, seconds: 3, read_back: false, error: "read", slow: true }],
  sample_count: 1,
  bytes_read: 256,
  seconds: 3,
  coverage: [
    { id: "export_pdb", state: "checked", present: false, passed: false, detail: "absent" },
    { id: "onelibrary", state: "unchecked", present: null, passed: false, detail: "unchecked" },
    { id: "serato", state: "checked", present: true, passed: true, detail: "present" },
  ],
  onelibrary_players: ["CDJ-3000X", "XDJ-AZ", "OPUS-QUAD"],
  temp_cleaned: true,
  writes: false,
};

function Host() {
  return (
    <GigStateProvider value={gigValue({
      stick: { report: dying, drives: [], status: "", busy: false },
    })}
    >
      <StickHealthPanel />
    </GigStateProvider>
  );
}

const meta = {
  title: "Pages/StickHealthPanel",
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  render: () => <Host />,
} satisfies Meta;

export default meta;
type Story = StoryObj<typeof meta>;

export const Dying: Story = {};
