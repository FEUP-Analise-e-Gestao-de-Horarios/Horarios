import { MutationObserver, QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { sessionMutationScope } from "./sessionMutations";

/** A save that records when it starts and ends, and only ends once released. */
function recordedSaves() {
  const log: string[] = [];
  const release = new Map<string, () => void>();
  const mutationFn = async (name: string) => {
    log.push(`start:${name}`);
    await new Promise<void>((resolve) => release.set(name, resolve));
    log.push(`end:${name}`);
    return name;
  };
  return { log, release, mutationFn };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 10));

describe("sessionMutationScope", () => {
  it("holds a later save for the same project until the earlier one has finished", async () => {
    const { log, release, mutationFn } = recordedSaves();
    const observer = new MutationObserver(new QueryClient(), {
      scope: sessionMutationScope("1"),
      mutationFn,
    });

    const change = observer.mutate("change");
    const undo = observer.mutate("undo");
    await vi.waitFor(() => expect(log).toEqual(["start:change"]));
    await settle();
    // The undo has not been sent: it waits for the change it undoes.
    expect(log).toEqual(["start:change"]);

    release.get("change")?.();
    await vi.waitFor(() => expect(log).toContain("start:undo"));
    release.get("undo")?.();
    await Promise.all([change, undo]);
    expect(log).toEqual(["start:change", "end:change", "start:undo", "end:undo"]);
  });

  it("does not make saves for different projects wait for each other", async () => {
    const { log, release, mutationFn } = recordedSaves();
    const client = new QueryClient();
    const one = new MutationObserver(client, { scope: sessionMutationScope("1"), mutationFn });
    const two = new MutationObserver(client, { scope: sessionMutationScope("2"), mutationFn });

    const first = one.mutate("first");
    const second = two.mutate("second");
    await vi.waitFor(() => expect(log).toEqual(["start:first", "start:second"]));

    release.get("first")?.();
    release.get("second")?.();
    await Promise.all([first, second]);
  });
});
