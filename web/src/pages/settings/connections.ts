/**
 * MCP connections as /api/mcp sends them (qbot.mcp.routes, qbot#16), and the words Settings →
 * Connections builds from them. Everything a server wrote (a description, a schema) is shown as
 * plain text.
 */

export type Switch = "off" | "ask" | "on";
export type Kind = "read" | "action";
export type SignIn = "none" | "header-token" | "oauth";
export type Review = "new" | "changed" | "gone";
/** What an OAuth sign-in lets qbot do (qbot.mcp.scopes, qbot#98). */
export type Access = "read-only" | "full";

export interface ToolDefinition {
  readonly name: string;
  readonly description: string;
  readonly inputSchema: Record<string, unknown>;
  readonly kind: Kind;
}

export interface McpTool {
  readonly name: string;
  /** The name the model calls it by. */
  readonly modelName: string;
  readonly switch: Switch;
  readonly kind: Kind;
  /** What the server says it is; the Owner may have relabelled it. */
  readonly serverKind: Kind;
  readonly relabelled: boolean;
  readonly description: string;
  readonly inputSchema: Record<string, unknown>;
  readonly review: Review | null;
  /** For a changed tool: what the Owner reviewed before. */
  readonly was: ToolDefinition | null;
  /** It changes things and the sign-in is read-only: Off until the Owner signs in with more. */
  readonly needsMore: boolean;
  readonly unusable: string | null;
  /** Sent back with a switch or a review, so it's set on what the page showed. */
  readonly version: string;
  /** For an action: the warning shown before it goes On. */
  readonly onWarning: string | null;
}

export interface McpConnection {
  readonly name: string;
  readonly url: string;
  readonly host: string;
  readonly signIn: SignIn;
  readonly header: string | null;
  readonly operator: string;
  readonly sameOperator: readonly string[];
  readonly mayReceiveReads: boolean;
  readonly publicAnswers: boolean;
  readonly status: "connected" | "not-connected" | "needs-attention";
  readonly problem: string | null;
  readonly signedIn: boolean;
  readonly oauthIssuer: string | null;
  readonly signInProblem: string | null;
  /** Null: signed in before qbot kept it, or never. */
  readonly access: Access | null;
  readonly grantedScopes: readonly string[] | null;
  /** The Owner chose read-only, and the server granted more all the same. */
  readonly grantedMore: boolean;
  readonly checkedAt: string | null;
  readonly tools: readonly McpTool[];
}

export interface OfficialServer {
  readonly id: string;
  readonly name: string;
  readonly vendor: string;
  readonly url: string;
  readonly signIn: SignIn;
  readonly note: string;
}

export interface McpPage {
  readonly connections: readonly McpConnection[];
  readonly official: readonly OfficialServer[];
  readonly redirectUri: string;
}

/** The scopes each choice asks for; `readOnly` is null where the server offers no such choice. */
export interface SignInChoice {
  readonly readOnly: readonly string[] | null;
  readonly full: readonly string[];
}

export interface SignInFinished {
  readonly name: string;
  readonly outcome: string;
  readonly words: string;
}

export const SWITCH_CHOICES: readonly { value: Switch; label: string }[] = [
  { value: "off", label: "Off" },
  { value: "ask", label: "Ask" },
  { value: "on", label: "On" },
];

export const SIGN_IN_LABELS: Record<SignIn, string> = {
  oauth: "OAuth",
  "header-token": "Header token",
  none: "None",
};

export const STATUS_LABELS: Record<McpConnection["status"], string> = {
  connected: "Connected",
  "not-connected": "Not connected",
  "needs-attention": "Needs attention",
};

export const REVIEW_LABELS: Record<Review, string> = {
  new: "New",
  changed: "Changed",
  gone: "Gone",
};

/** The name rule, as qbot.mcp.definitions checks it. */
export const CONNECTION_NAME = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;
export const CONNECTION_NAME_LIMIT = 24;

