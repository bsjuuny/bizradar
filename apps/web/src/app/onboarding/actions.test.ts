// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from "vitest";

const rpc = vi.fn();
const from = vi.fn();

vi.mock("@/lib/supabase/server", () => ({ createClient: async () => ({ rpc, from }) }));
vi.mock("@/lib/dal", () => ({ requireUser: async () => ({ id: "user-1" }) }));
vi.mock("next/navigation", () => ({
  redirect: (path: string) => {
    throw new Error(`redirect:${path}`);
  },
}));

const { createCompany } = await import("./actions");

function form(values: Record<string, string>): FormData {
  const data = new FormData();
  for (const [key, value] of Object.entries(values)) data.set(key, value);
  return data;
}

describe("createCompany", () => {
  beforeEach(() => {
    rpc.mockReset();
    from.mockReset();
  });

  it("onboards through create_company without writing the tables directly", async () => {
    rpc.mockResolvedValue({ error: null });

    await expect(
      createCompany(undefined, form({ name: " 회사 ", size_band: "1-5" })),
    ).rejects.toThrow("redirect:/dashboard");

    expect(rpc).toHaveBeenCalledWith("create_company", {
      p_name: "회사",
      p_size_band: "1-5",
      p_industry: null,
      p_region: null,
      p_business_type: null,
      p_founded_year: null,
    });
    expect(from).not.toHaveBeenCalled();
  });

  it("does not show database error text to the user", async () => {
    rpc.mockResolvedValue({ error: { message: "relation companies violates something" } });

    const state = await createCompany(undefined, form({ name: "회사", size_band: "1-5" }));

    expect(state?.error).toBe("회사 생성에 실패했습니다. 잠시 후 다시 시도해주세요.");
  });
});
