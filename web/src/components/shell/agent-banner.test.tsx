import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { AgentBanner, bannerWords, type AgentStatus } from "./agent-banner";

afterEach(() => vi.unstubAllGlobals());

const DOCKER = "Docker isn't running, so qbot's agent can't start. Start Docker Desktop.";

describe("the agent's banner", () => {
  test("says nothing while the agent is up", () => {
    expect(bannerWords({ state: "up", problem: null, waiting: 0 })).toBeUndefined();
  });

  test("says why the agent is down and that Tasks wait for it", () => {
    expect(bannerWords({ state: "down", problem: DOCKER, waiting: 0 })).toEqual({
      title: "qbot's agent is down",
      detail: `${DOCKER} Tasks you ask wait until it's back.`,
    });
    expect(bannerWords({ state: "down", problem: DOCKER, waiting: 1 })?.detail).toBe(`${DOCKER} 1 Task waits until it's back.`);
    expect(bannerWords({ state: "restarting", problem: null, waiting: 3 })).toEqual({
      title: "qbot's agent is restarting",
      detail: "3 Tasks wait until it's back.",
    });
  });

  test("shows while the agent is down, from the app's status", async () => {
    const status: AgentStatus = { state: "down", problem: DOCKER, waiting: 2 };
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify(status), { status: 200 })),
    );

    render(<AgentBanner />);

    const banner = await screen.findByRole("status", { name: "qbot's agent is down" });
    expect(banner.textContent).toContain("Start Docker Desktop. 2 Tasks wait until it's back.");
  });
});
