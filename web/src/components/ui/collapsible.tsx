import { ChevronRight, ChevronsDownUp, ChevronsUpDown } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/**
 * A card's header as the button that opens and closes it (qbot#40): `aria-expanded`, and Enter or
 * Space from the keyboard, as any button. What it opens is the element `controls` names, shown
 * with `hidden={!open}`.
 */
export function CollapseToggle({
  open,
  onOpenChange,
  controls,
  className,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  controls: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={controls}
      onClick={() => onOpenChange(!open)}
      className={cn(
        "-mx-1 flex min-w-0 cursor-pointer items-start gap-1.5 rounded-md px-1 text-left outline-none hover:bg-accent/50 focus-visible:ring-[3px] focus-visible:ring-ring/50",
        className,
      )}
    >
      <ChevronRight aria-hidden className={cn("mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-90")} />
      {children}
    </button>
  );
}

/** Collapse all and Expand all, at the top of a list of cards. */
export function CollapseAll({ onCollapseAll, onExpandAll, className }: { onCollapseAll: () => void; onExpandAll: () => void; className?: string }) {
  return (
    <div className={cn("flex flex-wrap justify-end gap-2", className)}>
      <Button size="xs" variant="ghost" onClick={onCollapseAll}>
        <ChevronsDownUp aria-hidden />
        Collapse all
      </Button>
      <Button size="xs" variant="ghost" onClick={onExpandAll}>
        <ChevronsUpDown aria-hidden />
        Expand all
      </Button>
    </div>
  );
}
