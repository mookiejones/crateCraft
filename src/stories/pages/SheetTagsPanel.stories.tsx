import type { Meta, StoryObj } from "@storybook/react-vite";
import type { SheetPreview } from "../../lib/health/sheet-tags";
import { SheetTagsPanel } from "../../pages/SheetTagsPanel";

const preview: SheetPreview = {
  changes: [
    {
      track_id: 1,
      column: "genre",
      before: "House",
      after: "House; Techno",
      stale: false,
    },
    {
      track_id: 2,
      column: "comment",
      before: "",
      after: "opener",
      stale: true,
    },
  ],
  stale: [2],
  written: false,
};

const meta = {
  title: "Pages/SheetTagsPanel",
  component: SheetTagsPanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: {
    onToggle: () => undefined,
  },
} satisfies Meta<typeof SheetTagsPanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Diff: Story = {
  args: {
    preview,
    acceptedKeys: ["1:genre"],
    onToggle: () => undefined,
  },
};

export const Clear: Story = {
  args: {
    preview: { changes: [], stale: [], written: false },
    acceptedKeys: [],
    onToggle: () => undefined,
  },
};
