import { afterEach, describe, expect, it, vi } from "vitest";

// 정적 내보내기 스위치(결정 73): STARTREND_STATIC_EXPORT=1 일 때만 output: "export" 를 더한다.
async function loadConfig(value: string | undefined) {
  if (value === undefined) delete process.env.STARTREND_STATIC_EXPORT;
  else process.env.STARTREND_STATIC_EXPORT = value;
  vi.resetModules();
  const mod = await import("../next.config");
  return mod.default as Record<string, unknown>;
}

describe("next.config — STARTREND_STATIC_EXPORT", () => {
  const saved = process.env.STARTREND_STATIC_EXPORT;

  afterEach(() => {
    if (saved === undefined) delete process.env.STARTREND_STATIC_EXPORT;
    else process.env.STARTREND_STATIC_EXPORT = saved;
  });

  it("adds output export only when the variable is exactly 1", async () => {
    const cfg = await loadConfig("1");
    expect(cfg.output).toBe("export");
  });

  it("keeps the same config as before when the variable is unset", async () => {
    const cfg = await loadConfig(undefined);
    expect("output" in cfg).toBe(false);
    expect(cfg.reactStrictMode).toBe(true);
    expect(cfg.poweredByHeader).toBe(false);
  });

  it("does not switch on for other values", async () => {
    for (const v of ["0", "true", ""]) {
      const cfg = await loadConfig(v);
      expect("output" in cfg, `value=${JSON.stringify(v)}`).toBe(false);
    }
  });
});
