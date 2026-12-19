import { CircleAlert } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useNavigate } from "react-router";
import { Page } from "@/components/shell/page";
import { Markdown, webLink } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { costBreakdown, costLine } from "./cost";
import { MessageFiles, sentFiles } from "./message-files";
import { inProgress, statusLine } from "./progress";
import { canSaveAsSkill, SaveAsSkill, SkillOfferBox, type SkillChat } from "./skill-actions";
import { TaskProgress } from "./task-progress";
import { isCommandReply, type CommandReply, type Task } from "./tasks";

/** Follows a working Task over SSE until it ends, calling `onTask` with each new view of it. */
function follow(id: string, onTask: (task: Task) => void): () => void {
  const source = new EventSource(`/api/tasks/${encodeURIComponent(id)}/events`);
  source.addEventListener("task", (event) => {
    const task = JSON.parse((event as MessageEvent<string>).data) as Task;
    onTask(task);
    if (!inProgress(task)) source.close();
  });
  // The stream ends when the Task does; on any break, read the Task once more instead of retrying.
  source.onerror = () => {
    source.close();
    api<Task>(`/api/tasks/${encodeURIComponent(id)}`).then(onTask, () => undefined);
  };
  return () => source.close();
}

/** A clock that ticks each second while `on`, for the "Working (12s)" line. */
function useNow(on: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [on]);
  return now;
}

