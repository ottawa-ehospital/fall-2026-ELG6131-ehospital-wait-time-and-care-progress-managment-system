import type { NextConfig } from "next";

// The old /chat/voice rewrite is gone: the frontend calls the backend at
// NEXT_PUBLIC_API_BASE_URL directly.
const nextConfig: NextConfig = {};

export default nextConfig;
