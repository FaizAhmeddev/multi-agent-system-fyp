import base from "./playwright.config.ts";
import { defineConfig } from "@playwright/test";
export default defineConfig({ ...base, testDir: "/home/claude/am/frontend/e2e",
  projects: [{ name: "chromium", use: { ...(base.projects![0].use as object), channel: "chrome" } }] });