export function connectionNameProblem(name: string): string | undefined {
  if (name === "") return undefined;
  if (name.length > CONNECTION_NAME_LIMIT || !CONNECTION_NAME.test(name)) {
    return `Lowercase letters, digits and single hyphens, at most ${CONNECTION_NAME_LIMIT}, starting with a letter.`;
  }
  return undefined;
}

/**
 * The secret a connection's card asks for, if any: a header-token connection's token until it
 * connects, or, until an OAuth connection signs in, the Owner's own OAuth client (for a server
 * that doesn't register qbot by itself). How a connection imported from software-factory
 * (qbot#22), which comes with no secret, gets one.
 */
export function secretToPaste(connection: McpConnection): "token" | "client" | undefined {
  if (connection.signIn === "header-token") return connection.status === "connected" ? undefined : "token";
  if (connection.signIn === "oauth") return connection.signedIn ? undefined : "client";
  return undefined;
}

/**
 * What a sign-in starts out set to: what the connection has now; full access for one signed in
 * before qbot kept it (so signing in again changes nothing unasked); read-only for a new one.
 */
export function startingAccess(connection: McpConnection): Access {
  return connection.access ?? (connection.checkedAt === null ? "read-only" : "full");
}

/** The card's line on what the last sign-in was granted, if qbot is signed in. */
export function accessLine(connection: McpConnection): string | undefined {
  if (!connection.signedIn) return undefined;
  if (connection.access === null) return "Access: not known, since you signed in before qbot kept it. Sign in again to see it, or to give less.";
  return connection.access === "read-only" ? "Access: read-only" : "Access: full";
}

/** What the card says about the tools waiting for the Owner, if any. */
export function waitingSummary(connection: McpConnection): string | undefined {
  const waiting = connection.tools.filter((tool) => tool.review !== null && tool.review !== "gone");
  if (waiting.length === 0) return undefined;
  return waiting.length === 1 ? "1 tool waits for your review." : `${waiting.length} tools wait for your review.`;
}

/** The collapsed card's count of its tools by switch: "12 tools: 3 On · 5 Ask · 4 Off". */
export function toolCountLine(connection: McpConnection): string {
  const count = connection.tools.length;
  if (count === 0) return "No tools";
  const by = SWITCH_CHOICES.toReversed()
    .map(({ value, label }) => `${connection.tools.filter((tool) => tool.switch === value).length} ${label}`)
    .join(" · ");
  return `${count === 1 ? "1 tool" : `${count} tools`}: ${by}`;
}

/**
 * What on a connection's tool list waits for the Owner (each New or Changed tool, at its version),
 * as a signature for the card's remembered open state; "" for nothing.
 */
export function toolsNeeds(connection: McpConnection): string {
  return connection.tools
    .filter((tool) => tool.review === "new" || tool.review === "changed")
    .map((tool) => `${tool.review}:${tool.name}@${tool.version}`)
    .join(" ");
}

/** What on a connection's card needs the Owner: not connected, needs attention, or tools to review. */
export function connectionNeeds(connection: McpConnection): string {
  return [connection.status === "connected" ? "" : connection.status, toolsNeeds(connection)].filter((part) => part !== "").join(" ");
}

/** The reads still short of On: what "Allow all reads" switches (one not yet reviewed still waits). */
export function readsToAllow(connection: McpConnection): readonly McpTool[] {
  return connection.tools.filter((tool) => tool.kind === "read" && tool.switch !== "on" && tool.review !== "gone" && tool.unusable === null);
}

/** The schema as plain text, for the card. */
export function schemaText(schema: Record<string, unknown>): string {
  return JSON.stringify(schema, null, 2);
}

/** The fields an authorization server sent back to /settings/connections/signed-in. */
export function signInReturn(search: string): Record<string, string> | undefined {
  const query = new URLSearchParams(search);
  const state = query.get("state");
  if (state === null) return undefined;
  const fields: Record<string, string> = { state };
  for (const [from, to] of [
    ["code", "code"],
    ["error", "error"],
    ["error_description", "errorDescription"],
    ["iss", "iss"],
  ] as const) {
    const value = query.get(from);
    if (value !== null) fields[to] = value;
  }
  return fields;
}
