import { describe, expect, it } from "vitest";
import type { SessionResponse, WeekBlockResponse } from "@/types/project/sessions";
import {
  applySessionOverrides,
  buildSessionOverride,
  changedFields,
  overrideToPatch,
  patchTargets,
  recurringSlices,
  resolveClasses,
  revertOverride,
  revertPatchFor,
  settleSaves,
  swapOverrides,
  type OverrideLookups,
} from "./useLocalSessionEdits";
import type { EventDrawerFormState } from "./useEventDrawerForm";
import type { WeekGridEvent } from "./WeekGrid";

function session(partial: Partial<SessionResponse> & { id: string }): SessionResponse {
  return {
    original_block_id: "b",
    week: "2026-01-01",
    weekday: "monday",
    start_time: 800,
    duration: 2,
    type: "TP",
    teachers: [],
    subjects: [],
    classes: [],
    rooms: [],
    ...partial,
  };
}

function block(sessions: SessionResponse[]): WeekBlockResponse {
  return { weeks: ["2026-01-01"], sessions };
}

describe("applySessionOverrides", () => {
  it("returns the input untouched when there are no overrides", () => {
    const blocks = [block([session({ id: "s1" })])];
    expect(applySessionOverrides(blocks, {})).toBe(blocks);
  });

  it("passes undefined through", () => {
    expect(
      applySessionOverrides(undefined, {
        s1: { weekday: "tuesday", start_time: 900, duration: 4 },
      }),
    ).toBeUndefined();
  });

  it("patches only the matching session's slot", () => {
    const blocks = [block([session({ id: "s1" }), session({ id: "s2", weekday: "friday" })])];
    const result = applySessionOverrides(blocks, {
      s1: { weekday: "wednesday", start_time: 1030, duration: 4 },
    });
    const sessions = result?.[0]?.sessions ?? [];
    expect(sessions[0]).toMatchObject({
      id: "s1",
      weekday: "wednesday",
      start_time: 1030,
      duration: 4,
    });
    expect(sessions[1]).toMatchObject({
      id: "s2",
      weekday: "friday",
      start_time: 800,
      duration: 2,
    });
  });

  it("keeps blocks without a matching session referentially stable", () => {
    const matched = block([session({ id: "s1" })]);
    const untouched = block([session({ id: "s2" })]);
    const result = applySessionOverrides([matched, untouched], {
      s1: { weekday: "tuesday", start_time: 900, duration: 2 },
    });
    expect(result![1]).toBe(untouched);
    expect(result![0]).not.toBe(matched);
  });
});

function form(partial: Partial<EventDrawerFormState>): EventDrawerFormState {
  return {
    selectedUcOverride: "",
    selectedDocenteOverride: [],
    selectedSalaOverride: [],
    selectedTurmasOverride: [],
    selectedWeekday: "monday",
    startTime: "08:00",
    durationSlots: 2,
    ...partial,
  };
}

const lookups: OverrideLookups = {
  teachersById: new Map([["t1", { id: "t1", number: 1, acronym: "AB", name: "Ana" }]]),
  roomsById: new Map([["r1", { id: "r1", name: "B001", type: "Anf", size: null, seats: "40" }]]),
  subjectsByName: new Map([
    ["Algoritmos", { id: "sub1", number: 1, code: "AED", acronym: "AED", name: "Algoritmos" }],
  ]),
  classesByCode: new Map([["1LEIC01", { id: "c1", year_id: "y", code: "1LEIC01", shift: 1 }]]),
};

