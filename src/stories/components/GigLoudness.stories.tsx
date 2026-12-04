import type { Meta, StoryObj } from "@storybook/react-vite";
import { GigLoudness } from "../../components/GigLoudness";
import { GigStateProvider } from "../../containers/GigContext";
import { gigValue } from "../../lib/storybook/fixtures";

const meta = {
  title: "Components/GigLoudness",
  component: GigLoudness,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: {
    loudness: {
      median: -9.4,
      measured: 11,
      unmeasured: 2,
      unreadable: 0,
      gap: 6,
      outliers: [{ path: "/Music/quiet.wav", title: "Quiet Intro Edit", artist: "Example", lufs: -18.1, gap: -8.7 }],
      structure: null,
    },
  },
  decorators: [
    (Story) => (
      <GigStateProvider value={gigValue()}>
        <Story />
      </GigStateProvider>
    ),
  ],
} satisfies Meta<typeof GigLoudness>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Outlier: Story = {};

export const NotMeasured: Story = {
  args: { loudness: { median: null, measured: 0, unmeasured: 9, unreadable: 0, gap: 6, outliers: [], structure: null } },
};
