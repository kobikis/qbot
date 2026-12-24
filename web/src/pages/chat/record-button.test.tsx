import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clockText, RecordButton, withHeard } from "./record-button";

const stopTrack = vi.fn();
const getUserMedia = vi.fn();

class FakeRecorder {
  mimeType = "audio/webm";
  ondataavailable?: (event: { data: Blob }) => void;
  onstop?: () => void;
  start() {}
  stop() {
    this.ondataavailable?.({ data: new Blob(["said"]) });
    this.onstop?.();
  }
}

beforeEach(() => {
  getUserMedia.mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] });
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

function answering(status: number, body: unknown) {
  const fetched = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetched);
  return fetched;
}

describe("RecordButton", () => {
  it("records, stops, and hands over the words", async () => {
    const fetched = answering(200, { text: "call the bank" });
    const onHeard = vi.fn();
    render(<RecordButton onHeard={onHeard} onProblem={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Stop/ }));

    await waitFor(() => expect(onHeard).toHaveBeenCalledWith("call the bank"));
    expect(stopTrack).toHaveBeenCalledOnce();
    expect(JSON.parse((fetched.mock.calls[0]?.[1] as RequestInit).body as string)).toEqual({ data: btoa("said") });
    await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "Record" }).disabled).toBe(false));
  });

  it("says why it couldn't hear", async () => {
    answering(422, { detail: "I couldn't hear any words in that recording." });
    const onProblem = vi.fn();
    render(<RecordButton onHeard={vi.fn()} onProblem={onProblem} />);

    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Stop/ }));

    await waitFor(() => expect(onProblem).toHaveBeenLastCalledWith("I couldn't hear any words in that recording."));
  });

  it("says when the browser refuses the microphone", async () => {
    getUserMedia.mockRejectedValue(new DOMException("no", "NotAllowedError"));
    const onProblem = vi.fn();
    render(<RecordButton onHeard={vi.fn()} onProblem={onProblem} />);

    fireEvent.click(screen.getByRole("button", { name: "Record" }));

    await waitFor(() => expect(onProblem).toHaveBeenLastCalledWith(expect.stringContaining("didn't let qbot use the microphone")));
  });

  it("lets the microphone go when the page is left, and sends nothing", async () => {
    const fetched = answering(200, { text: "never" });
    const { unmount } = render(<RecordButton onHeard={vi.fn()} onProblem={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    await screen.findByRole("button", { name: /^Stop/ });

    unmount();

    expect(stopTrack).toHaveBeenCalledOnce();
    expect(fetched).not.toHaveBeenCalled();
  });
});

it("tells the time and puts what was heard after what is typed", () => {
  expect(clockText(65)).toBe("1:05");
  expect(withHeard(" ", "hello")).toBe("hello");
  expect(withHeard("About Lisbon: ", "what should I pack?")).toBe("About Lisbon: what should I pack?");
});
