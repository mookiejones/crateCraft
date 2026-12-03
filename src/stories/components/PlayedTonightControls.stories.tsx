import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, type ReactNode } from "react";
import { PlayedTonightControls, PlayedTonightMark } from "../../components/PlayedTonightControls";
import { replacePlayedTonight, resetPlayedTonight } from "../../lib/played-tonight";

function Marked({ children }: { children: ReactNode }) {
  useEffect(() => {
    replacePlayedTonight({ ids: [4, 5], overlay: [4, 5], canUndo: true });
    return () => {
      resetPlayedTonight();
    };
  }, []);
  return <>{children}</>;
}

const meta = {
  title: "Components/PlayedTonightControls",
  component: PlayedTonightControls,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: { trackId: 4, variant: "detail" },
} satisfies Meta<typeof PlayedTonightControls>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Unmarked: Story = {};

export const MarkedDetail: Story = {
  decorators: [
    (Story) => (
      <Marked>
        <Story />
      </Marked>
    ),
  ],
};

export const Player: Story = {
  args: { variant: "bar" },
  decorators: [
    (Story) => (
      <Marked>
        <Story />
      </Marked>
    ),
  ],
};

export const ListMark: Story = {
  render: () => (
    <Marked>
      <PlayedTonightMark trackId={4} />
    </Marked>
  ),
};