describe("buildSessionOverride", () => {
  it("resolves the form into a session patch (slot + content)", () => {
    const result = buildSessionOverride(
      form({
        selectedWeekday: "wednesday",
        startTime: "10:30",
        durationSlots: 4,
        selectedUcOverride: "Algoritmos",
        selectedDocenteOverride: ["t1"],
        selectedSalaOverride: ["r1"],
        selectedTurmasOverride: ["1LEIC01"],
      }),
      lookups,
    );
    expect(result).toMatchObject({ weekday: "wednesday", start_time: 1030, duration: 4 });
    expect(result.teachers).toEqual([{ id: "t1", number: 1, acronym: "AB", name: "Ana" }]);
    expect(result.rooms?.[0]?.id).toBe("r1");
    expect(result.classes?.[0]?.code).toBe("1LEIC01");
    expect(result.subjects?.[0]?.name).toBe("Algoritmos");
  });

  it("drops ids missing from the lookups and leaves an unknown UC untouched", () => {
    const result = buildSessionOverride(
      form({ selectedDocenteOverride: ["t1", "ghost"], selectedUcOverride: "Desconhecida" }),
      lookups,
    );
    expect(result.teachers).toHaveLength(1);
    expect(result.subjects).toBeUndefined();
  });
});

// A class shared between two courses: this year's turma plus one from another
// course (absent from `lookups`), each linked to its own course's subject row.
const ownClass = { id: "c1", year_id: "y", code: "1LEIC01", shift: 1 };
const otherCourseClass = { id: "c9", year_id: "other", code: "1CINF01", shift: 1 };
const ownSubject = { id: "sub1", number: 1, code: "AED", acronym: "AED", name: "Algoritmos" };
const otherCourseSubject = {
  id: "sub9",
  number: 1,
  code: "AED",
  acronym: "AED",
  name: "Algoritmos",
};

function sharedEvent(partial: Partial<WeekGridEvent> = {}): WeekGridEvent {
  return {
    id: "s1-1LEIC01",
    sessionId: "s1",
    weekday: "monday",
    startTime: 800,
    duration: 2,
    uc: "Algoritmos",
    classCodes: ["1LEIC01", "1CINF01"],
    teachers: [{ id: "t1", acronym: "AB", name: "Ana" }],
    rooms: [{ id: "r1", name: "B001" }],
    classes: [ownClass, otherCourseClass],
    subjects: [ownSubject, otherCourseSubject],
    ...partial,
  };
}

/** The drawer form exactly as it opens for `sharedEvent()`, before any edit. */
function untouchedForm(partial: Partial<EventDrawerFormState> = {}): EventDrawerFormState {
  return form({
    selectedUcOverride: "Algoritmos",
    selectedDocenteOverride: ["t1"],
    selectedSalaOverride: ["r1"],
    selectedTurmasOverride: ["1LEIC01", "1CINF01"],
    ...partial,
  });
}

describe("resolveClasses", () => {
  it("keeps a turma from another course by resolving it through the event", () => {
    const resolved = resolveClasses(["1LEIC01", "1CINF01"], sharedEvent(), lookups);
    expect(resolved.map((classItem) => classItem.id)).toEqual(["c1", "c9"]);
  });

  it("falls back to the lookups for a turma the event doesn't have, and drops unknown codes", () => {
    const resolved = resolveClasses(["1LEIC01", "ghost"], sharedEvent({ classes: [] }), lookups);
    expect(resolved.map((classItem) => classItem.id)).toEqual(["c1"]);
  });
});

