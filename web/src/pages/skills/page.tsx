import { FileArchive, FileText, FolderUp, Trash2 } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type ChangeEvent } from "react";
import { Page } from "@/components/shell/page";
import { Button } from "@/components/ui/button";
import { CollapseAll, CollapseToggle } from "@/components/ui/collapsible";
import { api, problem } from "@/lib/api";
import { useOpenCards, type OpenCards } from "@/lib/open-cards";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import {
  firstLine,
  originText,
  reviewFiles,
  reviewZip,
  shortVersion,
  sizeText,
  skillNeeds,
  skillsSummary,
  type Checked,
  type Review,
  type Skill,
  type SkillsView,
} from "./skills";

/**
 * The Skills page: the Owner's Skill library. Add one by uploading a folder, a SKILL.md or a zip (it
 * is checked and shown for review first), switch each on or off, or remove it. A Skill the Owner
 * approved from Save as skill shows up here too.
 */
export default function SkillsPage() {
  const [view, setView] = useState<SkillsView>();
  const [loadError, setLoadError] = useState<string>();
  const [checked, setChecked] = useState<Checked>();
  const [refusal, setRefusal] = useState<string>();
  const [busy, setBusy] = useState(false);
  const folderInput = useRef<HTMLInputElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const zipInput = useRef<HTMLInputElement>(null);
  // Each Skill shows open or closed as the Owner left it, collapsed by default (qbot#40).
  const cards = useOpenCards("skill");

  const load = useCallback(async () => {
    try {
      setView(await api<SkillsView>("/api/skills"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    // React has no prop for it: the folder picker.
    folderInput.current?.setAttribute("webkitdirectory", "");
  }, []);

  async function picked(event: ChangeEvent<HTMLInputElement>, check: (files: File[]) => Promise<Checked>) {
    const files = [...(event.target.files ?? [])];
    event.target.value = "";
    if (files.length === 0) return;
    setBusy(true);
    cancel();
    try {
      setChecked(await check(files));
    } catch (caught) {
      setRefusal(problem(caught));
    } finally {
      setBusy(false);
    }
  }

  async function add() {
    if (checked === undefined) return;
    setBusy(true);
    try {
      const added = await api<Skill>("/api/skills", { body: { files: checked.files, version: checked.review.version } });
      showToast({ kind: "success", title: `Added ${added.name}, enabled`, description: "qbot loads it when a request fits it." });
      cancel();
      await load();
    } catch (caught) {
      setRefusal(problem(caught));
    } finally {
      setBusy(false);
    }
  }

  function cancel() {
    setChecked(undefined);
    setRefusal(undefined);
  }

  const skills = view?.skills;
  return (
    <Page
      title="Skills"
      summary={skills === undefined ? undefined : skillsSummary(skills)}
      actions={
        <>
          <input ref={folderInput} type="file" multiple hidden aria-label="Upload a folder" onChange={(event) => void picked(event, reviewFiles)} />
          <input ref={fileInput} type="file" accept=".md,text/markdown" hidden aria-label="Upload a SKILL.md" onChange={(event) => void picked(event, reviewFiles)} />
          <input ref={zipInput} type="file" accept=".zip,.skill,application/zip" hidden aria-label="Upload a zip" onChange={(event) => void picked(event, ([zip]) => reviewZip(zip!))} />
          <Button size="sm" variant="outline" disabled={busy} onClick={() => fileInput.current?.click()}>
            <FileText aria-hidden />
            Upload a SKILL.md
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => zipInput.current?.click()}>
            <FileArchive aria-hidden />
            Upload a zip
          </Button>
          <Button size="sm" disabled={busy} onClick={() => folderInput.current?.click()}>
            <FolderUp aria-hidden />
            Upload a folder
          </Button>
        </>
      }
    >
      <div className="flex max-w-3xl flex-col gap-6">
        <p className="m-0 text-sm text-muted-foreground">
          A Skill is a folder of instructions with a SKILL.md. qbot reads one when a request fits its description. Skills are instructions only: qbot has no
          shell, so scripts are left out.
        </p>
        {refusal !== undefined && (
          <p role="alert" className="m-0 rounded-lg border border-failed/40 px-3 py-2 text-sm text-failed">
            Couldn&apos;t add that Skill: {refusal}
          </p>
        )}
        {checked !== undefined && <ReviewPanel review={checked.review} busy={busy} onAdd={() => void add()} onCancel={cancel} />}
        {loadError !== undefined && (
          <p role="alert" className="m-0 text-sm text-failed">
            Couldn&apos;t load your Skills: {loadError}
          </p>
        )}
        {view?.crowded != null && (
          <p role="status" className="m-0 rounded-lg border border-needs-you/40 px-3 py-2 text-sm text-needs-you">
            {view.crowded} Skills are enabled. Each one&apos;s description goes with every request, which costs tokens: disable the ones you don&apos;t use.
          </p>
        )}
        {skills !== undefined && skills.length === 0 && (
          <div className="flex flex-col gap-1 rounded-xl border border-dashed border-border px-6 py-10 text-center">
            <p className="m-0 text-sm text-foreground">No Skills yet.</p>
            <p className="m-0 text-sm text-muted-foreground">Upload a folder or a zip with a SKILL.md, or press Save as skill under an answer in the chat.</p>
          </div>
        )}
        {skills !== undefined && skills.length > 0 && (
          <div className="flex flex-col gap-2">
            <CollapseAll
              onCollapseAll={() => skills.forEach((skill) => cards.setOpen(skill.name, false, skillNeeds(skill)))}
              onExpandAll={() => skills.forEach((skill) => cards.setOpen(skill.name, true, skillNeeds(skill)))}
            />
            <ul aria-label="Skills" className="m-0 flex list-none flex-col gap-3 p-0">
              {skills.map((skill) => (
                <SkillItem key={skill.name} skill={skill} cards={cards} onChanged={load} />
              ))}
            </ul>
          </div>
        )}
      </div>
    </Page>
  );
}

/** An upload, checked: what would be added, before the Owner adds it. */
function ReviewPanel({ review, busy, onAdd, onCancel }: { review: Review; busy: boolean; onAdd: () => void; onCancel: () => void }) {
  return (
    <section aria-label={`Review ${review.name}`} className="flex flex-col gap-2 rounded-xl border border-border bg-card px-4 py-3">
      <p className="m-0 text-xs text-muted-foreground">Review before adding · version {shortVersion(review.version)}</p>
      <p className="m-0 text-sm font-medium">{review.name}</p>
      <p className="m-0 text-sm break-words">{review.description}</p>
      <ul aria-label="Files" className="m-0 flex list-none flex-col gap-0.5 p-0 font-mono text-xs text-muted-foreground">
        {review.files.map((file) => (
          <li key={file.path}>
            {file.path} · {sizeText(file.size)}
          </li>
        ))}
      </ul>
      {review.scripts.length > 0 && (
        <p role="note" className="m-0 rounded-lg border border-needs-you/40 px-3 py-2 text-sm break-words text-needs-you">
          Left out, because qbot can&apos;t run scripts: {review.scripts.join(", ")}. Whatever the Skill does with {review.scripts.length === 1 ? "it" : "them"} won&apos;t
          work.
        </p>
      )}
      {review.skipped.length > 0 && <p className="m-0 text-xs text-muted-foreground">Left out: {review.skipped.join(", ")}</p>}
      <div className="flex gap-2 pt-1">
        <Button size="sm" disabled={busy} onClick={onAdd}>
          Add {review.name}
        </Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </section>
  );
}

/**
 * One Skill: what it's for, its version and files, its switch, and Remove. Collapsed, it is its
 * name, the first line of its description, and its switch; one qbot leaves out opens anyway.
 */
function SkillItem({ skill, cards, onChanged }: { skill: Skill; cards: OpenCards; onChanged: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const bodyId = useId();
  const needs = skillNeeds(skill);
  const open = cards.isOpen(skill.name, needs);
  const path = `/api/skills/${encodeURIComponent(skill.name)}`;

  async function change(work: () => Promise<unknown>, done: string) {
    setBusy(true);
    try {
      await work();
      showToast({ kind: "success", title: done });
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't change it", description: problem(caught) });
    } finally {
      setBusy(false);
      setRemoving(false);
      await onChanged();
    }
  }

  const toggle = () =>
    change(() => api<Skill>(`${path}/enabled`, { method: "PUT", body: { enabled: !skill.enabled } }), `${skill.enabled ? "Disabled" : "Enabled"} ${skill.name}`);
  const remove = () => change(() => api<null>(path, { method: "DELETE" }), `Removed ${skill.name}`);

  return (
    <li aria-label={skill.name} className="flex min-w-0 flex-col gap-2 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <div className="flex items-start justify-between gap-3">
        <CollapseToggle open={open} onOpenChange={(next) => cards.setOpen(skill.name, next, needs)} controls={bodyId} className="flex-1">
          <span className="flex min-w-0 flex-col gap-1">
            <span className="text-sm font-medium break-words">{skill.name}</span>
            {!open && (
              <>
                {" "}
                <span className="truncate text-sm text-muted-foreground">{firstLine(skill.description)}</span>
              </>
            )}
          </span>
        </CollapseToggle>
        <label className="flex shrink-0 items-center gap-2 text-xs">
          <input
            type="checkbox"
            role="switch"
            checked={skill.enabled}
            disabled={busy}
            onChange={() => void toggle()}
            aria-label={`Enable ${skill.name}`}
            className="size-4 accent-primary"
          />
          <span className={cn(skill.enabled ? "text-done" : "text-muted-foreground")}>{skill.enabled ? "Enabled" : "Disabled"}</span>
        </label>
      </div>
      <div id={bodyId} hidden={!open} className="flex flex-col gap-2 pl-5.5">
        <p className="m-0 text-sm break-words text-muted-foreground">{skill.description}</p>
        <p className="m-0 text-xs text-muted-foreground">
          Version {shortVersion(skill.version)} · {originText(skill)} · {skill.files.length === 1 ? "1 file" : `${skill.files.length} files`}
        </p>
        {skill.problem !== null && (
          <p role="alert" className="m-0 text-sm text-failed">
            {skill.problem}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {removing ? (
            <>
              <span className="text-sm">Remove {skill.name}? This can&apos;t be undone.</span>
              <Button size="xs" variant="destructive" disabled={busy} onClick={() => void remove()}>
                Remove
              </Button>
              <Button size="xs" variant="outline" disabled={busy} onClick={() => setRemoving(false)}>
                Keep
              </Button>
            </>
          ) : (
            <Button size="xs" variant="ghost" disabled={busy} onClick={() => setRemoving(true)}>
              <Trash2 aria-hidden />
              Remove…
            </Button>
          )}
        </div>
      </div>
    </li>
  );
}
