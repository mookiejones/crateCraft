import type { Meta, StoryObj } from "@storybook/react-vite";
import { CheckpointPanel } from "../../components/CheckpointPanel";

const meta = {
  title: "Components/CheckpointPanel",
  component: CheckpointPanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
} satisfies Meta<typeof CheckpointPanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Ready: Story = {};
