import type { Meta, StoryObj } from "@storybook/react-vite";
import { LibraryGuardDialog } from "../../components/LibraryGuardDialog";
import type { LibraryGuardReport } from "../../lib/library-guard";

const live = {
  database_size: 0,
  crate_count: 0,
  serato_mtime: null,
  offline_drive: null,
};

const empty: LibraryGuardReport = {
  status: "empty",
  message: "",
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

const unreadable: LibraryGuardReport = {
  ...empty,
  status: "unreadable",
  hits: [],
};

const offline: LibraryGuardReport = {
  ...empty,
  status: "offline",
  snapshot: null,
  hits: [],
  live: { ...live, offline_drive: "GIGSTICK" },
};

const quiet = () => undefined;

const meta = {
  title: "Components/LibraryGuardDialog",
  component: LibraryGuardDialog,
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
  args: {
    report: empty,
    onRestore: quiet,
    onRecreate: quiet,
    onUseFolder: quiet,
    onRetry: quiet,
    onDismiss: quiet,
  },
} satisfies Meta<typeof LibraryGuardDialog>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Empty: Story = {};

export const Unreadable: Story = {
  args: { report: unreadable },
};

export const Offline: Story = {
  args: { report: offline },
};
