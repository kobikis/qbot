import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/**
 * A page inside the app shell: its `<main>`, a title bar (the page's one `<h1>`, an optional
 * muted summary beside it, and actions on the right), then the body with the shell's gutters.
 */
export function Page({
  title,
  summary,
  actions,
  className,
  children,
}: {
  title: ReactNode;
  summary?: ReactNode;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <main className="min-w-0 flex-1">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-border-subtle px-4 py-[18px] md:px-gutter">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-3.5 gap-y-1">
          <h1 className="m-0 text-xl font-semibold">{title}</h1>
          {summary !== undefined && <span className="text-xs text-muted-foreground">{summary}</span>}
        </div>
        {actions !== undefined && <div className="flex flex-wrap items-center gap-2.5">{actions}</div>}
      </header>
      <div className={cn("px-4 py-6 md:px-gutter", className)}>{children}</div>
    </main>
  );
}

/** A place with nothing in it yet: what it's for, and that it's empty. */
export function EmptyPage({ title, about }: { title: string; about: string }) {
  return (
    <Page title={title}>
      <div className="flex flex-col gap-1 rounded-xl border border-dashed border-border px-6 py-10 text-center">
        <p className="m-0 text-sm text-foreground">Nothing here yet.</p>
        <p className="m-0 text-sm text-muted-foreground">{about}</p>
      </div>
    </Page>
  );
}
