import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, type ReactNode } from "react";
import { AutoCuesDialog } from "../../components/AutoCuesDialog";
import type { AutoCuesReply } from "../../lib/crates/auto-cues";

const preview: AutoCuesReply = {
  crate: 12,
  ready: 2,
  limit: 200,
  template: ["Start", "+16 bars", "+32 bars", "Last 32 bars"],
  counts: {
    ready: 2,
    has_cues: 1,
    no_beatgrid: 1,
    too_short: 0,
    missing: 0,
    unsupported: 0,
    corrupt: 0,
    protected: 0,
  },
  tracks: [
    {
      id: 1,
      name: "Night Drive",
      artist: "Example",
      status: "ready",
      cues: [
        { index: 0, start_ms: 500, name: "Start", color: "#C02626" },
        { index: 1, start_ms: 32_500, name: "+16 bars", color: "#F8821A" },
        { index: 2, start_ms: 64_500, name: "+32 bars", color: "#173BA2" },
        { index: 3, start_ms: 234_500, name: "Last 32 bars", color: "#FAC313" },
      ],
    },
    {
      id: 2,
      name: "Warm Up",
      artist: "Example",
      status: "ready",
      cues: [{ index: 0, start_ms: 120, name: "Start", color: "#C02626" }],
    },
    { id: 3, name: "Hand cued", artist: "Example", status: "has_cues", cues: [] },
    { id: 4, name: "No grid", artist: "Example", status: "no_beatgrid", cues: [] },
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
  title: "Components/AutoCuesDialog",
  component: AutoCuesDialog,
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
  args: { open: true, space: "Serato Library", crate: 12, onClose: () => undefined },
  decorators: [
    (Story) => (
      <FakeServer>
        <Story />
      </FakeServer>
    ),
  ],
} satisfies Meta<typeof AutoCuesDialog>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Preview: Story = {};
