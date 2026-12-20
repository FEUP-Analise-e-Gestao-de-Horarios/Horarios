import { useState } from "react";
import type { ClassBase } from "@/types/project/class";
import type { RoomBase } from "@/types/project/room";
import type { SessionPatch, SessionResponse, WeekBlockResponse } from "@/types/project/sessions";
import type { SubjectBase } from "@/types/project/subject";
import type { TeacherBase } from "@/types/project/teacher";
import { timeToHhmm } from "@/utils/time";
import type { EventDrawerFormState } from "./useEventDrawerForm";
import type { WeekGridEvent } from "./WeekGrid";

/** An in-memory edit applied to one session, keyed by session id. Never persisted. */
export type SessionOverride = Partial<
  Pick<
    SessionResponse,
    "weekday" | "start_time" | "duration" | "subjects" | "teachers" | "rooms" | "classes"
  >
>;

export type SessionOverrides = Record<string, SessionOverride>;

/**
 * Overlays local edits onto the sessions returned by the API, before they
 * become grid events. Returns the input untouched when there's nothing to
 * apply, so the downstream `useMemo` chain doesn't recompute on every render.
 */
export function applySessionOverrides(
  blocks: WeekBlockResponse[] | undefined,
  overrides: SessionOverrides,
): WeekBlockResponse[] | undefined {
  if (!blocks || Object.keys(overrides).length === 0) return blocks;
  return blocks.map((block) => {
    if (!block.sessions.some((session) => overrides[session.id])) return block;
    return {
      ...block,
      sessions: block.sessions.map((session) => {
        const override = overrides[session.id];
        return override ? { ...session, ...override } : session;
      }),
    };
  });
}

/** Maps the drawer form's ids/codes back to the session entities they name. */
export interface OverrideLookups {
  teachersById: Map<string, TeacherBase>;
  roomsById: Map<string, RoomBase>;
  subjectsByName: Map<string, SubjectBase>;
  classesByCode: Map<string, ClassBase>;
}

/**
 * Resolves turma codes to classes. The event's own classes win: they include
 * turmas from other courses, which the selected year's list (the lookups)
 * doesn't have and would otherwise silently drop.
 */
export function resolveClasses(
  codes: string[],
  event: WeekGridEvent | null | undefined,
  lookups: OverrideLookups,
): ClassBase[] {
  const ownByCode = new Map((event?.classes ?? []).map((classItem) => [classItem.code, classItem]));
  return codes
    .map((code) => ownByCode.get(code) ?? lookups.classesByCode.get(code))
    .filter((classItem): classItem is ClassBase => classItem !== undefined);
}

/**
 * Resolves the drawer form into a session override — the live preview the
 * grid renders while editing. Only entities present in the lookups (or, for
 * turmas, on `event` itself) survive; the UC is left untouched when its name
 * isn't a known subject.
 */
export function buildSessionOverride(
  form: EventDrawerFormState,
  lookups: OverrideLookups,
  event?: WeekGridEvent | null,
): SessionOverride {
  const override: SessionOverride = {
    weekday: form.selectedWeekday,
    start_time: timeToHhmm(form.startTime),
    duration: form.durationSlots,
    teachers: form.selectedDocenteOverride
      .map((id) => lookups.teachersById.get(id))
      .filter((teacher): teacher is TeacherBase => teacher !== undefined),
    rooms: form.selectedSalaOverride
      .map((id) => lookups.roomsById.get(id))
      .filter((room): room is RoomBase => room !== undefined),
    classes: resolveClasses(form.selectedTurmasOverride, event, lookups),
  };
  const subject = lookups.subjectsByName.get(form.selectedUcOverride);
  if (subject) override.subjects = [subject];
  return override;
}

function sameIds(left: { id: string }[], right: { id: string }[]): boolean {
  if (left.length !== right.length) return false;
  const ids = new Set(right.map((item) => item.id));
  return left.every((item) => ids.has(item.id));
}

/**
 * Narrows `override` to the fields that actually differ from `event`, so a
 * save only sends — and an undo only restores — what the user changed. Links
 * the user never touched (notably a shared class's turmas and its per-course
 * subject rows) are then never rewritten.
 */
