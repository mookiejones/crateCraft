import type { Meta, StoryObj } from "@storybook/react-vite";
import { CrateProvider } from "../../containers/CrateContext";
import { crateValue } from "../../lib/storybook/fixtures";
import { PinnedCrates } from "../../pages/PinnedCrates";

type PinnedStoryArgs = { pinnedCount: number; selectFirst: boolean };

const names = ["Tonight", "Warmup", "Do not play", "Peak time"];

function Host({ pinnedCount, selectFirst }: PinnedStoryArgs) {
  const pinned = names.slice(0, pinnedCount).map((name, index) => ({
    id: index + 10,
    name,
    color: index === 0 ? 0xcc0000 : null,
    count: 12 + index,
    selected: selectFirst && index === 0,
  }));
  return (
    <CrateProvider value={crateValue({ pinned, activePinned: selectFirst && pinned.length > 0 })}>
      <div className="rail" style={{ width: 240 }}>
        <PinnedCrates />
      </div>
    </CrateProvider>
  );
}

const meta = {
  title: "Pages/PinnedCrates",
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  args: { pinnedCount: 3, selectFirst: true },
  argTypes: {
    pinnedCount: { control: { type: "range", min: 0, max: 4, step: 1 } },
    selectFirst: { control: "boolean" },
  },
  render: (args) => <Host {...args} />,
} satisfies Meta<PinnedStoryArgs>;

export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};

export const NothingPinned: Story = {
  args: { pinnedCount: 0 },
};
