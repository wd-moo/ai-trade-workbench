import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { Completeness } from "../types";

type Props = {
  profileId?: number | null;
  completeness?: Completeness | null;
};

export default function CompletenessBanner({ profileId, completeness }: Props) {
  const warnings = completeness?.warnings || [];
  const storageKey = useMemo(() => {
    const fields = (completeness?.missing || []).join(",");
    return `haiyu-soft-warn-${profileId || "none"}-${fields}`;
  }, [profileId, completeness?.missing]);
  const [closed, setClosed] = useState(false);

  useEffect(() => {
    try {
      setClosed(localStorage.getItem(storageKey) === "1");
    } catch {
      setClosed(false);
    }
  }, [storageKey]);

  if (!profileId || warnings.length === 0 || closed) return null;

  return (
    <div className="soft-warn">
      <div>
        <strong>当前品类还可以更完整</strong>
        <p>这些信息会影响精准度，但不阻止找客、清洗、抓取、分级或生成草稿。</p>
        <ul>
          {warnings.map((item) => (
            <li key={item.field}>
              {item.message}
              {item.affects ? <span className="muted">（影响：{item.affects}）</span> : null}
            </li>
          ))}
        </ul>
        <Link to="/profiles">去补全档案</Link>
      </div>
      <button
        type="button"
        onClick={() => {
          setClosed(true);
          try {
            localStorage.setItem(storageKey, "1");
          } catch {
            /* ignore */
          }
        }}
      >
        忽略
      </button>
    </div>
  );
}
