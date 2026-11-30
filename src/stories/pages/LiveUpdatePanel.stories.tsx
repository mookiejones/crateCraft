import type { Meta, StoryObj } from "@storybook/react-vite";
import type { LiveUpdatePlan } from "../../lib/api-types";
import { LiveUpdatePanel } from "../../pages/LiveUpdatePanel";

const report: LiveUpdatePlan = {
  checked: 3,
  heavy: 1,
  heavy_rules: 8,
  heavy_matches: 1000,
  crates: [
    {
      id: 8,
      name: "Warmup",
      path: "Friday / Warmup",
      live_updates: true,
      rule_count: 8,
      match_count: 1200,
      heavy: true,
      toggleable: true,
    },
    {
      id: 9,
      name: "Quiet",
      path: "Quiet",
      live_updates: false,
      rule_count: 1,
      match_count: 12,
      heavy: false,
      toggleable: true,
    },
    {
      id: 10,
      name: "Late",
      path: "Late",
      live_updates: null,
      rule_count: null,
      match_count: 0,
      heavy: false,
      toggleable: false,
    },
  ],
};

const meta = {
  title: "Pages/LiveUpdatePanel",
  component: LiveUpdatePanel,
  parameters: { layout: "padded" },
  tags: ["autodocs"],
} satisfies Meta<typeof LiveUpdatePanel>;

export default meta;

type Story = StoryObj<typeof meta>;

export const Listed: Story = {
  args: {
    payload: report,
    selected: new Set([8]),
    pending: null,
    writable: true,
    onToggle: () => undefined,
  },
};

export const ConfirmOff: Story = {
  args: {
    payload: report,
    selected: new Set([8]),
    pending: false,
    writable: true,
    onToggle: () => undefined,
  },
};
