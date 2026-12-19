import { describe, expect, it } from "vitest";
import { connectionNameProblem, readsToAllow, secretToPaste, signInReturn, waitingSummary, type McpConnection, type McpTool } from "./connections";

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
    status: "connected",
    problem: null,
    signedIn: true,
    oauthIssuer: null,
    signInProblem: null,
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
