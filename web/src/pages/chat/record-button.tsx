import { Mic, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, problem } from "@/lib/api";
import { base64Of } from "@/lib/base64";

/** The longest recording qbot listens to (qbot.hearing): it stops by itself there. */
const MAX_SECONDS = 5 * 60;

type State = "idle" | "starting" | "recording" | "listening";

export function clockText(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** What was heard, after what is already typed. */
export function withHeard(typed: string, heard: string): string {
  return typed.trim() === "" ? heard : `${typed.trimEnd()} ${heard}`;
}

function microphoneProblem(caught: unknown): string {
  const name = caught instanceof DOMException ? caught.name : "";
  if (name === "NotAllowedError") return "The browser didn't let qbot use the microphone. Allow it for this page, then record again.";
  if (name === "NotFoundError") return "There is no microphone to record with.";
  return "The microphone couldn't be used. Try again.";
}

/** Record, then Stop: qbot writes down what was said, on this Mac, and `onHeard` gets the words.
 * Nothing is sent as a question by itself. */
export function RecordButton({ onHeard, onProblem }: { onHeard: (words: string) => void; onProblem: (why: string | undefined) => void }) {
  const [state, setState] = useState<State>("idle");
  const [seconds, setSeconds] = useState(0);
  const recorder = useRef<MediaRecorder>(undefined);
  const gone = useRef(false);

  useEffect(() => {
    gone.current = false;
    return () => {
      // Leaving the page mid-recording lets the microphone go and drops what was said.
      gone.current = true;
      recorder.current?.stop();
    };
  }, []);

  useEffect(() => {
    if (state !== "recording") return;
    const began = Date.now();
    const timer = window.setInterval(() => {
      const passed = Math.floor((Date.now() - began) / 1000);
      setSeconds(passed);
      // A second early, so what qbot gets is never over its limit.
      if (passed >= MAX_SECONDS - 1) recorder.current?.stop();
    }, 250);
    return () => window.clearInterval(timer);
  }, [state]);

  async function listen(recording: Blob) {
    setState("listening");
    try {
      const { text } = await api<{ text: string }>("/api/hearing", { body: { data: await base64Of(recording) } });
      if (!gone.current) onHeard(text);
    } catch (caught) {
      if (!gone.current) onProblem(problem(caught));
    } finally {
      if (!gone.current) setState("idle");
    }
  }

  async function record() {
    onProblem(undefined);
    setSeconds(0);
    setState("starting");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const letGo = () => stream.getTracks().forEach((track) => track.stop());
      if (gone.current) return letGo();
      try {
        const made = new MediaRecorder(stream);
        const parts: Blob[] = [];
        made.ondataavailable = (event) => parts.push(event.data);
        made.onstop = () => {
          letGo();
          recorder.current = undefined;
          if (!gone.current) void listen(new Blob(parts, { type: made.mimeType }));
        };
        made.start();
        recorder.current = made;
      } catch (caught) {
        letGo();
        throw caught;
      }
      setState("recording");
    } catch (caught) {
      if (gone.current) return;
      setState("idle");
      onProblem(microphoneProblem(caught));
    }
  }

  if (state === "recording") {
    return (
      <Button type="button" variant="outline" size="sm" onClick={() => recorder.current?.stop()}>
        <Square aria-hidden className="size-3.5 fill-current text-failed" />
        Stop <span className="font-mono text-xs text-muted-foreground">{clockText(seconds)}</span>
      </Button>
    );
  }
  return (
    <Button type="button" variant="ghost" size="sm" disabled={state !== "idle"} onClick={() => void record()}>
      <Mic aria-hidden className="size-4" />
      {state === "listening" ? "Listening…" : "Record"}
    </Button>
  );
}
