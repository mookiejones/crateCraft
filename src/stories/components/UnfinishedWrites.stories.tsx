import type { Meta, StoryObj } from "@storybook/react-vite";
import { UnfinishedWrites } from "../../components/UnfinishedWrites";

const meta = {
  title: "Components/UnfinishedWrites",
  component: UnfinishedWrites,
  parameters: { layout: "padded" },
} satisfies Meta<typeof UnfinishedWrites>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Empty: Story = {};
