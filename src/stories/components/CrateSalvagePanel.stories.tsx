import type { Meta, StoryObj } from "@storybook/react-vite";
import { CrateSalvagePanel } from "../../components/CrateSalvagePanel";

const meta = {
  title: "Components/CrateSalvagePanel",
  component: CrateSalvagePanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
} satisfies Meta<typeof CrateSalvagePanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Empty: Story = {};
