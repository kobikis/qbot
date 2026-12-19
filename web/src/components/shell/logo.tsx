/** qbot's mark and name, as in the sidebar and over the login card. */
export function QbotMark() {
  return (
    <span aria-hidden className="flex size-[26px] shrink-0 items-center justify-center rounded-[7px] bg-primary text-primary-foreground">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
        <rect x="4" y="7" width="16" height="12" rx="3" />
        <path d="M12 3v4M9 12h.01M15 12h.01" />
      </svg>
    </span>
  );
}

export function QbotName() {
  return (
    <span className="flex items-center gap-2.5">
      <QbotMark />
      <span className="text-base font-semibold text-foreground">qbot</span>
    </span>
  );
}
