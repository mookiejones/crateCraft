import type { Meta, StoryObj } from "@storybook/react-vite";
import { ThemeProvider } from "@mui/material/styles";
import { NeverExportPanel } from "../../components/NeverExportPanel";
import { createAppTheme } from "../../lib/ui/mui-theme";

function Host() {
  return (
    <ThemeProvider theme={createAppTheme("serato-like")}>
      <div data-colorway="serato-like">
        <NeverExportPanel />
      </div>
    </ThemeProvider>
  );
}

const meta = {
  title: "Components/NeverExportPanel",
  parameters: { layout: "padded" },
  tags: ["autodocs"],
  render: () => <Host />,
} satisfies Meta;

export default meta;
type Story = StoryObj<typeof meta>;

export const Empty: Story = {};
