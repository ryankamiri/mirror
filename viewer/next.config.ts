import type { NextConfig } from "next";
const config: NextConfig = {
  poweredByHeader: false,
  agentRules: false,
  turbopack: { root: process.cwd() },
  outputFileTracingExcludes: {
    "*": ["**/runs/**/*", "**/.local/**/*", "**/.env*"],
  },
};
export default config;
