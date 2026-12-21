import type { Meta, StoryObj } from "@storybook/react-vite";
import { StickRekordboxPanel } from "../../components/StickRekordboxPanel";

const meta = {
  title: "Components/StickRekordboxPanel",
  component: StickRekordboxPanel,
  parameters: { layout: "padded" },
} satisfies Meta<typeof StickRekordboxPanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};