describe("changedFields", () => {
  it("is empty when the form is saved untouched", () => {
    const event = sharedEvent();
    const override = buildSessionOverride(untouchedForm(), lookups, event);
    expect(changedFields(event, override)).toEqual({});
  });

  it("keeps only the room when only the room changed on a shared class", () => {
    const event = sharedEvent();
    const override = buildSessionOverride(
      untouchedForm({ selectedSalaOverride: [] }),
      lookups,
      event,
    );
    const patch = overrideToPatch(changedFields(event, override));
    expect(patch).toEqual({ room_ids: [] });
  });

  it("reports a slot move without touching classes or subjects", () => {
    const event = sharedEvent();
    const override = buildSessionOverride(
      untouchedForm({ selectedWeekday: "tuesday", startTime: "10:30" }),
      lookups,
      event,
    );
    expect(overrideToPatch(changedFields(event, override))).toEqual({
      weekday: "tuesday",
      start_time: 1030,
    });
  });

  it("sends the full remaining class list, other-course turma included, when a turma is removed", () => {
    const event = sharedEvent();
    const override = buildSessionOverride(
      untouchedForm({ selectedTurmasOverride: ["1CINF01"] }),
      lookups,
      event,
    );
    expect(overrideToPatch(changedFields(event, override))).toEqual({ class_ids: ["c9"] });
  });

  it("only treats the UC as changed when the session doesn't already teach it", () => {
    const event = sharedEvent();
    expect(changedFields(event, { subjects: [ownSubject] })).toEqual({});
    const other = { id: "sub2", number: 2, code: "BD", acronym: "BD", name: "Bases de Dados" };
    expect(changedFields(event, { subjects: [other] })).toEqual({ subjects: [other] });
  });
});

describe("revertPatchFor", () => {
  it("restores only the fields the commit sent", () => {
    const event = sharedEvent();
    expect(revertPatchFor(event, { weekday: "tuesday", start_time: 1030 })).toEqual({
      weekday: "monday",
      start_time: 800,
    });
  });

  it("restores every original class id, other-course turma included", () => {
    const event = sharedEvent();
    expect(revertPatchFor(event, { class_ids: ["c1"] })).toEqual({ class_ids: ["c1", "c9"] });
  });
});

describe("recurringSlices", () => {
  const teacher = { id: "t1", number: 1, acronym: "AB", name: "Ana" };
  // The same class (block "b") runs all semester, but the timetable around it
  // changes, so the API splits it over three week-blocks.
  const blocks: WeekBlockResponse[] = [
    {
      weeks: ["2026-01-05", "2026-01-12"],
      sessions: [
        session({ id: "s1", teachers: [teacher] }),
        session({ id: "x1", weekday: "friday" }),
      ],
    },
    { weeks: ["2026-01-19"], sessions: [session({ id: "s2", teachers: [teacher] })] },
    {
      weeks: ["2026-01-26", "2026-02-02"],
      sessions: [
        session({ id: "s3", teachers: [teacher] }),
        session({ id: "x3", start_time: 1400 }),
      ],
    },
  ];

  it("finds the class in every week-block it repeats in", () => {
    expect(recurringSlices(blocks, "s2")).toEqual([
      { sessionId: "s1", originalBlockId: "b", weeks: ["2026-01-05", "2026-01-12"] },
      { sessionId: "s2", originalBlockId: "b", weeks: ["2026-01-19"] },
      { sessionId: "s3", originalBlockId: "b", weeks: ["2026-01-26", "2026-02-02"] },
    ]);
  });

  it("leaves out weeks where the class differs (another slot, teacher or room)", () => {
    const diverged = [
      blocks[0]!,
      { weeks: ["2026-01-19"], sessions: [session({ id: "s2", teachers: [] })] },
      {
        weeks: ["2026-01-26"],
        sessions: [session({ id: "s3", teachers: [teacher], weekday: "tuesday" })],
      },
    ];
    expect(recurringSlices(diverged, "s1").map((slice) => slice.sessionId)).toEqual(["s1"]);
  });

  it("is empty for an unknown session or missing data", () => {
    expect(recurringSlices(blocks, "ghost")).toEqual([]);
    expect(recurringSlices(undefined, "s1")).toEqual([]);
  });
});

describe("patchTargets", () => {
  it("sends one request per recurring block, covering all of its weeks", () => {
    expect(
      patchTargets([
        { sessionId: "s1", originalBlockId: "b", weeks: ["2026-01-05", "2026-01-12"] },
        { sessionId: "s2", originalBlockId: "b", weeks: ["2026-01-19"] },
      ]),
    ).toEqual([{ sessionId: "s1", weeks: ["2026-01-05", "2026-01-12", "2026-01-19"] }]);
  });

  it("keeps identical classes from different blocks as separate requests", () => {
    expect(
      patchTargets([
        { sessionId: "s1", originalBlockId: "b1", weeks: ["2026-01-05"] },
        { sessionId: "s2", originalBlockId: "b2", weeks: ["2026-01-12"] },
      ]),
    ).toEqual([
      { sessionId: "s1", weeks: ["2026-01-05"] },
      { sessionId: "s2", weeks: ["2026-01-12"] },
    ]);
  });
});

