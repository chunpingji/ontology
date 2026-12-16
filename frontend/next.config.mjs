const backend = process.env.WORKBENCH_API_URL || "http://127.0.0.1:8000";
export default {
  turbopack: { root: import.meta.dirname },
  devIndicators: false,
  experimental: {
    proxyClientMaxBodySize: "130mb",
    // A generation request now includes Qwen extraction and a sequence of type checks.
    proxyTimeout: (2 * Number(process.env.MODEL_TIMEOUT || 180) + 15) * 1000,
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: backend + "/api/:path*" }];
  },
};
