import type { Meta, StoryObj } from "@storybook/react-vite";
import { KeyTimeline } from "../../components/KeyTimeline";

const meta = {
  title: "Components/KeyTimeline",
  component: KeyTimeline,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: { trackId: 1, space: "Serato Library", seratoKey: "8B" },
} satisfies Meta<typeof KeyTimeline>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Before Show key changes; nothing is fetched until the button is pressed. */
export const NotAnalysed: Story = {};
