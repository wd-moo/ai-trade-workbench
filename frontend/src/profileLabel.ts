import type { Profile } from "./types";

export function profileTitle(profile: Pick<Profile, "name"> | null | undefined): string {
  return (profile?.name || "").trim() || "未命名客户画像";
}

export function profileSubtitle(profile: Pick<Profile, "company_name" | "is_seed"> | null | undefined): string {
  const company = (profile?.company_name || "").trim();
  if (company) return company;
  if (profile?.is_seed) return "示例";
  return "";
}

export function profileOptionLabel(profile: Pick<Profile, "name" | "company_name">): string {
  const name = profileTitle(profile);
  const company = (profile.company_name || "").trim();
  return company ? `${name} · ${company}` : name;
}