export function changedFields(event: WeekGridEvent, override: SessionOverride): SessionOverride {
  const changed: SessionOverride = {};
  if (override.weekday !== undefined && override.weekday !== event.weekday) {
    changed.weekday = override.weekday;
  }
  if (override.start_time !== undefined && override.start_time !== event.startTime) {
    changed.start_time = override.start_time;
  }
  if (override.duration !== undefined && override.duration !== event.duration) {
    changed.duration = override.duration;
  }
  if (override.teachers && !sameIds(override.teachers, event.teachers ?? [])) {
    changed.teachers = override.teachers;
  }
  if (override.rooms && !sameIds(override.rooms, event.rooms ?? [])) {
    changed.rooms = override.rooms;
  }
  if (override.classes && !sameIds(override.classes, event.classes ?? [])) {
    changed.classes = override.classes;
  }
  // The UC only counts as changed when it names a subject the session doesn't
  // already teach — re-selecting one of a shared class's own subject rows must
  // not collapse the others onto it.
  if (override.subjects) {
    const taught = new Set((event.subjects ?? []).map((subject) => subject.id));
    if (override.subjects.some((subject) => !taught.has(subject.id))) {
      changed.subjects = override.subjects;
    }
  }
  return changed;
}

/**
 * The overrides that swap two classes: each takes the other's day, start time
 * and turmas. Duration is deliberately left out — a class keeps its own
 * length wherever it lands, so a swap never changes how long either one is.
 */
export function swapOverrides(
  a: WeekGridEvent,
  b: WeekGridEvent,
): [SessionOverride, SessionOverride] {
  const takeSlotOf = (other: WeekGridEvent): SessionOverride => ({
    weekday: other.weekday,
    start_time: other.startTime,
    classes: other.classes ?? [],
  });
  return [takeSlotOf(b), takeSlotOf(a)];
}

/**
 * Translates a local SessionOverride (entity objects) into the id-based
 * SessionPatch shape the backend expects — only the fields the override
 * actually set, so a partial local commit stays a partial PATCH.
 */
export function overrideToPatch(override: SessionOverride): SessionPatch {
  const patch: SessionPatch = {};
  if (override.weekday !== undefined) patch.weekday = override.weekday;
  if (override.start_time !== undefined) patch.start_time = override.start_time;
  if (override.duration !== undefined) patch.duration = override.duration;
  if (override.teachers) patch.teacher_ids = override.teachers.map((teacher) => teacher.id);
  if (override.rooms) patch.room_ids = override.rooms.map((room) => room.id);
  if (override.classes) patch.class_ids = override.classes.map((classItem) => classItem.id);
  if (override.subjects) patch.subject_ids = override.subjects.map((subject) => subject.id);
  return patch;
}

/**
 * The PATCH that undoes `patch`: the same fields, set back to what `event`
 * had before the commit. Fields the commit never sent are left out, so an
 * undo can't rewrite links it had no part in changing.
 */
export function revertPatchFor(event: WeekGridEvent, patch: SessionPatch): SessionPatch {
  const revert: SessionPatch = {};
  if (patch.weekday !== undefined) revert.weekday = event.weekday;
  if (patch.start_time !== undefined) revert.start_time = event.startTime;
  if (patch.duration !== undefined) revert.duration = event.duration;
  if (patch.teacher_ids) revert.teacher_ids = (event.teachers ?? []).map((teacher) => teacher.id);
  if (patch.room_ids) revert.room_ids = (event.rooms ?? []).map((room) => room.id);
  if (patch.class_ids) revert.class_ids = (event.classes ?? []).map((classItem) => classItem.id);
  if (patch.subject_ids) revert.subject_ids = (event.subjects ?? []).map((subject) => subject.id);
  return revert;
}

function contentKey(session: SessionResponse): string {
  const ids = (items: { id: string }[]) =>
    items
      .map((item) => item.id)
      .sort()
      .join(",");
  return [
    session.weekday,
    session.start_time,
    session.duration,
    session.type,
    ids(session.teachers),
    ids(session.rooms),
    ids(session.classes),
    ids(session.subjects),
  ].join("|");
}

/** One week-block's share of a recurring class: its session there and the weeks it stands for. */
export interface RecurringSlice {
  sessionId: string;
  originalBlockId: string;
  weeks: string[];
}

