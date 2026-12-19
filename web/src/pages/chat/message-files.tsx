import { Paperclip, X } from "lucide-react";
import { useRef } from "react";
import { Button } from "@/components/ui/button";
import { ATTACHMENT_MAX_BYTES, attachmentRefusal } from "@/pages/notes/notes";

/** Files on one chat message (qbot.tasks.files): they reach that Task only, and aren't kept. */
export const MESSAGE_FILES_MAX = 10;
const IMAGE_MAX_BYTES = 5 * 1024 * 1024;

export interface SentFile {
  readonly name: string;
  readonly mimeType: string;
  readonly data: string;
}

/** Why these files can't all go on one message, as the server says it, or undefined. */
export function messageFilesRefusal(files: readonly File[]): string | undefined {
  if (files.length > MESSAGE_FILES_MAX) return `A message can carry at most ${MESSAGE_FILES_MAX} files.`;
  if (files.reduce((sum, file) => sum + file.size, 0) > ATTACHMENT_MAX_BYTES) return "The files on one message can be at most 25 MB together.";
  for (const file of files) {
    const refusal = attachmentRefusal(file.name, file.type, file.size);
    if (refusal !== undefined) return refusal;
    if (file.type.startsWith("image/") && file.size > IMAGE_MAX_BYTES) return `${file.name} is too large for qbot to see: an image on a message can be at most 5 MB.`;
  }
  return undefined;
}

function base64Of(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
    reader.onerror = () => reject(reader.error ?? new Error(`${file.name} couldn't be read.`));
    reader.readAsDataURL(file);
  });
}

/** The files as the API takes them: each one's bytes as base64. */
export function sentFiles(files: readonly File[]): Promise<SentFile[]> {
  return Promise.all(files.map(async (file) => ({ name: file.name, mimeType: file.type, data: await base64Of(file) })));
}

/** The paperclip, and the files picked for the next message, each with Remove. */
export function MessageFiles({ files, onChange, onRefused }: { files: readonly File[]; onChange: (files: File[]) => void; onRefused: (why: string | undefined) => void }) {
  const input = useRef<HTMLInputElement>(null);
  function add(picked: FileList | null) {
    const next = [...files, ...(picked ?? [])];
    const refusal = messageFilesRefusal(next);
    onRefused(refusal);
    if (refusal === undefined) onChange(next);
  }
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        accept="image/*,audio/*,video/*"
        aria-label="Attach files"
        className="sr-only"
        tabIndex={-1}
        onChange={(event) => {
          add(event.target.files);
          event.target.value = "";
        }}
      />
      <Button type="button" variant="ghost" size="sm" aria-label="Attach images, audio or video" onClick={() => input.current?.click()}>
        <Paperclip aria-hidden className="size-4" />
      </Button>
      {files.length > 0 && (
        <ul aria-label="Files on this message" className="m-0 flex list-none flex-wrap gap-1.5 p-0">
          {files.map((file, index) => (
            <li key={`${file.name}-${index}`} className="flex items-center gap-1 rounded-md border border-border-subtle px-2 py-0.5 text-xs">
              {file.name}
              <button type="button" aria-label={`Remove ${file.name}`} className="text-muted-foreground hover:text-foreground" onClick={() => onChange(files.filter((_, at) => at !== index))}>
                <X aria-hidden className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
