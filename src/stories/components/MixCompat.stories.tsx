import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, type ReactNode } from "react";
import { MixCompat } from "../../components/MixCompat";
import type { MixCompatReply } from "../../lib/tracks/mix-compat";

const reply: MixCompatReply = {
  path: "/Music/Anchor.mp3",
  cached: true,
  built_at: 1_764_000_000,
  suggestions: [
    { asset_id: 2, path: "/Music/b.mp3", title: "Night Drive", artist: "Example", bpm: 124, key: "8A", length_ms: 300_000, score: 100, key_relation: "same", tempo_relation: "tempo", tempo_delta: 0 },
    { asset_id: 3, path: "/Music/c.mp3", title: "Slow Burn", artist: "Example", bpm: 62, key: "8B", length_ms: 280_000, score: 86, key_relation: "relative", tempo_relation: "half", tempo_delta: 0 },
    { asset_id: 4, path: "/Music/d.mp3", title: "Lift", artist: "Example", bpm: 126, key: "9A", length_ms: 260_000, score: 68, key_relation: "adjacent", tempo_relation: "tempo", tempo_delta: 1.6 },
  ],
};

function FakeServer({ children }: { children: ReactNode }) {
  useEffect(() => {
    const real = window.fetch;
    window.fetch = async () => new Response(JSON.stringify(reply), { headers: { "Content-Type": "application/json" } });
    return () => {
      window.fetch = real;
    };
  }, []);
  return <>{children}</>;
}

const meta = {
  title: "Components/MixCompat",
  component: MixCompat,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: { trackId: 1, path: "/Music/Anchor.mp3", space: "Serato Library", crate: null },
  decorators: [
    (Story) => (
      <FakeServer>
        <Story />
      </FakeServer>
    ),
  ],
} satisfies Meta<typeof MixCompat>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};
