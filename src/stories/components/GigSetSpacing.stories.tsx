import type { Meta, StoryObj } from "@storybook/react-vite";
import { GigSetSpacing } from "../../components/GigSetSpacing";

const meta = {
  title: "Components/GigSetSpacing",
  component: GigSetSpacing,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: {
    spacing: {
      same_song: [{
        artist: "Nova",
        stem: "club dub",
        tracks: [
          { id: 1, title: "Club Dub", artist: "Nova", crate: "Friday" },
          { id: 2, title: "Club Dub (Remix)", artist: "Nova", crate: "Friday" },
        ],
      }],
      same_artist: [{
        artist: "Ivy",
        crate: "Friday",
        first: { id: 3, title: "One", artist: "Ivy", crate: "Friday" },
        second: { id: 4, title: "Two", artist: "Ivy", crate: "Friday" },
      }],
    },
  },
} satisfies Meta<typeof GigSetSpacing>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Warnings: Story = {};

export const Quiet: Story = {
  args: { spacing: { same_song: [], same_artist: [] } },
};
