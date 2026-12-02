import type { NextConfig } from "next";

// 데이터는 빌드 때 서버 컴포넌트에서만 읽는다(NFR-6) — 클라이언트 번들에는 화면에 필요한 행만 간다.
// 정적 내보내기(결정 73): Cloudflare Workers Static Assets 로 올릴 때만 STARTREND_STATIC_EXPORT=1 로 켠다.
// 그 밖(Vercel 등)에서는 이 키가 없으므로 설정이 예전과 똑같다.
const staticExport = process.env.STARTREND_STATIC_EXPORT === "1";

const config: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  ...(staticExport ? { output: "export" as const } : {}),
};

export default config;