export default function ChatPage() {
  const [tasks, setTasks] = useState<readonly Task[]>();
  const [loadError, setLoadError] = useState<string>();
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();
  const followed = useRef(new Map<string, () => void>());
  const end = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();

  const update = useCallback((task: Task) => {
    setTasks((current) => (current ?? []).map((candidate) => (candidate.id === task.id ? task : candidate)));
  }, []);

  useEffect(() => {
    api<Task[]>("/api/tasks").then(
      (loaded) => setTasks(loaded),
      (caught: unknown) => setLoadError(problem(caught)),
    );
    const streams = followed.current;
    return () => {
      for (const stop of streams.values()) stop();
      streams.clear();
    };
  }, []);

  // Follow each working or waiting Task once; a Task that ended needs no stream.
  useEffect(() => {
    for (const task of tasks ?? []) {
      if (inProgress(task) && !followed.current.has(task.id)) {
        followed.current.set(task.id, follow(task.id, update));
      } else if (!inProgress(task) && followed.current.has(task.id)) {
        followed.current.get(task.id)?.();
        followed.current.delete(task.id);
      }
    }
  }, [tasks, update]);

  const working = (tasks ?? []).some(inProgress);
  const now = useNow(working);

  // Save as skill and the Skill offers under answers: read again whenever another Task ends.
  const [skillChat, setSkillChat] = useState<SkillChat>();
  const loaded = tasks !== undefined;
  const ended = (tasks ?? []).filter((task) => !inProgress(task)).length;
  const loadSkillChat = useCallback(() => {
    api<SkillChat>("/api/skills/chat").then(setSkillChat, () => undefined);
  }, []);
  useEffect(() => {
    if (loaded) loadSkillChat();
  }, [loaded, ended, loadSkillChat]);

  const started = useCallback(
    (task: Task) => {
      setTasks((current) => [...(current ?? []), task]);
      loadSkillChat();
      requestAnimationFrame(() => end.current?.scrollIntoView({ block: "end" }));
    },
    [loadSkillChat],
  );

  async function ask(event?: FormEvent) {
    event?.preventDefault();
    if (text.trim() === "" || sending) return;
    setSending(true);
    setError(undefined);
    try {
      const body = files.length > 0 ? { text, files: await sentFiles(files) } : { text };
      const sent = await api<Task | CommandReply>("/api/tasks", { body });
      setText("");
      setFiles([]);
      // A chat command (`schedule every monday 8:00 …`) is answered by qbot itself, with no Task.
      if (isCommandReply(sent)) {
        showToast({ kind: "success", title: sent.reply.split("\n")[0] ?? sent.reply });
        if (sent.open !== null) void navigate(sent.open);
        return;
      }
      setTasks((current) => [...(current ?? []), sent]);
      requestAnimationFrame(() => end.current?.scrollIntoView({ block: "end" }));
    } catch (caught) {
      setError(problem(caught));
    } finally {
      setSending(false);
    }
  }

  function askOnEnter(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void ask();
    }
  }

  return (
    <Page title="Chat" summary="Ask qbot something">
      <section aria-label="Chat" className="flex min-h-[calc(100dvh-160px)] min-w-0 flex-col">
        <div className="flex-1">
          {loadError !== undefined && (
            <p role="alert" className="m-0 text-sm text-failed">
              Couldn&apos;t load the chat: {loadError}
            </p>
          )}
          {tasks !== undefined &&
            (tasks.length === 0 ? (
              <p className="m-0 rounded-xl border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
                No Tasks yet. Ask qbot something below.
              </p>
            ) : (
              <ol aria-label="Tasks" className="m-0 flex list-none flex-col gap-3 p-0">
                {tasks.map((task) => (
                  <TaskItem key={task.id} task={task} now={now} skillChat={skillChat} onDrafting={started} onSkillChanged={loadSkillChat} />
                ))}
              </ol>
            ))}
        </div>
        <form onSubmit={ask} aria-label="Ask qbot" className="sticky bottom-0 z-10 mt-4 flex flex-col gap-2 border-t border-border-subtle bg-background pt-3 pb-4">
          <label htmlFor="ask" className="sr-only">
            Ask qbot
          </label>
          <Textarea
            id="ask"
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={askOnEnter}
            rows={3}
            placeholder="Ask qbot to look something up, plan something, or answer a question"
            aria-describedby="ask-hint"
            className="resize-y"
          />
          {error !== undefined && (
            <p role="alert" className="m-0 flex items-center gap-1.5 text-sm text-failed">
              <CircleAlert aria-hidden className="size-4 shrink-0" />
              {error}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" disabled={sending || text.trim() === ""}>
              Ask
            </Button>
            <MessageFiles files={files} onChange={setFiles} onRefused={setError} />
            <span id="ask-hint" className="text-xs text-muted-foreground">
              Enter to send, Shift+Enter for a new line
            </span>
          </div>
        </form>
        <div ref={end} aria-hidden />
      </section>
    </Page>
  );
}

const STATUS_TONE: Record<Task["status"], string> = {
  queued: "text-muted-foreground",
  working: "text-muted-foreground",
  done: "text-muted-foreground",
  waiting: "text-needs-you",
  failed: "text-failed",
};

/** One Task: the Owner's question, its status line and progress, then its answer. */
function TaskItem({
  task,
  now,
  skillChat,
  onDrafting,
  onSkillChanged,
}: {
  task: Task;
  now: number;
  skillChat: SkillChat | undefined;
  onDrafting: (task: Task) => void;
  onSkillChanged: () => void;
}) {
  const offers = skillChat?.offers.filter((offer) => offer.taskId === task.id) ?? [];
  return (
    <li aria-label={task.text} className="flex min-w-0 flex-col gap-2 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <p className="m-0 text-sm font-medium whitespace-pre-wrap">{task.text}</p>
      <p role="status" data-testid="task-status" className={cn("m-0 text-xs", STATUS_TONE[task.status])}>
        {statusLine(task, now)}
      </p>
      <TaskProgress task={task} />
      {task.status === "waiting" && (
        <Link to="/inbox" className="w-fit text-sm text-link">
          Open the Inbox
        </Link>
      )}
      {task.notice !== null && (
        <p data-testid="task-notice" className="m-0 text-sm text-muted-foreground">
          {task.notice}
        </p>
      )}
      {task.answer !== null && <Markdown source={task.answer} renderLink={webLink} compact testId="task-answer" className="text-sm" />}
      {task.failure !== null && <p className="m-0 text-sm text-failed">{task.failure}</p>}
      {task.lines.length > 0 && (
        <ul aria-label="What qbot did" className="m-0 flex list-none flex-col gap-0.5 p-0 text-xs text-muted-foreground">
          {task.lines.map((line, index) => (
            <li key={`${index}:${line}`}>{line}</li>
          ))}
        </ul>
      )}
      {task.status !== "working" && costLine(task) !== undefined && (
        <p data-testid="task-cost" title={task.cost ? costBreakdown(task.cost) : undefined} className="m-0 font-mono text-2xs text-muted-foreground">
          {costLine(task)}
        </p>
      )}
      {offers.map((offer) => (
        <SkillOfferBox key={offer.id} offer={offer} onDecided={onSkillChanged} onDrafting={onDrafting} />
      ))}
      {canSaveAsSkill(task, skillChat) && <SaveAsSkill task={task} onDrafting={onDrafting} />}
    </li>
  );
}
