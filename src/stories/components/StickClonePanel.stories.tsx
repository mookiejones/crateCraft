import type { Meta, StoryObj } from "@storybook/react-vite";
import { StickClonePanel } from "../../components/StickClonePanel";

const meta = {
  title: "Components/StickClonePanel",
  component: StickClonePanel,
  parameters: { layout: "padded" },
} satisfies Meta<typeof StickClonePanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};
