import type { Meta, StoryObj } from "@storybook/react-vite";
import { LibraryReadablePanel } from "../../components/LibraryReadablePanel";

const meta = {
  title: "Components/LibraryReadablePanel",
  component: LibraryReadablePanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: {
    report: {
      problems: [
        { kind: "crate", name: "House", issue: "truncated-body", crate_id: 4 },
        { kind: "database", name: "database V2", issue: "truncated-header" },
      ],
      good_snapshot: { id: "snap-good", label: "Before Friday" },
    },
  },
} satisfies Meta<typeof LibraryReadablePanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Problems: Story = {};

export const NoSnapshot: Story = {
  args: {
    report: {
      problems: [{ kind: "crate", name: "House", issue: "unreadable" }],
      good_snapshot: null,
    },
  },
};
