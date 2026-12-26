import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router";
import { Markdown, webLink } from "@/components/markdown";
import { Page } from "@/components/shell/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { problem } from "@/lib/api";
import { textDirection } from "@/lib/text-direction";
import {
  addAttachment,
  attachmentPath,
  attachmentRefusal,
  changeNote,
  createNote,
  deleteNote,
  getNote,
  isList,
  listCounts,
  listNotes,
  removeAttachment,
  savedOn,
  type Note,
  type NoteAttachment,
  type NotePage,
} from "./notes";
import { ListView, NewListForm } from "./list-view";

type Loaded = NotePage | { readonly error: string } | undefined;
/** Beside the list: a Note or a List (`focus`: move focus to it; `confirmDelete`: ask Delete / Keep at once), the form for a new Note or for one being changed, the form for a new List, or nothing. */
type Open = { readonly view: Note; readonly focus?: boolean; readonly confirmDelete?: boolean } | { readonly edit: Note | undefined } | { readonly newList: true } | undefined;
/** A file the Owner picked to add, with its caption. */
interface Picked {
  readonly file: File;
  readonly caption: string;
}

const untitled = (note: Note) => note.title || "Untitled";

/** The Notes page (only the Owner adds or changes a Note): newest first, with search; a Note's text and files; creating, editing and deleting one. Lists too (qbot#10): `?list=<id>` opens one, `&delete=1` with its Delete / Keep question (the chat's `list …` comes here); `?note=<id>` opens a Note (the chat's `note …`). */
export default function NotesPage() {
  const [search, setSearch] = useState("");
  const [loaded, setLoaded] = useState<Loaded>(undefined);
  const [open, setOpen] = useState<Open>(undefined);
  const [reloads, setReloads] = useState(0);
  const reload = useCallback(() => setReloads((count) => count + 1), []);
  const newNote = useRef<HTMLButtonElement>(null);
  const [params, setParams] = useSearchParams();
  const asked = params.get("list") ?? params.get("note");
  const askedDelete = params.get("delete") === "1";

  // A List or a Note the chat named: opened once, then the address goes back to plain /notes.
  useEffect(() => {
    if (asked === null) return;
    getNote(asked).then(
      (note) => setOpen({ view: note, focus: true, confirmDelete: askedDelete }),
      () => undefined,
    );
    setParams({}, { replace: true });
  }, [asked, askedDelete, setParams]);

  useEffect(() => {
    let current = true;
    const timer = setTimeout(() => {
      listNotes(search).then(
        (page) => current && setLoaded(Array.isArray(page?.notes) ? page : { error: "qbot sent something unexpected." }),
        (caught: unknown) => current && setLoaded({ error: problem(caught) }),
      );
    }, 200);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [search, reloads]);

  /** Closes the form or a deleted Note onto `note` (focus on its heading) or onto nothing (focus on New Note). */
  const closeOnto = (note: Note | undefined, changed = true) => {
    setOpen(note && { view: note, focus: true });
    if (!note) newNote.current?.focus();
    if (changed) reload();
  };

  const summary = loaded !== undefined && !("error" in loaded) ? (loaded.total === 1 ? "1 Note" : `${loaded.total} Notes`) : undefined;

  return (
    <Page
      title="Notes"
      summary={summary}
      actions={
        <>
          <Button ref={newNote} type="button" onClick={() => setOpen({ edit: undefined })}>
            New Note
          </Button>
          <Button type="button" variant="outline" onClick={() => setOpen({ newList: true })}>
            New list
          </Button>
        </>
      }
    >
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
        <section aria-label="Your Notes" className="flex min-w-0 flex-col gap-3">
          <form role="search" aria-label="Search Notes" onSubmit={(event) => event.preventDefault()}>
            <Label className="flex flex-col items-stretch gap-1.5">
              Search Notes
              <Input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Words in a title, text, caption, file name or list item" />
            </Label>
          </form>
          {loaded === undefined ? (
            <p role="status" className="m-0 text-sm text-muted-foreground">
              Reading your Notes…
            </p>
          ) : "error" in loaded ? (
            <p role="alert" className="m-0 rounded-xl border border-failed/40 px-4 py-3 text-sm text-failed">
              Couldn&apos;t read your Notes: {loaded.error}
            </p>
          ) : loaded.total === 0 ? (
            <p role="status" className="m-0 text-sm text-muted-foreground">
              {search.trim() ? "No Notes match." : "No Notes yet. Save something for qbot to recall with New Note."}
            </p>
          ) : (
            <ul aria-label="Notes" className="m-0 flex list-none flex-col gap-1.5 p-0">
              {loaded.notes.map((note) => (
                <li key={note.id}>
                  <button
                    type="button"
                    aria-current={open && "view" in open && open.view.id === note.id ? "true" : undefined}
                    onClick={() => setOpen({ view: note, focus: true })}
                    className="flex w-full flex-col rounded-lg border border-border-subtle bg-card px-3 py-2 text-start text-sm outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-[current]:border-primary"
                  >
                    <span dir={textDirection(untitled(note))} className="font-medium">{untitled(note)}</span>
                    {isList(note) ? (
                      <span className="text-xs text-muted-foreground">List · {listCounts(note.items)}</span>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        <time dateTime={note.updatedAt}>{savedOn(note.updatedAt)}</time>
                        {note.attachments.length > 0 && ` · ${note.attachments.length} ${note.attachments.length === 1 ? "file" : "files"}`}
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
        {open && "view" in open && isList(open.view) && (
          <ListView key={open.view.id} list={open.view} focus={open.focus === true} confirmDelete={open.confirmDelete === true} onChanged={reload} onDeleted={() => closeOnto(undefined)} />
        )}
        {open && "view" in open && !isList(open.view) && <NoteView key={open.view.id} note={open.view} focus={open.focus === true} onEdit={() => setOpen({ edit: open.view })} onDeleted={() => closeOnto(undefined)} />}
        {open && "newList" in open && <NewListForm onCreated={(list) => closeOnto(list)} onCancel={() => closeOnto(undefined, false)} />}
        {open && "edit" in open && (
          <NoteForm key={open.edit?.id ?? "new"} note={open.edit} onSaved={(note) => closeOnto(note)} onStored={reload} onCancel={() => closeOnto(open.edit, false)} />
        )}
      </div>
    </Page>
  );
}

function AttachmentFigure({ noteId, attachment }: { noteId: string; attachment: NoteAttachment }) {
  const src = attachmentPath(noteId, attachment.id);
  const label = attachment.caption || attachment.name;
  return (
    <figure className="m-0 flex flex-col gap-1">
      {/* The Note's own file, served by qbot: never a remote image. */}
      {attachment.kind === "image" && <img src={src} alt={label} className="max-h-96 max-w-full rounded-lg object-contain" />}
      {attachment.kind === "audio" && <audio controls preload="metadata" src={src} aria-label={label} />}
      {attachment.kind === "video" && <video controls preload="metadata" src={src} aria-label={label} className="max-h-96 max-w-full rounded-lg" />}
      <figcaption className="text-xs text-muted-foreground">{attachment.caption ? `${attachment.name} · ${attachment.caption}` : attachment.name}</figcaption>
    </figure>
  );
}

function NoteView({ note, focus, onEdit, onDeleted }: { note: Note; focus: boolean; onEdit: () => void; onDeleted: () => void }) {
  const [confirming, setConfirming] = useState<boolean>(); // false after Keep, which puts focus back on Delete…
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string>();
  const heading = useRef<HTMLHeadingElement>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);
  const confirmation = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (focus) heading.current?.focus();
  }, [focus]);
  useEffect(() => {
    if (confirming) confirmation.current?.focus();
    else if (confirming === false) deleteButton.current?.focus();
  }, [confirming]);
  const title = untitled(note);

  async function remove() {
    setDeleting(true);
    try {
      await deleteNote(note.id);
      onDeleted();
    } catch (caught) {
      setDeleting(false);
      setError(problem(caught));
    }
  }

  return (
    <article aria-label={title} className="flex min-w-0 flex-col gap-4 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <h2 ref={heading} tabIndex={-1} dir={textDirection(title)} className="m-0 text-lg font-semibold outline-none">
        {title}
      </h2>
      {note.text.trim() !== "" && <Markdown source={note.text} renderLink={webLink} testId="note-text" className="text-sm" />}
      {note.attachments.length > 0 && (
        <ul aria-label="Attachments" className="m-0 flex list-none flex-col gap-3 p-0">
          {note.attachments.map((attachment) => (
            <li key={attachment.id}>
              <AttachmentFigure noteId={note.id} attachment={attachment} />
            </li>
          ))}
        </ul>
      )}
      {error !== undefined && (
        <p role="alert" className="m-0 text-sm text-failed">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" onClick={onEdit}>
          Edit
        </Button>
        {confirming ? (
          <span ref={confirmation} tabIndex={-1} role="group" aria-label={`Delete “${title}”?`} className="flex flex-wrap items-center gap-2 text-sm outline-none">
            Delete it and its files? This can&apos;t be undone.
            <Button size="sm" variant="destructive" disabled={deleting} onClick={() => void remove()}>
              {deleting ? "Deleting…" : "Delete"}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </span>
        ) : (
          <Button ref={deleteButton} size="sm" variant="ghost" className="text-failed" aria-label={`Delete “${title}”…`} onClick={() => setConfirming(true)}>
            Delete…
          </Button>
        )}
      </div>
    </article>
  );
}

/** The form for a new Note (no `note`) or for changing one: title, Markdown text, each file's caption, removing files, and adding files. */
function NoteForm({ note, onSaved, onStored, onCancel }: { note: Note | undefined; onSaved: (note: Note) => void; onStored: () => void; onCancel: () => void }) {
  const [title, setTitle] = useState(note?.title ?? "");
  const [text, setText] = useState(note?.text ?? "");
  // The Note as qbot last returned it: after a save that failed part way, a retry saves against it.
  const [base, setBase] = useState(note);
  const [removed, setRemoved] = useState<readonly string[]>([]);
  const kept = (base?.attachments ?? []).filter((attachment) => !removed.includes(attachment.id));
  const [captions, setCaptions] = useState<Readonly<Record<string, string>>>({});
  const caption = (attachment: NoteAttachment) => captions[attachment.id] ?? attachment.caption;
  const [picked, setPicked] = useState<readonly Picked[]>([]);
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const titleInput = useRef<HTMLInputElement>(null);
  useEffect(() => titleInput.current?.focus(), []);

  function pick(files: FileList | null) {
    const checked = [...(files ?? [])].map((file) => ({ file, refusal: attachmentRefusal(file.name, file.type, file.size) }));
    const refusals = checked.flatMap(({ refusal }) => (refusal === undefined ? [] : [refusal]));
    setError(refusals.length > 0 ? refusals.join(" ") : undefined);
    setPicked((before) => [...before, ...checked.flatMap(({ file, refusal }) => (refusal === undefined ? [{ file, caption: "" }] : []))]);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(undefined);
    let latest = base;
    let left = picked;
    try {
      latest = latest
        ? await changeNote(latest.id, { title, text, captions: Object.fromEntries(kept.map((attachment) => [attachment.id, caption(attachment)])) })
        : await createNote(title, text);
      for (const attachment of latest.attachments.filter(({ id }) => removed.includes(id))) latest = await removeAttachment(latest.id, attachment.id);
      while (left[0] !== undefined) {
        latest = await addAttachment(latest.id, left[0].file, left[0].caption);
        left = left.slice(1);
      }
      onSaved(latest);
    } catch (caught) {
      setError(problem(caught));
      setBase(latest);
      setPicked(left);
      if (latest !== base) onStored(); // part of it was saved: the list shows it
    } finally {
      setSaving(false);
    }
  }

  return (
    <form aria-label={base ? `Edit “${untitled(base)}”` : "New Note"} onSubmit={save} className="flex min-w-0 flex-col gap-4 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <Label className="flex flex-col items-stretch gap-1.5">
        Title
        <Input ref={titleInput} value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} />
      </Label>
      <Label className="flex flex-col items-stretch gap-1.5">
        Text (Markdown; links work)
        <Textarea value={text} onChange={(event) => setText(event.target.value)} rows={6} />
      </Label>
      {(kept.length > 0 || picked.length > 0) && (
        <ul aria-label="Files" className="m-0 flex list-none flex-col gap-2 p-0">
          {kept.map((attachment) => (
            <FileRow
              key={attachment.id}
              name={attachment.name}
              caption={caption(attachment)}
              onCaption={(value) => setCaptions({ ...captions, [attachment.id]: value })}
              onRemove={() => setRemoved([...removed, attachment.id])}
            />
          ))}
          {picked.map(({ file, caption: pickedCaption }, index) => (
            <FileRow
              key={`${file.name}-${index}`}
              name={file.name}
              caption={pickedCaption}
              onCaption={(value) => setPicked(picked.map((other, at) => (at === index ? { ...other, caption: value } : other)))}
              onRemove={() => setPicked(picked.filter((_, at) => at !== index))}
            />
          ))}
        </ul>
      )}
      <Label className="flex flex-col items-stretch gap-1.5">
        Add images, audio or video (up to 25 MB each)
        <Input
          type="file"
          multiple
          accept="image/*,audio/*,video/*"
          onChange={(event) => {
            pick(event.target.files);
            event.target.value = "";
          }}
        />
      </Label>
      {error !== undefined && (
        <p role="alert" className="m-0 text-sm text-failed">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" disabled={saving}>
          {saving ? "Saving…" : "Save Note"}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/** One file in the form, kept or newly picked: its caption, and Remove. */
function FileRow({ name, caption, onCaption, onRemove }: { name: string; caption: string; onCaption: (text: string) => void; onRemove: () => void }) {
  return (
    <li className="flex items-end gap-2">
      <Label className="flex flex-1 flex-col items-stretch gap-1.5">
        Caption for {name}
        <Input value={caption} onChange={(event) => onCaption(event.target.value)} maxLength={500} />
      </Label>
      <Button type="button" variant="ghost" aria-label={`Remove ${name}`} onClick={onRemove}>
        Remove
      </Button>
    </li>
  );
}
