import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, type ReactNode } from "react";
import { VenueRepeatDialog } from "../../components/VenueRepeatDialog";

function FakeServer({ children }: { children: ReactNode }) {
  useEffect(() => {
    const real = window.fetch;
    window.fetch = async (input) => {
      const url = String(input);
      if (url.startsWith("/api/venue-repeat")) {
        return new Response(
          JSON.stringify({
            venues: ["Thekla"],
            repeats: [
              {
                id: 1,
                name: "Night Drive",
                artist: "Example",
                last_played: "2026-12-01",
              },
            ],
            fresh: [{ id: 2, name: "Harbor", artist: "Example", last_played: null }],
            fresh_count: 1,
            snapshot_id: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return real(input);
    };
    return () => {
      window.fetch = real;
    };
  }, []);
  return <>{children}</>;
}

const meta = {
  title: "Components/VenueRepeatDialog",
  component: VenueRepeatDialog,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: {
    open: true,
    space: "Serato Library",
    crate: 12,
    onClose: () => {},
  },
  decorators: [
    (Story) => (
      <FakeServer>
        <Story />
      </FakeServer>
    ),
  ],
} satisfies Meta<typeof VenueRepeatDialog>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Open: Story = {};
