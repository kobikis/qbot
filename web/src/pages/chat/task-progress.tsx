import { Circle, CircleCheck, LoaderCircle } from "lucide-react";
import { inProgress, planCount, stepsSummary } from "./progress";
import type { PlanItem, Task } from "./tasks";

const PLAN_STATUS: Record<PlanItem["status"], string> = { completed: "done", in_progress: "in progress", pending: "to do" };

/**
 * What a Task is doing, under the Owner's question (ported from software-factory #265): while it
 * works, its latest step and its Plan; once it ends, its steps folded into one line ("12 steps,
 * 2m 05s") that opens to show them. Everything here is plain text.
 */
export function TaskProgress({ task }: { task: Task }) {
  const latest = task.steps.at(-1)?.text;
  if (inProgress(task)) {
    return (
      <>
        {latest !== undefined && (
          <p data-testid="task-step" className="m-0 truncate text-xs text-working">
            {latest}
          </p>
        )}
        {task.plan.length > 0 && <Plan task={task} />}
      </>
    );
  }
  if (task.stepCount === 0) return null;
  return (
    <details data-testid="task-steps" className="text-xs text-muted-foreground">
      <summary className="cursor-pointer py-1 select-none">{stepsSummary(task)}</summary>
      <ol className="mt-1 mb-0 flex list-decimal flex-col gap-0.5 pl-5">
        {task.steps.map((step, index) => (
          <li key={`${index}:${step.at}`}>{step.text}</li>
        ))}
      </ol>
      {task.plan.length > 0 && <Plan task={task} />}
    </details>
  );
}

/** The Plan: each step with an icon and, for a screen reader, where it is. */
function Plan({ task }: { task: Task }) {
  return (
    <ul aria-label={`Plan, ${planCount(task) ?? ""}`} className="m-0 mt-1 flex list-none flex-col gap-0.5 p-0 text-xs">
      {task.plan.map((item, index) => (
        <li key={`${index}:${item.text}`} className="flex items-center gap-1.5">
          {item.status === "completed" ? (
            <CircleCheck aria-hidden className="size-3.5 shrink-0 text-done" />
          ) : item.status === "in_progress" ? (
            <LoaderCircle aria-hidden className="size-3.5 shrink-0 text-working motion-safe:animate-spin" />
          ) : (
            <Circle aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
          )}
          <span className="sr-only">{PLAN_STATUS[item.status]}</span>
          {item.text}
        </li>
      ))}
    </ul>
  );
}
