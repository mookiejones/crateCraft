import type { Meta, StoryObj } from "@storybook/react-vite";
import { WavePreview } from "../../components/WavePreview";

const meta = {
  title: "Components/WavePreview",
  component: WavePreview,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: { trackId: 1, name: "Night Drive", space: "Serato Library", lengthMs: 240_000 },
  decorators: [
    (Story) => (
      <div style={{ width: 120 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof WavePreview>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Hover or focus loads the cached thumbnail; without a server it stays a line. */
export const Default: Story = {};
