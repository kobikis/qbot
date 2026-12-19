import { CircleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

/** qbot's agent as the app sees it (GET /api/agent, qbot.tasks.service.AgentStatus). */
export interface AgentStatus {
  readonly state: "up" | "restarting" | "down";
  readonly problem: string | null;
  readonly waiting: number;
}

/** How often the shell asks whether the agent is back. */
const POLL_MS = 3000;

function waitingWords(waiting: number): string {
  if (waiting === 0) return "Tasks you ask wait until it's back.";
  return waiting === 1 ? "1 Task waits until it's back." : `${waiting} Tasks wait until it's back.`;
}

/** The banner's words, or undefined while the agent is up. */
export function bannerWords(status: AgentStatus): { title: string; detail: string } | undefined {
  if (status.state === "down") {
    return { title: "qbot's agent is down", detail: [status.problem, waitingWords(status.waiting)].filter(Boolean).join(" ") };
  }
  if (status.state === "restarting") return { title: "qbot's agent is restarting", detail: waitingWords(status.waiting) };
  return undefined;
}

/**
 * Over every page while qbot's agent can't run Tasks (Docker isn't running, its image is missing,
 * or it is restarting after it stopped): why, and that Tasks wait for it. Everything that needs
 * no model keeps working meanwhile.
 */
export function AgentBanner() {
  const [status, setStatus] = useState<AgentStatus>();
  useEffect(() => {
    let live = true;
    const check = () =>
      api<AgentStatus>("/api/agent").then(
        (next) => live && setStatus(next),
        () => undefined,
      );
    void check();
    const timer = window.setInterval(() => void check(), POLL_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, []);
  const words = status === undefined ? undefined : bannerWords(status);
  if (words === undefined) return null;
  return (
    <div role="status" aria-label={words.title} className="flex items-start gap-2 border-b border-border bg-card px-4 py-2.5 text-sm md:px-gutter">
      <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-needs-you" />
      <p className="m-0">
        <span className="font-medium">{words.title}.</span> <span className="text-muted-foreground">{words.detail}</span>
      </p>
    </div>
  );
}
