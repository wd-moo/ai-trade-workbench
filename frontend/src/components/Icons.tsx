import type { ReactNode } from "react";

const paths: Record<string, ReactNode> = {
  overview: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
    </>
  ),
  profile: (
    <>
      <path d="M5 4h10l4 4v12H5z" />
      <path d="M15 4v4h4" />
      <path d="M8 12h8M8 16h6" />
    </>
  ),
  leads: (
    <>
      <path d="M4 6h16M4 12h16M4 18h10" />
    </>
  ),
  contacts: (
    <>
      <circle cx="12" cy="8" r="3" />
      <path d="M5 19c1.5-3 4-4.5 7-4.5S17.5 16 19 19" />
    </>
  ),
  pipeline: (
    <>
      <path d="M4 7h6v4H4zM14 13h6v4h-6z" />
      <path d="M10 9h4M12 9v6" />
    </>
  ),
  research: (
    <>
      <circle cx="11" cy="11" r="6" />
      <path d="M16 16l4 4" />
    </>
  ),
  outreach: (
    <>
      <rect x="3" y="6" width="18" height="12" rx="1.5" />
      <path d="M3 8l9 6 9-6" />
    </>
  ),
  inquiry: (
    <>
      <path d="M4 5h16v10H8l-4 4z" />
      <path d="M8 9h8M8 12h5" />
    </>
  ),
  quote: (
    <>
      <rect x="5" y="3" width="14" height="18" rx="1.5" />
      <path d="M8 8h8M8 12h8M8 16h5" />
    </>
  ),
  crm: (
    <>
      <path d="M4 19V9l4-3 4 3 4-3 4 3v10" />
      <path d="M8 19v-5h8v5" />
    </>
  ),
  samples: (
    <>
      <path d="M4 8l8-4 8 4-8 4-8-4z" />
      <path d="M4 8v8l8 4 8-4V8" />
      <path d="M12 12v8" />
    </>
  ),
  followup: (
    <>
      <rect x="4" y="5" width="16" height="15" rx="1.5" />
      <path d="M8 3v4M16 3v4M4 10h16" />
      <path d="M8 14h3M13 14h3M8 17h8" />
    </>
  ),
  suppression: (
    <>
      <circle cx="12" cy="12" r="8" />
      <path d="M7 7l10 10" />
    </>
  ),
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4" />
    </>
  ),
  collapse: <path d="M15 6l-6 6 6 6" />,
  expand: <path d="M9 6l6 6-6 6" />,
};

export default function Icon({ name }: { name: string }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" aria-hidden="true">
      {paths[name] || paths.overview}
    </svg>
  );
}