describe("swapOverrides", () => {
  const lecture = sharedEvent({ sessionId: "a", weekday: "monday", startTime: 800, duration: 4 });
  const practical = sharedEvent({
    sessionId: "b",
    weekday: "thursday",
    startTime: 1400,
    duration: 2,
    classes: [ownClass],
  });

  it("trades day, start time and turmas", () => {
    const [forLecture, forPractical] = swapOverrides(lecture, practical);
    expect(forLecture).toEqual({ weekday: "thursday", start_time: 1400, classes: [ownClass] });
    expect(forPractical).toEqual({
      weekday: "monday",
      start_time: 800,
      classes: [ownClass, otherCourseClass],
    });
  });

  it("never changes either class's duration", () => {
    const [forLecture, forPractical] = swapOverrides(lecture, practical);
    expect(overrideToPatch(changedFields(lecture, forLecture))).not.toHaveProperty("duration");
    expect(overrideToPatch(changedFields(practical, forPractical))).not.toHaveProperty("duration");
  });
});

describe("revertOverride", () => {
  it("drops the applied fields when there was no override before", () => {
    const applied = { weekday: "tuesday" as const, start_time: 1030 };
    expect(revertOverride({ ...applied }, applied, undefined)).toBeUndefined();
  });

  it("puts back the values an earlier override held", () => {
    const previous = { weekday: "friday" as const };
    const applied = { weekday: "tuesday" as const, start_time: 1030 };
    expect(revertOverride({ ...previous, ...applied }, applied, previous)).toEqual({
      weekday: "friday",
    });
  });

  it("leaves a field alone once a later edit has overwritten it", () => {
    const applied = { weekday: "tuesday" as const, start_time: 1030 };
    const current = { ...applied, start_time: 1400 };
    expect(revertOverride(current, applied, undefined)).toEqual({ start_time: 1400 });
  });

  it("has nothing to revert when the session has no override", () => {
    expect(revertOverride(undefined, { weekday: "tuesday" }, undefined)).toBeUndefined();
  });
});

describe("settleSaves", () => {
  /** A fake backend: records every call and rejects the ones listed in `failing`. */
  function backend(failing: string[]) {
    const calls: string[] = [];
    const send = (request: string, kind: "patch" | "revert") => {
      const call = `${kind}:${request}`;
      calls.push(call);
      return failing.includes(call) ? Promise.reject(new Error(call)) : Promise.resolve(null);
    };
    return { calls, send };
  }

  it("reports saved and reverts nothing when every request succeeds", async () => {
    const { calls, send } = backend([]);
    await expect(settleSaves(["a", "b"], send)).resolves.toBe("saved");
    expect(calls).toEqual(["patch:a", "patch:b"]);
  });

  it("reverts the request that went through when the other one fails", async () => {
    const { calls, send } = backend(["patch:a"]);
    await expect(settleSaves(["a", "b"], send)).resolves.toBe("rolled-back");
    expect(calls).toEqual(["patch:a", "patch:b", "revert:b"]);
  });

  it("has nothing to revert when every request fails", async () => {
    const { calls, send } = backend(["patch:a", "patch:b"]);
    await expect(settleSaves(["a", "b"], send)).resolves.toBe("rolled-back");
    expect(calls).toEqual(["patch:a", "patch:b"]);
  });

  it("reports inconsistent when a revert fails too", async () => {
    const { send } = backend(["patch:a", "revert:b"]);
    await expect(settleSaves(["a", "b"], send)).resolves.toBe("inconsistent");
  });
});
