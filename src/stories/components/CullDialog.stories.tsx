import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, type ReactNode } from "react";
import { CullDialog } from "../../components/CullDialog";
import type { CullList } from "../../lib/crates/cull";

const preview: CullList = {
  ok: true,
  preview: true,
  written: false,
  crate: 12,
  space: "Serato Library",
  tracks: [
    {
      id: 1,
      title: "Night Drive",
      artist: "Example",
      path: "Music/night-drive.mp3",
      intro_seconds: 0,
      bars_32_seconds: 16,
      bars_32_reason: null,
      drop_seconds: 48,
      drop_reason: null,
    },
    {
      id: 2,
      title: "No Grid",
      artist: "Example",
      path: "Music/no-grid.mp3",
      intro_seconds: 0,
      bars_32_seconds: null,
      bars_32_reason: "no_bpm",
      drop_seconds: null,
      drop_reason: "no_hot_cue",
    },
  ],
};

function FakeServer({ children }: { children: ReactNode }) {
  useEffect(() => {
    const real = window.fetch;
    window.fetch = async () =>
      new Response(JSON.stringify(preview), { headers: { "Content-Type": "application/json" } });
    return () => {
      window.fetch = real;
    };
  }, []);
  return <>{children}</>;
}

const meta = {
  title: "Components/CullDialog",
  component: CullDialog,
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
  args: {
    open: true,
    space: "Serato Library",
    crate: 12,
    onClose: () => undefined,
  },
  decorators: [
    (Story) => (
      <FakeServer>
        <Story />
      </FakeServer>
    ),
  ],
} satisfies Meta<typeof CullDialog>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Preview: Story = {};