/**
 * Every week-block the class behind `sessionId` repeats in: one slice per
 * block holding a session with the same content (slot, type, teachers, rooms,
 * classes and subjects). The API returns one session per week-block, so a
 * class that runs all semester is several sessions — moving "the class" means
 * changing all of them, not just the one whose card was clicked.
 */
export function recurringSlices(
  blocks: WeekBlockResponse[] | undefined,
  sessionId: string,
): RecurringSlice[] {
  const source = blocks?.flatMap((block) => block.sessions).find((s) => s.id === sessionId);
  if (!blocks || !source) return [];
  const key = contentKey(source);
  const slices: RecurringSlice[] = [];
  for (const block of blocks) {
    const match =
      block.sessions.find((session) => session.id === sessionId) ??
      block.sessions.find((session) => contentKey(session) === key);
    if (match) {
      slices.push({
        sessionId: match.id,
        originalBlockId: match.original_block_id,
        weeks: block.weeks,
      });
    }
  }
  return slices;
}

/**
 * The PATCH requests that cover `slices`: the backend fans one patch out
 * across `weeks` to the sessions sharing the target's `original_block_id`,
 * so slices of the same block collapse into a single request.
 */
export function patchTargets(slices: RecurringSlice[]): { sessionId: string; weeks: string[] }[] {
  const byBlock = new Map<string, { sessionId: string; weeks: string[] }>();
  for (const slice of slices) {
    const target = byBlock.get(slice.originalBlockId);
    if (target) target.weeks.push(...slice.weeks);
    else
      byBlock.set(slice.originalBlockId, { sessionId: slice.sessionId, weeks: [...slice.weeks] });
  }
  return [...byBlock.values()];
}

/** How a group of saves ended: all in, all back out, or stuck half-way. */
export type SaveOutcome = "saved" | "rolled-back" | "inconsistent";

/**
 * Sends every request of one user action and makes the result all-or-nothing:
 * if any save fails, the ones that went through are reverted. "inconsistent"
 * means a revert failed too, so the server may hold part of the action.
 */
export async function settleSaves<R>(
  requests: R[],
  send: (request: R, kind: "patch" | "revert") => Promise<unknown>,
): Promise<SaveOutcome> {
  const results = await Promise.allSettled(requests.map((request) => send(request, "patch")));
  if (results.every((result) => result.status === "fulfilled")) return "saved";
  const saved = requests.filter((_, index) => results[index]?.status === "fulfilled");
  const reverts = await Promise.allSettled(saved.map((request) => send(request, "revert")));
  return reverts.every((result) => result.status === "fulfilled") ? "rolled-back" : "inconsistent";
}

/**
 * Takes `applied` back out of a session's override: every field it set goes
 * back to what `previous` (the override before it was applied) held, or is
 * dropped when `previous` had none. A field that no longer holds the applied
 * value was overwritten by a later edit and is left alone. Returns undefined
 * when nothing is left to override.
 */
export function revertOverride(
  current: SessionOverride | undefined,
  applied: SessionOverride,
  previous: SessionOverride | undefined,
): SessionOverride | undefined {
  if (!current) return undefined;
  const next: SessionOverride = { ...current };
  const restore = <K extends keyof SessionOverride>(key: K) => {
    if (current[key] !== applied[key]) return;
    const before = previous?.[key];
    if (before === undefined) delete next[key];
    else next[key] = before;
  };
  for (const key of Object.keys(applied) as (keyof SessionOverride)[]) restore(key);
  return Object.keys(next).length > 0 ? next : undefined;
}

/** Local session edits for the schedule page. Cleared on unmount/course change by the caller. */
export function useLocalSessionEdits() {
  const [overrides, setOverrides] = useState<SessionOverrides>({});

  const commit = (sessionId: string, override: SessionOverride) => {
    setOverrides((prev) => ({ ...prev, [sessionId]: { ...prev[sessionId], ...override } }));
  };

  // Undoes one `commit` (see `revertOverride`), for an undo or a save the
  // server rejected — without clobbering anything edited since.
  const revert = (
    sessionId: string,
    applied: SessionOverride,
    previous: SessionOverride | undefined,
  ) => {
    setOverrides((prev) => {
      const next = revertOverride(prev[sessionId], applied, previous);
      const rest = { ...prev };
      if (next) rest[sessionId] = next;
      else delete rest[sessionId];
      return rest;
    });
  };

  return { overrides, commit, revert, clear: () => setOverrides({}) };
}
