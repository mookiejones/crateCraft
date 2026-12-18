import type { Meta, StoryObj } from "@storybook/react-vite";
import { WrappedDialog } from "../../components/WrappedDialog";
import type { WrappedReport } from "../../lib/api-types";

const report: WrappedReport = {
  year: 2026,
  plays: 12,
  played_seconds: 680,
  played_time_known: 3,
  played_time_fields: [],
  gigs: 4,
  top_tracks: [{ title: "Night Drive", artist: "Ada", plays: 5 }],
  top_artists: [{ artist: "Ada", plays: 5 }],
  top_genres: [{ genre: "House", plays: 8 }],
  usual_tempo: 128,
  usual_keys: [{ key: "8A", plays: 4 }],
  first_time_plays: 2,
  first_plays: [{ title: "Night Drive", artist: "Ada" }],
  oldest: { title: "Night Drive", artist: "Ada", field: "year", value: "1972" },
  new_adds: 6,
  new_adds_played: 3,
};

const meta = {
  title: "Components/WrappedDialog",
  component: WrappedDialog,
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
  args: {
    report,
    onClose: () => undefined,
  },
} satisfies Meta<typeof WrappedDialog>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Year: Story = {};
