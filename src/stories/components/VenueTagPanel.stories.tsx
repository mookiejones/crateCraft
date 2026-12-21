import type { Meta, StoryObj } from "@storybook/react-vite";
import { useEffect, type ReactNode } from "react";
import { VenueTagPanel } from "../../components/VenueTagPanel";
import { HistoryProvider } from "../../containers/HistoryContext";
import {
  historyStoryArgs,
  historyValueFromArgs,
} from "../../lib/storybook/args";

function FakeServer({ children }: { children: ReactNode }) {
  useEffect(() => {
    const real = window.fetch;
    window.fetch = async (input) => {
      const url = String(input);
      if (url.startsWith("/api/venue-repeat")) {
        return new Response(
          JSON.stringify({
            sessions: [
              {
                id: 4,
                name: "Friday",
                venue: null,
                tagged: false,
                suggested_venue: "Thekla",
              },
            ],
            venues: ["Thekla"],
            bookings: [{ venue: "Thekla", date: "2026-12-01" }],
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
  title: "Components/VenueTagPanel",
  component: VenueTagPanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  decorators: [
    (Story) => (
      <FakeServer>
        <HistoryProvider value={historyValueFromArgs(historyStoryArgs)}>
          <Story />
        </HistoryProvider>
      </FakeServer>
    ),
  ],
} satisfies Meta<typeof VenueTagPanel>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Untagged: Story = {};
