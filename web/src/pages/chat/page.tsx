import { CircleAlert, MessageSquarePlus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { Page } from "@/components/shell/page";
import { ChartView } from "@/components/chart";
import { Markdown, webLink } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { api, problem } from "@/lib/api";
import { textDirection } from "@/lib/text-direction";
import type { Proposal } from "@/pages/inbox/proposals";
import { QuestionButtons } from "@/pages/inbox/question-buttons";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { conversationDetail, tasksPath, withSentSince, type Conversations, type ConversationSummary } from "./conversations";
import { costBreakdown, costLine } from "./cost";
import { MessageFiles, sentFiles } from "./message-files";
import { AUTO, conversationPath, pickerChoices, type PickerSource } from "./model-picker";
import { inProgress, statusLine } from "./progress";
import { RecordButton, withHeard } from "./record-button";
import { canSaveAsSkill, SaveAsSkill, SkillOfferBox, type SkillChat } from "./skill-actions";
import { TaskProgress } from "./task-progress";
import { isCommandReply, type CommandReply, type Task } from "./tasks";

/** Follows a working or waiting Task over SSE until it ends, calling `onTask` with each new view of it. */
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
  const [params, setParams] = useSearchParams();
  const open = params.get("chat") ?? undefined;
  const [tasks, setTasks] = useState<readonly Task[]>();
  const [past, setPast] = useState<Conversations>();
  const [loadError, setLoadError] = useState<string>();
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();
  const [modelSource, setModelSource] = useState<PickerSource>();
  const [picked, setPicked] = useState(AUTO);
  const followed = useRef(new Map<string, () => void>());
  const end = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const navigate = useNavigate();

  const update = useCallback((task: Task) => {
    setTasks((current) => (current ?? []).map((candidate) => (candidate.id === task.id ? task : candidate)));
  }, []);

  const loadPast = useCallback(() => {
    api<Conversations>("/api/conversations").then(setPast, () => undefined);
  }, []);

  useEffect(loadPast, [loadPast]);

  // The model picker: hidden on Ollama; in an open Conversation, on the Owner's last choice there.
  useEffect(() => {
    api<PickerSource>("/api/model").then(setModelSource, () => undefined);
  }, []);
  useEffect(() => {
    let current = true;
    setPicked(AUTO);
    if (open !== undefined) {
      api<{ model: string }>(conversationPath(open)).then(
        (remembered) => current && setPicked(remembered.model),
        () => undefined,
      );
    }
    return () => {
      current = false;
    };
  }, [open]);
  const modelChoices = pickerChoices(modelSource);

  // The open Conversation's Tasks; none open is a new chat, empty until its first message.
  useEffect(() => {
    let current = true;
    setLoadError(undefined);
    if (open === undefined) {
      setTasks([]);
    } else {
      setTasks((shown) => (shown?.length !== 0 && shown?.every((task) => task.conversationId === open) ? shown : undefined));
      api<Task[]>(tasksPath(open)).then(
        (listed) => current && setTasks((shown) => withSentSince(listed, shown)),
        (caught: unknown) => current && setLoadError(problem(caught)),
      );
    }
    const streams = followed.current;
    return () => {
      current = false;
      for (const stop of streams.values()) stop();
      streams.clear();
    };
  }, [open]);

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
  const asked = (tasks ?? []).some((task) => task.question != null && task.question.question?.choicesOnly !== true);
  const now = useNow(working);

  function openChat(id: string | undefined) {
    setParams(id === undefined ? {} : { chat: id });
  }

  /** Deletes a Conversation for good; the open one leaves a new chat behind. */
  async function deleteChat(id: string): Promise<void> {
    try {
      await api(conversationPath(id), { method: "DELETE" });
      showToast({ kind: "success", title: "Deleted the chat." });
      if (id === open) openChat(undefined);
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't delete the chat", description: problem(caught) });
    }
    loadPast();
  }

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

  // A Task just started: shown in the open chat, or, from another Conversation (a Skill's
  // drafting Task is one of its own), opened in its own.
  const started = useCallback(
    (task: Task) => {
      if (open !== undefined && task.conversationId !== null && task.conversationId !== open) {
        setParams({ chat: task.conversationId });
      } else {
        setTasks((current) => [...(current ?? []), task]);
        if (open === undefined && task.conversationId !== null) setParams({ chat: task.conversationId });
      }
      loadSkillChat();
      loadPast();
      requestAnimationFrame(() => end.current?.scrollIntoView({ block: "end" }));
    },
    [open, setParams, loadSkillChat, loadPast],
  );

  async function ask(event?: FormEvent) {
    event?.preventDefault();
    if (text.trim() === "" || sending) return;
    setSending(true);
    setError(undefined);
    try {
      const body = {
        text,
        conversation: open,
        ...(modelChoices.length > 0 && { model: picked }),
        ...(files.length > 0 && { files: await sentFiles(files) }),
      };
      const sent = await api<Task | CommandReply>("/api/tasks", { body });
      setText("");
      setFiles([]);
      // A chat command (`schedule every monday 8:00 …`) is answered by qbot itself, with no Task.
      if (isCommandReply(sent)) {
        showToast({ kind: "success", title: sent.reply.split("\n")[0] ?? sent.reply, description: sent.notice ?? undefined });
        if (sent.open !== null) void navigate(sent.open);
        return;
      }
      // It answered the Question a Task here waits on: that Task goes on, and none started.
      if (tasks?.some((task) => task.id === sent.id) === true) {
        update(sent);
        return;
      }
      started(sent);
    } catch (caught) {
      setError(problem(caught));
    } finally {
      setSending(false);
    }
  }

  // What the Owner said, in the box for them to look over and send.
  function heard(words: string) {
    setText((typed) => withHeard(typed, words));
    box.current?.focus();
  }

  function askOnEnter(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void ask();
    }
  }

  return (
    <Page
      title="Chat"
      summary="Ask qbot something"
      actions={
        <Button variant="outline" size="sm" onClick={() => openChat(undefined)} disabled={open === undefined}>
          <MessageSquarePlus aria-hidden />
          New chat
        </Button>
      }
    >
      <section aria-label="Chat" className="flex min-h-[calc(100dvh-160px)] min-w-0 flex-col">
        {past !== undefined && past.count > 0 && <PastConversations past={past} open={open} onOpen={openChat} onDelete={deleteChat} />}
        <div className="flex-1">
          {loadError !== undefined && (
            <p role="alert" className="m-0 text-sm text-failed">
              Couldn&apos;t load the chat: {loadError}
            </p>
          )}
          {tasks !== undefined &&
            (tasks.length === 0 ? (
              <p className="m-0 rounded-xl border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
                A new chat. Ask qbot something below; a follow-up sees the earlier turns.
              </p>
            ) : (
              <ol aria-label="Tasks" className="m-0 flex list-none flex-col gap-3 p-0">
                {tasks.map((task) => (
                  <TaskItem key={task.id} task={task} now={now} skillChat={skillChat} onDrafting={started} onSkillChanged={loadSkillChat} onChanged={update} />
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
            ref={box}
            value={text}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={askOnEnter}
            rows={3}
            placeholder={asked ? "Write your answer to qbot's question" : "Ask qbot to look something up, plan something, or answer a question"}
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
            {modelChoices.length > 0 && (
              <>
                <label htmlFor="ask-model" className="sr-only">
                  Model
                </label>
                <select
                  id="ask-model"
                  value={picked}
                  onChange={(event) => setPicked(event.target.value)}
                  className="h-9 rounded-lg border border-border bg-background px-2.5 text-sm text-foreground outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
                >
                  {modelChoices.map((choice) => (
                    <option key={choice.value} value={choice.value}>
                      {choice.label}
                    </option>
                  ))}
                </select>
              </>
            )}
            <MessageFiles files={files} onChange={setFiles} onRefused={setError} />
            <RecordButton onHeard={heard} onProblem={setError} />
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

/** "Past conversations (n)": folded, it opens to the latest active ones; each opens its chat, or is deleted. */
function PastConversations({
  past,
  open,
  onOpen,
  onDelete,
}: {
  past: Conversations;
  open: string | undefined;
  onOpen: (id: string) => void;
  onDelete: (id: string) => Promise<void>;
}) {
  const fold = useRef<HTMLDetailsElement>(null);
  return (
    <details ref={fold} className="mb-4 text-sm">
      <summary className="cursor-pointer py-1 text-muted-foreground select-none">Past conversations ({past.count})</summary>
      <ul aria-label="Past conversations" className="m-0 mt-2 flex list-none flex-col gap-1 p-0">
        {past.conversations.map((conversation) => (
          <PastConversation
            key={conversation.id}
            conversation={conversation}
            current={conversation.id === open}
            onOpen={() => {
              if (fold.current !== null) fold.current.open = false;
              onOpen(conversation.id);
            }}
            onDelete={() => onDelete(conversation.id)}
          />
        ))}
      </ul>
    </details>
  );
}

function PastConversation({
  conversation,
  current,
  onOpen,
  onDelete,
}: {
  conversation: ConversationSummary;
  current: boolean;
  onOpen: () => void;
  onDelete: () => Promise<void>;
}) {
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  return (
    <li className="flex flex-col">
      <div className="flex items-center gap-1">
        <button
          type="button"
          dir={textDirection(conversation.title)}
          aria-current={current ? "true" : undefined}
          onClick={onOpen}
          className="flex w-full min-w-0 items-baseline justify-between gap-3 rounded-lg px-3 py-2 text-start hover:bg-accent aria-[current=true]:bg-accent"
        >
          <span className="truncate">{conversation.title}</span>
          <span dir="ltr" className="shrink-0 text-xs text-muted-foreground">{conversationDetail(conversation)}</span>
        </button>
        <Button
          size="xs"
          variant="ghost"
          title="Delete…"
          aria-label={`Delete “${conversation.title}”…`}
          aria-expanded={confirming}
          onClick={() => setConfirming((asked) => !asked)}
        >
          <Trash2 aria-hidden />
        </Button>
      </div>
      {confirming && (
        <div role="group" aria-label={`Delete “${conversation.title}”?`} className="flex flex-wrap items-center gap-2 px-3 py-2 text-xs">
          <span>
            Delete this chat for good? Its questions, answers and what Memory kept of it go. Notes, to-dos and anything else you got out of it stay.
          </span>
          <Button
            size="xs"
            variant="destructive"
            disabled={deleting}
            onClick={async () => {
              setDeleting(true);
              await onDelete();
              setDeleting(false);
              setConfirming(false);
            }}
          >
            Delete
          </Button>
          <Button size="xs" variant="ghost" disabled={deleting} onClick={() => setConfirming(false)}>
            Keep
          </Button>
        </div>
      )}
    </li>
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
  onChanged,
}: {
  task: Task;
  now: number;
  skillChat: SkillChat | undefined;
  onDrafting: (task: Task) => void;
  onSkillChanged: () => void;
  onChanged: (task: Task) => void;
}) {
  const offers = skillChat?.offers.filter((offer) => offer.taskId === task.id) ?? [];
  return (
    <li aria-label={task.text} className="flex min-w-0 flex-col gap-2 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <p dir={textDirection(task.text)} className="m-0 text-sm font-medium whitespace-pre-wrap">{task.text}</p>
      <p role="status" data-testid="task-status" className={cn("m-0 text-xs", STATUS_TONE[task.status])}>
        {statusLine(task, now)}
      </p>
      <TaskProgress task={task} />
      {task.question != null && <AskedQuestion task={task} question={task.question} onChanged={onChanged} />}
      {task.status === "waiting" && task.question == null && (
        <Link to="/inbox" className="w-fit text-sm text-link">
          Open the Inbox
        </Link>
      )}
      {task.notice !== null && (
        <p data-testid="task-notice" className="m-0 text-sm text-muted-foreground">
          {task.notice}
        </p>
      )}
      {task.answer !== null &&
        (task.plain === true ? (
          <p data-testid="task-answer" dir={textDirection(task.answer)} className="m-0 text-sm break-words whitespace-pre-wrap">
            {task.answer}
          </p>
        ) : (
          <Markdown source={task.answer} renderLink={webLink} compact testId="task-answer" className="text-sm" />
        ))}
      {task.charts?.map((chart, index) => (
        <ChartView key={`${index}:${chart.title}`} chart={chart} className="mt-1" />
      ))}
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

/** What a Task asks the Owner, mid-way (qbot#116): plain text, its suggested answers and Skip. */
function AskedQuestion({ task, question, onChanged }: { task: Task; question: Proposal; onChanged: (task: Task) => void }) {
  // Its Task as it now stands: at work again, or answered elsewhere meanwhile.
  async function decided() {
    await api<Task>(`/api/tasks/${encodeURIComponent(task.id)}`).then(onChanged, () => undefined);
  }
  return (
    <div role="group" aria-label="qbot's question" className="flex flex-col gap-2 rounded-lg border border-border-subtle px-3 py-2">
      <p dir={textDirection(question.title)} className="m-0 text-sm font-medium break-words">
        {question.title}
      </p>
      {question.detail !== "" && (
        <p dir={textDirection(question.detail)} className="m-0 text-sm break-words whitespace-pre-wrap">
          {question.detail}
        </p>
      )}
      <QuestionButtons proposal={question} onDecided={decided} />
      {question.question?.choicesOnly !== true && <p className="m-0 text-xs text-muted-foreground">Or write your own answer below.</p>}
    </div>
  );
}
