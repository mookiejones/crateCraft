import type { Meta, StoryObj } from "@storybook/react-vite";
import { LaptopSyncPanel } from "../../components/LaptopSyncPanel";

const meta = {
  title: "Components/LaptopSyncPanel",
  component: LaptopSyncPanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
} satisfies Meta<typeof LaptopSyncPanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Empty: Story = {};
