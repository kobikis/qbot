/** qbot's mark and name, as in the sidebar and over the login card. */
export function QbotMark() {
  return (
    <img
      src="/qbot-icon-128.png"
      alt=""
      aria-hidden
      width={26}
      height={26}
      className="size-[26px] shrink-0 rounded-[7px]"
    />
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
