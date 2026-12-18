import type { Meta, StoryObj } from "@storybook/react-vite";
import { CloudDownloadControls } from "../../components/CloudDownloadControls";

const meta = {
  title: "Components/CloudDownloadControls",
  component: CloudDownloadControls,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: {
    idPrefix: "cloud",
    count: 2,
    paths: ["/Music/cloud-a.mp3", "/Music/cloud-b.mp3"],
    optimizeWarning: true,
  },
} satisfies Meta<typeof CloudDownloadControls>;

export default meta;
type Story = StoryObj<typeof meta>;

/** Two cloud-only tracks, Download, and the Optimize Mac Storage note. */
export const Ready: Story = {};

/** No cloud-only tracks, so Download stays hidden. */
export const NoTracks: Story = {
  args: { count: 0, paths: [], optimizeWarning: false },
};
