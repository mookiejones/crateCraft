import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, type ReactNode } from "react";
import { CrateRelinkDialog } from "../../components/CrateRelinkDialog";
import type { CrateRelinkReply } from "../../lib/crates/crate-relink";

const preview: CrateRelinkReply = {
  ok: true,
  preview: true,
  written: false,
  space: "Serato Library",
  swap_count: 1,
  crates: [
    {
      crate: 12,
      name: "Friday",
      order: [12, 10],
      swaps: [
        {
          membership_id: 2,
          list_order: 2,
          stream_id: 10,
          title: "Night Drive",
          artist: "Ada",
          service: "Beatport",
          stream_ms: 180000,
          local_id: 11,
          local_title: "Night Drive",
          local_artist: "Ada",
          local_ms: 180500,
          reason: "exact",
          candidates: [{ id: 11, title: "Night Drive", artist: "Ada", length_ms: 180500 }],
        },
      ],
      rows: [
        {
          membership_id: 2,
          list_order: 2,
          stream_id: 10,
          title: "Night Drive",
          artist: "Ada",
          service: "Beatport",
          stream_ms: 180000,
          local_id: 11,
          local_title: "Night Drive",
          local_artist: "Ada",
          local_ms: 180500,
          reason: "exact",
          candidates: [{ id: 11, title: "Night Drive", artist: "Ada", length_ms: 180500 }],
        },
        {
          membership_id: 3,
          list_order: 3,
          stream_id: 14,
          title: "Night Drive (Club Mix)",
          artist: "Ada",
          service: "Beatport",
          stream_ms: 200000,
          local_id: null,
          local_title: null,
          local_artist: null,
          local_ms: null,
          reason: "no_match",
          candidates: [],
        },
      ],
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
  title: "Components/CrateRelinkDialog",
  component: CrateRelinkDialog,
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
} satisfies Meta<typeof CrateRelinkDialog>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Preview: Story = {};
