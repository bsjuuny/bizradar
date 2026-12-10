"use server";

import { redirect } from "next/navigation";
import { createClient } from "@/lib/supabase/server";
import { requireUser } from "@/lib/dal";

export type OnboardingActionState = { error?: string } | undefined;

const SIZE_BANDS = ["1-5", "6-10", "11-20", "21-50", "51+"] as const;

export async function createCompany(
  _prevState: OnboardingActionState,
  formData: FormData,
): Promise<OnboardingActionState> {
  await requireUser();

  const name = String(formData.get("name") ?? "").trim();
  const sizeBand = String(formData.get("size_band") ?? "");
  const industry = String(formData.get("industry") ?? "").trim() || null;
  const region = String(formData.get("region") ?? "").trim() || null;
  const businessType = String(formData.get("business_type") ?? "").trim() || null;
  const foundedYearRaw = String(formData.get("founded_year") ?? "").trim();
  const foundedYear = foundedYearRaw ? Number(foundedYearRaw) : null;

  if (!name) return { error: "회사명을 입력해주세요." };
  if (!SIZE_BANDS.includes(sizeBand as (typeof SIZE_BANDS)[number])) {
    return { error: "직원 규모를 선택해주세요." };
  }
  if (
    foundedYear !== null &&
    (!Number.isInteger(foundedYear) || foundedYear < 1900 || foundedYear > 2100)
  ) {
    return { error: "설립연도를 올바르게 입력해주세요." };
  }

  const supabase = await createClient();

  // Company and owner membership are created together by a database function: users
  // have no direct INSERT on either table (see the company_onboarding_rpc migration).
  // New companies start PENDING and are gated to /dashboard + /settings
  // (apps/web/src/proxy.ts) until a BizRadar operator approves them.
  const { error } = await supabase.rpc("create_company", {
    p_name: name,
    p_size_band: sizeBand,
    p_industry: industry,
    p_region: region,
    p_business_type: businessType,
    p_founded_year: foundedYear,
  });

  if (error) {
    return { error: "회사 생성에 실패했습니다. 잠시 후 다시 시도해주세요." };
  }

  redirect("/dashboard");
}
