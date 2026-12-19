/** Notes as the API sends them (qbot.notes.routes), and the calls the Notes page makes. */
import { ApiError, SIGNED_OUT, api } from "@/lib/api";

export type AttachmentKind = "image" | "audio" | "video";

export interface NoteAttachment {
  readonly id: string;
  readonly name: string;
  readonly kind: AttachmentKind;
  readonly mimeType: string;
  readonly size: number;
  readonly caption: string;
}

/** A List's plain item, ticked or not. `addedByQbot`: qbot added it in a Task (its words may come from mail), until the Owner edits it. */
export interface ListPlainItem {
  readonly id: string;
  readonly text: string;
  readonly done: boolean;
  readonly addedByQbot: boolean;
}

/** A List's `key: value` entry. */
export interface ListEntry {
  readonly id: string;
  readonly key: string;
  readonly value: string;
  readonly addedByQbot: boolean;
}

export type ListItem = ListPlainItem | ListEntry;

export interface Note {
  readonly id: string;
  readonly title: string;
  readonly text: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly attachments: readonly NoteAttachment[];
  /** A List's items (qbot#10); null for a Note that isn't a List. */
  readonly items?: readonly ListItem[] | null;
}

/** A Note that is a List. */
export type List = Note & { readonly items: readonly ListItem[] };

export const isList = (note: Note): note is List => Array.isArray(note.items);
export const isEntry = (item: ListItem): item is ListEntry => "key" in item;
export const isPlainItem = (item: ListItem): item is ListPlainItem => !("key" in item);

/** The longest a List's name can be: twin of qbot.lists.items.NAME_MAX. */
export const LIST_NAME_MAX = 40;

/** How a List is counted, as chat counts it: "2 open", "3" entries, "1 open, 1 entry", "empty". */
export function listCounts(items: readonly ListItem[]): string {
  const plain = items.filter(isPlainItem);
  const entries = items.length - plain.length;
  const open = `${plain.filter((item) => !item.done).length} open`;
  if (plain.length > 0 && entries > 0) return `${open}, ${entries} ${entries === 1 ? "entry" : "entries"}`;
  if (plain.length > 0) return open;
  return entries > 0 ? String(entries) : "empty";
}

/** A change to one List, as its route takes it: items to add go as typed, and qbot reads them as chat does. */
export type ListChange =
  | { readonly type: "toggle"; readonly itemId: string }
  | { readonly type: "remove"; readonly itemId: string }
  | { readonly type: "clear" }
  | { readonly type: "move"; readonly itemId: string; readonly to: number }
  | { readonly type: "edit"; readonly itemId: string; readonly text?: string; readonly key?: string; readonly value?: string }
  | { readonly type: "add"; readonly items: string };

export const createList = (title: string) => api<List>("/api/lists", { body: { title } });

export const changeList = (listId: string, change: ListChange) => api<List>(`/api/lists/${encodeURIComponent(listId)}`, { method: "PATCH", body: { change } });

export const getNote = (noteId: string) => api<Note>(notePath(noteId));

export interface NotePage {
  readonly notes: readonly Note[];
  readonly total: number;
}

/** The files an Attachment may be: twin of qbot.notes.files.TYPES. */
export const ATTACHMENT_TYPES: Readonly<Record<string, AttachmentKind>> = {
  "image/png": "image",
  "image/jpeg": "image",
  "image/gif": "image",
  "image/webp": "image",
  "audio/mpeg": "audio",
  "audio/mp4": "audio",
  "audio/wav": "audio",
  "audio/ogg": "audio",
  "video/mp4": "video",
  "video/webm": "video",
  "video/quicktime": "video",
};
export const ATTACHMENT_MAX_BYTES = 25 * 1024 * 1024;
const NAME_MAX = 255;

/** Why this file can't be an Attachment, as the server would say it, or undefined. The server
 * checks again, and checks the contents too. */
export function attachmentRefusal(name: string, mimeType: string, size: number): string | undefined {
  if (name.length > NAME_MAX) return `${name.slice(0, 40)}… has too long a name: an Attachment's name can be at most ${NAME_MAX} characters.`;
  if (size > ATTACHMENT_MAX_BYTES) return `${name} is too large: an Attachment can be at most 25 MB.`;
  if (!Object.hasOwn(ATTACHMENT_TYPES, mimeType)) return `${name} is an unsupported type (${mimeType || "unknown"}). Accepted types: ${Object.keys(ATTACHMENT_TYPES).join(", ")}.`;
  return undefined;
}

export const notePath = (noteId: string) => `/api/notes/${encodeURIComponent(noteId)}`;
export const attachmentPath = (noteId: string, attachmentId: string) => `${notePath(noteId)}/attachments/${encodeURIComponent(attachmentId)}`;

export function listNotes(search: string): Promise<NotePage> {
  const query = new URLSearchParams({ search: search.trim(), limit: "100" });
  return api<NotePage>(`/api/notes?${query.toString()}`);
}

export const createNote = (title: string, text: string) => api<Note>("/api/notes", { body: { title, text } });

export const changeNote = (noteId: string, change: { title: string; text: string; captions: Record<string, string> }) =>
  api<Note>(notePath(noteId), { method: "PATCH", body: change });

export const deleteNote = (noteId: string) => api<undefined>(notePath(noteId), { method: "DELETE" });

export const removeAttachment = (noteId: string, attachmentId: string) => api<Note>(attachmentPath(noteId, attachmentId), { method: "DELETE" });

/** Adds a file to a Note: its bytes as the body, its name and caption in the query. */
export async function addAttachment(noteId: string, file: File, caption: string): Promise<Note> {
  const query = new URLSearchParams({ name: file.name, caption: caption.trim() });
  const response = await fetch(`${notePath(noteId)}/attachments?${query.toString()}`, {
    method: "POST",
    headers: { "Content-Type": file.type },
    body: file,
    credentials: "same-origin",
  });
  const body: unknown = await response.json().catch(() => undefined);
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event(SIGNED_OUT));
    const detail = typeof body === "object" && body !== null && "detail" in body ? (body as { detail: unknown }).detail : undefined;
    throw new ApiError(response.status, typeof detail === "string" ? detail : `qbot answered ${response.status}.`);
  }
  return body as Note;
}

/** How a Note's time reads in the list. */
export function savedOn(at: string): string {
  return new Date(at).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
