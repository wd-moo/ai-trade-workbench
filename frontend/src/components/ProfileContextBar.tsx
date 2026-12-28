import { useOutletContext } from "react-router-dom";
import { profileSubtitle, profileTitle } from "../profileLabel";
import type { Profile } from "../types";

export type ProfileCtx = {
  profiles?: Profile[];
  currentProfileId?: number | null;
  switchProfile?: (id: number) => Promise<void>;
  openCreateCategory?: () => void;
};

type Props = {
  label?: string;
  hint?: string;
  /** 受控模式：不切换全局当前客户画像，只回传选择。 */
  value?: number | null;
  onSelect?: (id: number | null) => void;
  noneLabel?: string;
  showCreate?: boolean;
};

export default function ProfileContextBar({
  label = "当前客户画像",
  hint,
  value,
  onSelect,
  noneLabel,
  showCreate = true,
}: Props) {
  const ctx = useOutletContext<ProfileCtx>() || {};
  const profiles = ctx.profiles || [];
  const controlled = onSelect !== undefined;
  const selected = controlled ? value ?? null : ctx.currentProfileId ?? null;
  const current = profiles.find((item) => item.id === selected) || null;

  function change(raw: string) {
    const id = raw ? Number(raw) : null;
    if (controlled) {
      onSelect?.(id);
    } else if (id !== null) {
      ctx.switchProfile?.(id).catch(() => undefined);
    }
  }

  return (
    <div className="profile-context-bar">
      <label>
        <span className="muted">{label}</span>
        <select value={selected ?? ""} onChange={(event) => change(event.target.value)}>
          {noneLabel !== undefined ? <option value="">{noneLabel}</option> : null}
          {noneLabel === undefined && profiles.length === 0 ? (
            <option value="">还没有客户画像</option>
          ) : null}
          {profiles.map((profile) => (
            <option key={profile.id} value={profile.id}>
              {profileTitle(profile)}
            </option>
          ))}
        </select>
      </label>
      {current && profileSubtitle(current) ? <em className="muted">{profileSubtitle(current)}</em> : null}
      {hint ? <span className="muted">{hint}</span> : null}
      {showCreate ? (
        <button type="button" onClick={() => ctx.openCreateCategory?.()}>
          + 新增客户画像
        </button>
      ) : null}
    </div>
  );
}
