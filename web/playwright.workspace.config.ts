import { defineConfig } from "@playwright/test";

const origin = "http://127.0.0.1:4174";

export default defineConfig({
  testDir: "./tests/workspace",
  use: { browserName: "chromium", channel: process.env.E2E_CHANNEL || undefined, baseURL: origin },
  webServer: {
    command: "npm run preview:workspace",
    url: origin + "/workspace/?example=kauniainen",
    reuseExistingServer: false,
  },
});
