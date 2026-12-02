import type { Meta, StoryObj } from "@storybook/react-vite";
import { StickMastersPanel } from "../../components/StickMastersPanel";

const meta = {
  title: "Components/StickMastersPanel",
  component: StickMastersPanel,
  parameters: { layout: "padded" },
} satisfies Meta<typeof StickMastersPanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};
