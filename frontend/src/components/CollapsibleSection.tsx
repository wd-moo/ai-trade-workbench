import { useEffect, useState, type ReactNode } from "react";

type Props = {
  title: string;
  summary?: string;
  defaultOpen?: boolean;
  children: ReactNode;
};

export default function CollapsibleSection({ title, summary, defaultOpen = false, children }: Props) {
  const [open, setOpen] = useState(defaultOpen);

  useEffect(() => {
    setOpen(defaultOpen);
  }, [defaultOpen]);

  return (
    <details
      className="card collapsible"
      open={open}
      onToggle={(event) => {
        if (event.target === event.currentTarget) {
          setOpen(event.currentTarget.open);
        }
      }}
    >
      <summary>
        <span className="collapsible-title">{title}</span>
        {summary ? <span className="collapsible-summary">{summary}</span> : null}
        <span className="collapsible-caret" aria-hidden="true">▾</span>
      </summary>
      <div className="collapsible-body">{children}</div>
    </details>
  );
}
