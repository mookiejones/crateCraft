import type { Meta, StoryObj } from "@storybook/react-vite";
import { RestoreHome } from "../../components/RestoreHome";
import type { RestoreHome as RestoreHomeState } from "../../lib/api-types";
import { emptyRestoreHome, restoreHome } from "../../lib/storybook/fixtures";

const withDeleted: RestoreHomeState = {
  ...restoreHome,
  strip: [
    {
      id: "snap-1",
      created: "2026-01-01 12:00",
      change: 1,
      deleted: false,
      crates: 1,
    },
    {
      id: "snap-2",
      created: "2026-01-02 18:00",
      change: 3,
      deleted: true,
      crates: 2,
    },
  ],
  deleted: [{
    snapshot_id: "snap-1",
    disappeared: "2026-01-02 18:00",
    after_newest: false,
    name: "Friday",
    path: "container/10",
    drive_id: "library",
    source: "database",
    tracks: ["Music/same-a.mp3"],
    restore_name: "Friday (restored)",
  }],
};

const meta = {
  title: "Components/RestoreHome",
  component: RestoreHome,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: {
    home: withDeleted,
    onRestore: () => {},
  },
} satisfies Meta<typeof RestoreHome>;

export default meta;
type Story = StoryObj<typeof meta>;

/** A backup still has Friday. Restore makes a new crate. */
export const DeletedCrate: Story = {};

/** No complete backup yet. */
export const Empty: Story = {
  args: { home: emptyRestoreHome },
};
