import { describe, expect, it } from "vitest";
import {
  accessLine,
  connectionNameProblem,
  connectionNeeds,
  readsToAllow,
  secretToPaste,
  signInReturn,
  startingAccess,
  toolCountLine,
  toolsNeeds,
  waitingSummary,
  type McpConnection,
  type McpTool,
} from "./connections";

function tool(overrides: Partial<McpTool> = {}): McpTool {
  return {
    name: "search_tasks",
    modelName: "tasks__search_tasks",
    switch: "ask",
    kind: "read",
    serverKind: "read",
    relabelled: false,
    description: "Searches the tasks.",
    inputSchema: { type: "object" },
    review: null,
    was: null,
    needsMore: false,
    unusable: null,
    version: "v1",
    onWarning: null,
    ...overrides,
  };
}

function connection(tools: McpTool[]): McpConnection {
  return {
    name: "tasks",
    url: "https://tasks.mcp.example/mcp",
    host: "tasks.mcp.example",
    signIn: "oauth",
    header: null,
    operator: "mcp.example",
    sameOperator: [],
    mayReceiveReads: false,
    publicAnswers: false,
    status: "connected",
    problem: null,
    signedIn: true,
    oauthIssuer: null,
    signInProblem: null,
    access: null,
    grantedScopes: null,
    grantedMore: false,
    checkedAt: null,
    tools,
  };
}

describe("connectionNameProblem", () => {
  it("takes lowercase names with single hyphens", () => {
    expect(connectionNameProblem("")).toBeUndefined();
    expect(connectionNameProblem("google-calendar")).toBeUndefined();
    expect(connectionNameProblem("Tasks")).toMatch(/^Lowercase letters/);
    expect(connectionNameProblem("a--b")).toMatch(/^Lowercase letters/);
    expect(connectionNameProblem("a".repeat(25))).toMatch(/^Lowercase letters/);
  });
});

describe("waitingSummary", () => {
  it("counts the new and changed tools, not the gone ones", () => {
    expect(waitingSummary(connection([tool()]))).toBeUndefined();
    expect(waitingSummary(connection([tool({ review: "new" }), tool({ review: "gone" })]))).toBe("1 tool waits for your review.");
    expect(waitingSummary(connection([tool({ review: "new" }), tool({ review: "changed" })]))).toBe("2 tools wait for your review.");
  });
});

describe("readsToAllow", () => {
  it("is the listed reads not yet On", () => {
    const reads = readsToAllow(
      connection([
        tool({ name: "a" }),
        tool({ name: "b", switch: "on" }),
        tool({ name: "c", kind: "action" }),
        tool({ name: "d", review: "gone" }),
        tool({ name: "e", switch: "off" }),
      ]),
    );
    expect(reads.map((t) => t.name)).toEqual(["a", "e"]);
  });
});

describe("signInReturn", () => {
  it("reads what the authorization server sent back", () => {
    expect(signInReturn("?code=c1&state=s1&iss=https%3A%2F%2Fauth.example")).toEqual({ state: "s1", code: "c1", iss: "https://auth.example" });
    expect(signInReturn("?error=access_denied&error_description=No&state=s2")).toEqual({ state: "s2", error: "access_denied", errorDescription: "No" });
    expect(signInReturn("?code=c1")).toBeUndefined();
  });
});

describe("secretToPaste", () => {
  const base = connection([]);
  it("asks a header-token connection that isn't connected for its token", () => {
    expect(secretToPaste({ ...base, signIn: "header-token", status: "not-connected", signedIn: false })).toBe("token");
    expect(secretToPaste({ ...base, signIn: "header-token", status: "needs-attention", signedIn: false })).toBe("token");
    expect(secretToPaste({ ...base, signIn: "header-token", status: "connected", signedIn: false })).toBeUndefined();
  });
  it("offers an OAuth connection that isn't signed in the Owner's own client", () => {
    expect(secretToPaste({ ...base, signIn: "oauth", status: "not-connected", signedIn: false })).toBe("client");
    expect(secretToPaste({ ...base, signIn: "oauth", status: "connected", signedIn: true })).toBeUndefined();
  });
  it("asks nothing of a connection that signs in with nothing", () => {
    expect(secretToPaste({ ...base, signIn: "none", status: "not-connected", signedIn: false })).toBeUndefined();
  });
});

describe("toolCountLine", () => {
  it("counts the tools by their switch", () => {
    expect(toolCountLine(connection([]))).toBe("No tools");
    expect(toolCountLine(connection([tool({ switch: "on" })]))).toBe("1 tool: 1 On · 0 Ask · 0 Off");
    expect(
      toolCountLine(
        connection([
          ...Array.from({ length: 3 }, () => tool({ switch: "on" })),
          ...Array.from({ length: 5 }, () => tool({ switch: "ask" })),
          ...Array.from({ length: 4 }, () => tool({ switch: "off" })),
        ]),
      ),
    ).toBe("12 tools: 3 On · 5 Ask · 4 Off");
  });
});

describe("what needs the Owner on a card", () => {
  it("is nothing for a connected connection whose tools are all reviewed", () => {
    expect(connectionNeeds(connection([tool(), tool({ review: "gone" })]))).toBe("");
    expect(toolsNeeds(connection([tool(), tool({ review: "gone" })]))).toBe("");
  });

  it("is a connection that isn't connected, or needs attention", () => {
    expect(connectionNeeds({ ...connection([]), status: "not-connected" })).not.toBe("");
    expect(connectionNeeds({ ...connection([]), status: "needs-attention" })).not.toBe("");
    expect(connectionNeeds({ ...connection([]), status: "needs-attention" })).not.toBe(connectionNeeds({ ...connection([]), status: "not-connected" }));
  });

  it("is each tool marked New or Changed, at its version, on the card and its tool list", () => {
    const changed = connection([tool({ name: "create_task", review: "changed", version: "v2" })]);
    expect(toolsNeeds(changed)).not.toBe("");
    expect(connectionNeeds(changed)).not.toBe("");
    expect(toolsNeeds(connection([tool({ name: "create_task", review: "new", version: "v1" })]))).not.toBe("");
    // A newer change is something new for the Owner.
    expect(toolsNeeds(connection([tool({ name: "create_task", review: "changed", version: "v3" })]))).not.toBe(toolsNeeds(changed));
  });
});

describe("what a sign-in lets qbot do", () => {
  it("starts a new connection read-only, and one signed in before at what it had", () => {
    const base = connection([]);
    expect(startingAccess({ ...base, access: null, checkedAt: null })).toBe("read-only");
    expect(startingAccess({ ...base, access: null, checkedAt: "2026-12-25T08:00:00Z" })).toBe("full");
    expect(startingAccess({ ...base, access: "read-only", checkedAt: "2026-12-25T08:00:00Z" })).toBe("read-only");
  });

  it("says what was granted, only while signed in", () => {
    const base = { ...connection([]), signedIn: true };
    expect(accessLine({ ...base, access: "read-only" })).toBe("Access: read-only");
    expect(accessLine({ ...base, access: "full" })).toBe("Access: full");
    expect(accessLine({ ...base, access: null })).toContain("Sign in again to see it");
    expect(accessLine({ ...base, access: "full", signedIn: false })).toBeUndefined();
  });
});
