import type { CSSProperties, ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";
import { splitFigures, textDirection } from "@/lib/text-direction";
import { cn } from "@/lib/utils";

/**
 * Where a link leads, or undefined to show its words without a link. The
 * renderer never links anything this hasn't returned.
 */
export type LinkRenderer = (href: string, content: ReactNode) => ReactNode | undefined;

/** The only schemes a link in text qbot wrote may have. */
const WEB_SCHEMES: ReadonlySet<string> = new Set(["http:", "https:", "mailto:"]);

/**
 * Links for text qbot wrote, which may carry what it read in mail or on a web
 * page (ADR-0001): only an absolute http, https or mailto
 * address becomes a link, opening in a new tab that can't reach back to this
 * one. Anything else (javascript:, data:, a relative path) stays plain words.
 */
export const webLink: LinkRenderer = (href, content) => {
  let url: URL;
  try {
    url = new URL(href);
  } catch {
    return undefined;
  }
  if (!WEB_SCHEMES.has(url.protocol)) return undefined;
  return (
    <a href={url.href} target="_blank" rel="noopener noreferrer" className="text-link underline underline-offset-2">
      {content}
    </a>
  );
};

/**
 * Markdown (GitHub flavour, a line break inside a paragraph kept as a break),
 * rendered with the design system's type: qbot's answers and the Owner's
 * Notes. Ported from software-factory. Raw HTML stays text, and images are shown as their
 * alt text, so nothing remote ever loads. `compact` is for chat bubbles, log
 * lines and Inbox rows: the size of the text around it, headings no bigger
 * than the text, and tight spacing. Hebrew text reads right to left, all of it: its lists, tables
 * and quotes too.
 */
export function Markdown({
  source,
  renderLink,
  compact = false,
  className,
  testId,
}: {
  source: string;
  renderLink: LinkRenderer;
  compact?: boolean;
  className?: string;
  testId?: string;
}) {
  const direction = textDirection(source);
  return (
    <div data-testid={testId} dir={direction} className={cn(compact ? "min-w-0 break-words [&>*+*]:mt-1.5" : "flex flex-col gap-3 text-base leading-[1.65] text-foreground", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkBreaks]} rehypePlugins={direction === "rtl" ? [figuresLeftToRight] : []} components={compact ? compactComponents(renderLink, source) : components(renderLink, source)} urlTransform={(url) => url}>
        {source}
      </ReactMarkdown>
    </div>
  );
}

/** The parts of a rendered tree that `figuresLeftToRight` reads. */
interface TreeNode {
  type: string;
  value?: string;
  tagName?: string;
  properties?: Record<string, unknown>;
  children?: TreeNode[];
}

/** Draws each run of figures (`3×5–6`) left to right inside right-to-left text; code is already. */
function figuresLeftToRight() {
  function walk(node: TreeNode) {
    node.children = node.children?.flatMap((child): TreeNode[] => {
      if (child.type !== "text" || child.value === undefined) {
        if (child.tagName !== "code" && child.tagName !== "pre") walk(child);
        return [child];
      }
      return splitFigures(child.value).map(({ text, figures }) => {
        const words = { type: "text", value: text };
        return figures ? { type: "element", tagName: "span", properties: { dir: "ltr" }, children: [words] } : words;
      });
    });
  }
  return walk;
}

/** A table column's own alignment (`:--`, `--:`), as the start or end of the line. */
function aligned(style: CSSProperties | undefined): CSSProperties | undefined {
  if (style?.textAlign === "left") return { ...style, textAlign: "start" };
  if (style?.textAlign === "right") return { ...style, textAlign: "end" };
  return style;
}

/**
 * What both variants draw the same way: links, images, text styles and task
 * boxes. An address written in angle brackets (`Dana <dana@example.com>`, as
 * mail writes it) keeps its brackets.
 */
function shared(renderLink: LinkRenderer, source: string): Components {
  return {
    code: ({ children }) => <code dir="ltr" className="rounded-sm bg-muted px-1 py-px font-mono text-[0.85em]">{children}</code>,
    strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
    a: ({ href, children, node }) => {
      const link = (href !== undefined && renderLink(href, children)) ?? children;
      const start = node?.position?.start.offset;
      return start !== undefined && source[start] === "<" ? <>&lt;{link}&gt;</> : <>{link}</>;
    },
    img: ({ alt }) => <>{alt ?? ""}</>,
    // A task list's box (`- [ ]`, `- [x]`): read-only, and named, since it has no label of its own.
    input: ({ type, checked }) =>
      type === "checkbox" ? <input type="checkbox" disabled aria-label={checked ? "Done" : "Not done"} checked={checked === true} className="me-1.5 align-middle" /> : null,
  };
}

/**
 * The compact variant: block flow (so a line clamp around it works) and small
 * margins. A heading is a bold line the text's size, not a heading element, so
 * what an agent writes in a chat bubble or a log line never adds to the page's
 * outline of headings.
 */
function compactComponents(renderLink: LinkRenderer, source: string): Components {
  const heading = ({ children }: { children?: ReactNode }) => <p className="m-0 leading-snug font-semibold">{children}</p>;
  return {
    ...shared(renderLink, source),
    h1: heading,
    h2: heading,
    h3: heading,
    h4: heading,
    h5: heading,
    h6: heading,
    p: ({ children }) => <p className="m-0">{children}</p>,
    ul: ({ children }) => <ul className="m-0 list-disc ps-5 marker:text-muted-foreground [&>li+li]:mt-0.5">{children}</ul>,
    ol: ({ children, start }) => (
      <ol start={start === 1 ? undefined : start} className="m-0 list-decimal ps-5 marker:text-muted-foreground [&>li+li]:mt-0.5">
        {children}
      </ol>
    ),
    li: ({ children }) => <li className="ps-0.5 [&>*+*]:mt-1">{children}</li>,
    blockquote: ({ children }) => <blockquote className="m-0 border-s-2 border-border ps-2.5 text-muted-foreground [&>*+*]:mt-1">{children}</blockquote>,
    hr: () => <hr className="my-1 border-border-subtle" />,
    pre: ({ children }) => (
      <pre dir="ltr" className="m-0 overflow-x-auto rounded-md border border-border-subtle bg-sidebar px-2.5 py-1.5 font-mono text-[0.85em] leading-normal [&>code]:bg-transparent [&>code]:p-0 [&>code]:text-[inherit]">
        {children}
      </pre>
    ),
    table: ({ children }) => (
      <div className="overflow-x-auto rounded-md border border-border-subtle">
        <table className="w-full border-collapse text-[0.9em]">{children}</table>
      </div>
    ),
    thead: ({ children }) => <thead className="bg-card text-muted-foreground">{children}</thead>,
    tr: ({ children }) => <tr className="border-b border-border-subtle last:border-0">{children}</tr>,
    th: ({ children, style }) => (
      <th scope="col" className="text-start border-b border-border-subtle px-2 py-1 font-medium" style={aligned(style)}>
        {children}
      </th>
    ),
    td: ({ children, style }) => (
      <td className="px-2 py-1" style={aligned(style)}>
        {children}
      </td>
    ),
  };
}

function components(renderLink: LinkRenderer, source: string): Components {
  return {
    ...shared(renderLink, source),
    h1: ({ children }) => <h1 className="m-0 mt-4 text-xl leading-snug font-semibold">{children}</h1>,
    h2: ({ children }) => <h2 className="m-0 mt-5 border-b border-border-subtle pb-1.5 text-lg leading-snug font-semibold first:mt-0">{children}</h2>,
    h3: ({ children }) => <h3 className="m-0 mt-3 text-base leading-snug font-semibold">{children}</h3>,
    h4: ({ children }) => <h4 className="m-0 mt-2 text-sm leading-snug font-semibold">{children}</h4>,
    h5: ({ children }) => <h5 className="m-0 mt-2 text-sm leading-snug font-semibold text-muted-foreground">{children}</h5>,
    h6: ({ children }) => <h6 className="m-0 mt-2 text-xs leading-snug font-semibold text-muted-foreground uppercase">{children}</h6>,
    p: ({ children }) => <p className="m-0">{children}</p>,
    ul: ({ children }) => <ul className="m-0 flex list-disc flex-col gap-1 ps-5 marker:text-muted-foreground">{children}</ul>,
    ol: ({ children, start }) => (
      <ol start={start === 1 ? undefined : start} className="m-0 flex list-decimal flex-col gap-1 ps-6 marker:text-muted-foreground">
        {children}
      </ol>
    ),
    li: ({ children }) => <li className="ps-1 [&>p]:mb-1.5">{children}</li>,
    blockquote: ({ children }) => <blockquote className="m-0 flex flex-col gap-2 border-s-2 border-border ps-3.5 text-muted-foreground">{children}</blockquote>,
    hr: () => <hr className="my-2 border-border-subtle" />,
    pre: ({ children }) => (
      <pre dir="ltr" className="m-0 overflow-x-auto rounded-lg border border-border-subtle bg-sidebar px-3.5 py-3 font-mono text-xs leading-relaxed [&>code]:bg-transparent [&>code]:p-0 [&>code]:text-[inherit]">
        {children}
      </pre>
    ),
    table: ({ children }) => (
      <div className="overflow-x-auto rounded-lg border border-border-subtle">
        <table className="w-full border-collapse text-sm">{children}</table>
      </div>
    ),
    thead: ({ children }) => <thead className="bg-card text-muted-foreground">{children}</thead>,
    tr: ({ children }) => <tr className="border-b border-border-subtle last:border-0">{children}</tr>,
    th: ({ children, style }) => (
      <th scope="col" className="text-start border-b border-border-subtle px-3 py-2 font-medium" style={aligned(style)}>
        {children}
      </th>
    ),
    td: ({ children, style }) => (
      <td className="px-3 py-2" style={aligned(style)}>
        {children}
      </td>
    ),
  };
}
