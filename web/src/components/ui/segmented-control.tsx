
import { useId } from "react";
import { cn } from "@/lib/utils";

export interface SegmentedChoice<V extends string> {
  readonly value: V;
  readonly label: string;
  /** A line under the label, read with it. */
  readonly hint?: string;
}

/**
 * One of a few choices side by side, as a radio group: the Theme chooser.
 * Name it with `label`, or with
 * `labelledBy` when a visible label names it. In a disabled fieldset it
 * looks locked like a disabled button, still showing the choice made.
 * With no `value`, nothing is chosen yet.
 */
export function SegmentedControl<V extends string>({
  choices,
  value,
  onChange,
  label,
  labelledBy,
}: {
  choices: readonly SegmentedChoice<V>[];
  value: V | undefined;
  onChange: (value: V) => void;
  label?: string;
  labelledBy?: string;
}) {
  const id = useId();
  return (
    <div
      role="radiogroup"
      {...(label !== undefined && { "aria-label": label })}
      {...(labelledBy !== undefined && { "aria-labelledby": labelledBy })}
      className="flex w-fit flex-wrap rounded-lg border border-border bg-popover p-[3px] has-[:disabled]:border-border-subtle has-[:disabled]:bg-muted"
    >
      {choices.map((choice) => (
        <button
          key={choice.value}
          type="button"
          role="radio"
          aria-checked={value === choice.value}
          {...(choice.hint !== undefined && {
            "aria-describedby": `${id}-${choice.value}`,
          })}
          onClick={() => onChange(choice.value)}
          className={cn(
            "rounded-md bg-transparent px-3 text-sm text-muted-foreground hover:text-foreground disabled:cursor-not-allowed disabled:hover:text-muted-foreground",
            choice.hint === undefined ? "h-7" : "flex h-auto flex-col items-start py-1.5 text-left",
            value === choice.value && "bg-accent font-medium text-foreground disabled:bg-card disabled:text-muted-foreground disabled:hover:text-muted-foreground",
          )}
        >
          {choice.label}
          {choice.hint !== undefined && (
            <span id={`${id}-${choice.value}`} className="text-2xs font-normal text-muted-foreground">
              {choice.hint}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}
