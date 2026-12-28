import { useEffect, useMemo, useRef, useState } from "react";

export interface MultiSelectOption {
  value: string;
  label: string;
  shortLabel?: string;
  description?: string;
  badgeText?: string;
  badgeTone?: "ok" | "warn" | "muted";
  disabled?: boolean;
}

type Props = {
  options: MultiSelectOption[];
  selected: string[];
  onChange: (next: string[]) => void;
  placeholder?: string;
  searchPlaceholder?: string;
  maxVisibleChips?: number;
  searchable?: boolean;
  selectAllLabel?: string;
};

export default function MultiSelectDropdown({
  options,
  selected,
  onChange,
  placeholder = "请选择（支持多选）",
  searchPlaceholder = "搜索筛选项…",
  maxVisibleChips = 2,
  searchable = true,
  selectAllLabel = "全选可用",
}: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    function handleOutside(event: MouseEvent) {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, [open]);

  const optionMap = useMemo(() => {
    const map = new Map<string, MultiSelectOption>();
    for (const opt of options) map.set(opt.value, opt);
    return map;
  }, [options]);

  const filteredOptions = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter(
      (opt) =>
        opt.label.toLowerCase().includes(q) ||
        (opt.shortLabel || "").toLowerCase().includes(q) ||
        opt.value.toLowerCase().includes(q) ||
        (opt.description || "").toLowerCase().includes(q),
    );
  }, [options, query]);

  const selectableValues = useMemo(
    () => options.filter((opt) => !opt.disabled).map((opt) => opt.value),
    [options],
  );

  function toggleValue(val: string, disabled?: boolean) {
    if (disabled) return;
    if (selected.includes(val)) {
      onChange(selected.filter((item) => item !== val));
    } else {
      onChange([...selected, val]);
    }
  }

  function selectAll() {
    onChange(selectableValues);
  }

  function clearAll() {
    onChange([]);
  }

  const visibleSelected = selected.slice(0, maxVisibleChips);
  const hiddenCount = Math.max(0, selected.length - visibleSelected.length);

  return (
    <div className="ms-dropdown" ref={rootRef}>
      <button
        type="button"
        className={`ms-trigger ${open ? "is-open" : ""}`}
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
      >
        <span className="ms-trigger-values">
          {selected.length === 0 ? (
            <span className="ms-placeholder">{placeholder}</span>
          ) : (
            <>
              {visibleSelected.map((val) => {
                const opt = optionMap.get(val);
                const text = opt?.shortLabel || opt?.label || val;
                return (
                  <span className="ms-chip" key={val} title={opt?.label || val}>
                    {text}
                  </span>
                );
              })}
              {hiddenCount > 0 ? (
                <span className="ms-chip ms-chip-more" title={selected.map((v) => optionMap.get(v)?.label || v).join("、")}>
                  +{hiddenCount}
                </span>
              ) : null}
            </>
          )}
        </span>
        <span className="ms-caret">{open ? "▴" : "▾"}</span>
      </button>

      {open ? (
        <div className="ms-menu" role="listbox" aria-multiselectable="true">
          <div className="ms-menu-toolbar">
            {searchable ? (
              <input
                className="ms-menu-search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={searchPlaceholder}
              />
            ) : (
              <span className="muted" style={{ fontSize: 12 }}>
                已选 {selected.length} 项
              </span>
            )}
            <div className="ms-menu-actions">
              <button type="button" className="ms-action-btn" onClick={selectAll}>
                {selectAllLabel}
              </button>
              <button type="button" className="ms-action-btn" onClick={clearAll}>
                清空
              </button>
            </div>
          </div>

          <div className="ms-options-list">
            {filteredOptions.length === 0 ? (
              <div className="muted" style={{ padding: "12px", textAlign: "center" }}>
                无匹配选项
              </div>
            ) : (
              filteredOptions.map((opt) => {
                const checked = selected.includes(opt.value);
                return (
                  <label
                    key={opt.value}
                    className={`ms-option ${opt.disabled ? "is-disabled" : ""}`}
                    onClick={(e) => {
                      if (opt.disabled) e.preventDefault();
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={opt.disabled}
                      onChange={() => toggleValue(opt.value, opt.disabled)}
                    />
                    <div className="ms-option-body">
                      <div className="ms-option-title">
                        <span>{opt.label}</span>
                        {opt.badgeText ? (
                          <span
                            className={`tag ${
                              opt.badgeTone === "ok"
                                ? "ok"
                                : opt.badgeTone === "warn"
                                  ? "warn"
                                  : ""
                            }`}
                            style={{ margin: 0 }}
                          >
                            {opt.badgeText}
                          </span>
                        ) : null}
                      </div>
                      {opt.description ? <div className="ms-option-desc">{opt.description}</div> : null}
                    </div>
                  </label>
                );
              })
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
