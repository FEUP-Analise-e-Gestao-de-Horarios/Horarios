import { useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { useParams } from "react-router-dom";
import { toast } from "sonner";
import type { Weekday } from "@/types/project/weekday";
import WeekGrid, { type WeekGridEvent } from "@/components/schedule/WeekGrid";
import EditEventDrawer from "@/components/schedule/EditEventDrawer";
import ConflictsDrawer from "@/components/schedule/ConflictsDrawer";
import DistributionModal from "@/components/schedule/DistributionModal";
import ScheduleNavbar from "@/components/schedule/ScheduleNavbar";
import WeekScopeDialog, { type WeekScope } from "@/components/schedule/WeekScopeDialog";
import {
  DAY_START_MINUTES,
  fitsInDay,
  formatWeekRanges,
  gridStartFor,
  latestStartMinutes,
  slotOverlapsMarks,
} from "@/components/schedule/scheduleGrid";
import { useEventUnavailability } from "@/components/schedule/useEventUnavailability";
import { useEventEditor } from "@/components/schedule/useEventEditor";
import {
  eventDrawerFormReducer,
  useEventDrawerForm,
  type EventDrawerFormAction,
  type EventDrawerFormState,
} from "@/components/schedule/useEventDrawerForm";
import {
  applySessionOverrides,
  buildSessionOverride,
  changedFields,
  overrideToPatch,
  patchTargets,
  recurringSlices,
  resolveClasses,
  revertPatchFor,
  settleSaves,
  swapOverrides,
  useLocalSessionEdits,
  type OverrideLookups,
  type RecurringSlice,
  type SessionOverride,
} from "@/components/schedule/useLocalSessionEdits";
import { useProjectAccess } from "@/api/hooks/project/access";
import { useUpdateSession } from "@/api/hooks/project/sessionMutations";
import type { SessionPatch } from "@/types/project/sessions";
import { useParallelSessionsReminder } from "@/components/parallel/useParallelSessionsReminder";
import {
  pickSelectedYearNumber,
  useScheduleFilters,
} from "@/components/schedule/useScheduleFilters";
import { useScheduleOptions } from "@/components/schedule/useScheduleOptions";
import { useScheduleViewUrl } from "@/components/schedule/useScheduleViewUrl";
import { createSubjectPalette } from "@/components/schedule/subjectColors";
import { useTurnoTurmaSync } from "@/components/schedule/useTurnoTurmaSync";
import { useProjectDegree, useProjectDegrees } from "@/api/hooks/project/degree";
import { useProjectRooms } from "@/api/hooks/project/room";
import { useProjectTeachers } from "@/api/hooks/project/teacher";
import { useProjectSessions } from "@/api/hooks/project/sessions";
import { useProjectConflicts } from "@/api/hooks/project/conflicts";
import { useProjectYear } from "@/api/hooks/project/year";
import { hhmmToMinutes, minutesToHhmm, timeToHhmm } from "@/utils/time";
import { WEEKDAYS, WEEKDAY_LABELS_LONG, WEEKDAY_LABELS_UPPER } from "@/utils/weekdays";

function eventLabel(ev: WeekGridEvent): string {
  return ev.title ?? ev.uc ?? "Aula";
}

function slotLabel(weekday: Weekday, hhmm: number): string {
  return `${WEEKDAY_LABELS_LONG[weekday]} às ${String(Math.floor(hhmm / 100)).padStart(2, "0")}:${String(hhmm % 100).padStart(2, "0")}`;
}

// A change to one class, worked out but not yet applied: the fields that
// differ, and the week-blocks the class repeats in — split into the ones
// inside the current week selection and the ones outside it.
interface ChangePlan {
  ev: WeekGridEvent;
  changed: SessionOverride;
  patch: SessionPatch;
  inView: RecurringSlice[];
  outOfView: RecurringSlice[];
}

export default function SchedulePage() {
  const { projectId } = useParams<{ projectId: string }>();
  const {
    project,
    isPending: isProjectPending,
    isError: isProjectError,
  } = useProjectAccess(projectId);
  useParallelSessionsReminder(project);
  const { data: degrees } = useProjectDegrees(projectId ?? "");
  const { data: teachers } = useProjectTeachers(projectId ?? "");
  const { data: rooms } = useProjectRooms(projectId ?? "");

  const { courseOptions, teacherOptions, roomOptions } = useScheduleOptions({
    degrees,
    teachers,
    rooms,
  });

  // --- filter state ----------------------------------------------------
  const [curso, setCurso] = useState("");
  const [anos, setAnos] = useState<string[]>([]);
  const [ucs, setUcs] = useState<string[]>([]);
  const [turnos, setTurnos] = useState<string[]>([]);
  const [turmas, setTurmas] = useState<string[]>([]);
  const [semanas, setSemanas] = useState<string[]>([]);
  const [dias, setDias] = useState<string[]>([...WEEKDAYS]);

  const eventEditor = useEventEditor();
  const [isConflictsDrawerOpen, setIsConflictsDrawerOpen] = useState(false);
  const [isDistributionOpen, setIsDistributionOpen] = useState(false);

  // In-memory event edits: not persisted, cleared on course change. The
  // drawer's form lives here (not inside the drawer) so the grid can preview
  // it live and a placement click can write straight into it.
  const localEdits = useLocalSessionEdits();
  const [formState, dispatchForm] = useEventDrawerForm(eventEditor.editingEvent);
  // Layout effect (not a plain effect): it must reset the form before the
  // browser paints. Otherwise the just-opened event briefly renders with the
  // previous event's (or the default) day/time/turma live-preview override
  // merged onto it — a one-frame flash to the wrong slot before this runs.
  const lastEditingEventRef = useRef(eventEditor.editingEvent);
  useLayoutEffect(() => {
    if (lastEditingEventRef.current !== eventEditor.editingEvent) {
      lastEditingEventRef.current = eventEditor.editingEvent;
      dispatchForm({ type: "reset", event: eventEditor.editingEvent });
    }
  }, [eventEditor.editingEvent, dispatchForm]);

  // Click-to-place mode for moving the open event on the grid. On by default
  // so clicking a slot moves the event without first toggling; the drawer has
  // a button to turn it off. A placement click commits on its own — dropdown
  // and stepper edits inside the drawer stay a draft until Guardar.
  const [placementMode, setPlacementMode] = useState(false);
  const openEditor = (event: WeekGridEvent) => {
    setPlacementMode(true);
    eventEditor.openEditor(event, true);
  };
  const closeEditor = () => {
    setPlacementMode(false);
    eventEditor.closeEditor();
  };

  // Sessions marked with shift-click for a bulk move; cleared on a course
  // change or once the move is applied.
  const [selectedSessionIds, setSelectedSessionIds] = useState<Set<string>>(new Set());
  const toggleBulkSelection = (sessionId: string) => {
    setSelectedSessionIds((prev) => {
      const next = new Set(prev);
      if (next.has(sessionId)) next.delete(sessionId);
      else next.add(sessionId);
      return next;
    });
  };

  const canShowSchedule = curso !== "";

  // --- query chain: degree → year → sessions ---------------------------
  const activeDegree = useMemo(
    () => degrees?.find((degree) => degree.acronym === curso) ?? null,
    [curso, degrees],
  );
  const { data: selectedDegree } = useProjectDegree(projectId ?? "", activeDegree?.id ?? "");

  const yearValues = useMemo(
    () => selectedDegree?.years.map((year) => String(year.number)) ?? [],
    [selectedDegree],
  );
  const selectedYearNumber = pickSelectedYearNumber(curso, anos, yearValues);
  const selectedYear = useMemo(
    () => selectedDegree?.years.find((year) => String(year.number) === selectedYearNumber) ?? null,
    [selectedDegree, selectedYearNumber],
  );

  const { data: selectedYearDetail } = useProjectYear(projectId ?? "", selectedYear?.id ?? "");
  const yearConflictsQuery = useProjectConflicts(projectId ?? "", "year", {
    yearId: selectedYear?.id ?? "",
  });
  const yearConflicts = yearConflictsQuery.data ?? [];

  // Sessions query needs subject/class/weekday ids derived from the year
  // detail. Compute them inline so we can call the sessions query before the
  // filters hook (which will re-derive the same values).
  const sessionApiFilters = useMemo(() => {
    const subjects = selectedYearDetail?.subjects ?? [];
    const classes = selectedYearDetail?.classes ?? [];
    const subjectIds =
      ucs.length === 0
        ? []
        : (() => {
            const names = new Set(ucs);
            return subjects
              .filter((subject) => names.has(subject.name))
              .map((subject) => subject.id);
          })();
    const classIds =
      turmas.length === 0
        ? []
        : (() => {
            const codes = new Set(turmas);
            return classes.filter((classItem) => codes.has(classItem.code)).map((c) => c.id);
          })();
    const weekdays = dias.length === 0 || dias.length === WEEKDAYS.length ? [] : dias;
    return { subjectIds, classIds, weekdays };
  }, [dias, selectedYearDetail, turmas, ucs]);

  const sessionsQuery = useProjectSessions(projectId ?? "", {
    yearId: selectedYear?.id ?? "",
    ...sessionApiFilters,
  });

  // Saturday-availability is keyed only on the year, so it stays cached
  // across UC/turma/day filter changes. Probing it via the main sessions
  // query would re-run the probe on every filter change.
  const saturdayProbeQuery = useProjectSessions(projectId ?? "", {
    yearId: selectedYear?.id ?? "",
    subjectIds: [],
    classIds: [],
    weekdays: ["saturday"],
  });

  const hasSaturdaySessions = useMemo(
    () =>
      (saturdayProbeQuery.data ?? []).some((block) =>
        block.sessions.some((session) => session.weekday === "saturday"),
      ),
    [saturdayProbeQuery.data],
  );

  // Resolves the drawer form's ids/codes back to session entities.
  const overrideLookups = useMemo<OverrideLookups>(
    () => ({
      teachersById: new Map((teachers ?? []).map((teacher) => [teacher.id, teacher])),
      roomsById: new Map((rooms ?? []).map((room) => [room.id, room])),
      subjectsByName: new Map(
        (selectedYearDetail?.subjects ?? []).map((subject) => [subject.name, subject]),
      ),
      classesByCode: new Map(
        (selectedYearDetail?.classes ?? []).map((classItem) => [classItem.code, classItem]),
      ),
    }),
    [teachers, rooms, selectedYearDetail],
  );

  // Saves one PATCH to the backend. Resolves without persisting anything while
  // FLAGS.sessionMutations is off — the local-edit layer is then the only
  // record of the change.
  const updateSession = useUpdateSession(projectId ?? "");
  const saveSession = (sessionId: string, patch: SessionPatch) =>
    updateSession.mutateAsync({ sessionId, patch });

  // Availability (#5) for whatever is currently selected in the drawer —
  // including an unsaved docente/sala/turma change — not just the event's
  // original ones, so the red-block overlay and the conflict check below stay
  // accurate while editing. Covers teacher, room AND turma red blocks.
  const draftClassIds = useMemo(
    () =>
      resolveClasses(
        formState.selectedTurmasOverride,
        eventEditor.editingEvent,
        overrideLookups,
      ).map((classItem) => classItem.id),
    [formState.selectedTurmasOverride, eventEditor.editingEvent, overrideLookups],
  );
  const unavailabilityMarks = useEventUnavailability(
    projectId ?? "",
    eventEditor.isOpen ? formState.selectedDocenteOverride : [],
    eventEditor.isOpen ? formState.selectedSalaOverride : [],
    eventEditor.isOpen ? draftClassIds : [],
  );

  // Whether a draft/target turma selection differs from the event's own.
  const turmaChangedFrom = (editing: WeekGridEvent, selectedTurmas: string[]): boolean => {
    const originalTurmas = editing.classCodes ?? [];
    return (
      selectedTurmas.length !== originalTurmas.length ||
      selectedTurmas.some((code) => !originalTurmas.includes(code))
    );
  };

  // Warns (never blocks) when the draft moves the open event to a different
  // turma or into a slot its docente, sala or turma isn't available for — the
  // only two cases worth flagging.
  const warningFor = (editing: WeekGridEvent, nextState: EventDrawerFormState): string | null => {
    if (turmaChangedFrom(editing, nextState.selectedTurmasOverride))
      return "está a passar para uma turma diferente";
    const conflict = slotOverlapsMarks(
      nextState.selectedWeekday,
      timeToHhmm(nextState.startTime),
      nextState.durationSlots,
      unavailabilityMarks,
    );
    if (conflict) return "o novo horário está fora da disponibilidade do docente, sala ou turma";
    return null;
  };

  // Live, non-committing warning as the user builds up a draft in the drawer.
  // Raw typing in the start-time field is skipped — it's mid-edit, not a real
  // value yet.
  const dispatchFormAndWarn = (action: EventDrawerFormAction) => {
    dispatchForm(action);
    if (action.type === "setStartTime") return;
    const editing = eventEditor.editingEvent;
    if (!editing) return;
    const nextState = eventDrawerFormReducer(formState, action);
    const toastId = `schedule-warning-${editing.sessionId}`;
    const warning = warningFor(editing, nextState);
    if (warning) toast(`${eventLabel(editing)} — aviso`, { id: toastId, description: warning });
    else toast.dismiss(toastId);
  };

  // Sessions with committed local edits but without the open event's draft:
  // the draft changes that session's content, which would hide the other
  // weeks it still repeats in.
  const committedSessions = useMemo(
    () => applySessionOverrides(sessionsQuery.data, localEdits.overrides),
    [sessionsQuery.data, localEdits.overrides],
  );

  // Works out a change to `ev` without applying it: `override` narrowed to
  // the fields that actually differ (so untouched links — a shared class's
  // other-course turmas and subject rows — are never rewritten), plus every
  // week-block the class repeats in. Null when nothing would change.
  const planChange = (ev: WeekGridEvent, override: SessionOverride): ChangePlan | null => {
    const changed = changedFields(ev, override);
    const patch = overrideToPatch(changed);
    if (Object.keys(patch).length === 0) return null;
    const slices = recurringSlices(committedSessions, ev.sessionId);
    // Not expected, but never lose the edit: fall back to the clicked card.
    if (slices.length === 0) {
      slices.push({
        sessionId: ev.sessionId,
        originalBlockId: ev.sessionId,
        weeks: ev.weeks ?? [],
      });
    }
    const viewed = new Set(filters.selectedWeeks);
    const isInView = (slice: RecurringSlice) =>
      slice.sessionId === ev.sessionId || slice.weeks.some((week) => viewed.has(week));
    return {
      ev,
      changed,
      patch,
      inView: slices.filter(isInView),
      outOfView: slices.filter((slice) => !isInView(slice)),
    };
  };

  // A class moves as a whole: every week it repeats in. Only when it also
  // runs in weeks outside the current selection is the user asked whether to
  // change just the selected weeks or all of them. Resolves null on cancel.
  const [scopePrompt, setScopePrompt] = useState<{
    message: string;
    selectedRange?: string;
    blockRange?: string;
    resolve: (scope: WeekScope | null) => void;
  } | null>(null);
  const weekRange = (slices: RecurringSlice[]): string =>
    formatWeekRanges(
      slices
        .flatMap((slice) => slice.weeks)
        .map((week) => filters.weekNumbers.get(week))
        .filter((n): n is number => n !== undefined),
    );
  const chooseWeekScope = (plans: ChangePlan[]): Promise<WeekScope | null> => {
    const partial = plans.filter((plan) => plan.outOfView.length > 0);
    if (partial.length === 0) return Promise.resolve("block");
    const only = plans.length === 1 ? partial[0] : undefined;
    return new Promise((resolve) => {
      setScopePrompt({
        message: only
          ? `${eventLabel(only.ev)} decorre em mais semanas do que as selecionadas.`
          : "Algumas destas aulas decorrem em mais semanas do que as selecionadas.",
        selectedRange: only ? weekRange(only.inView) : undefined,
        blockRange: only ? weekRange([...only.inView, ...only.outOfView]) : undefined,
        resolve: (scope) => {
          setScopePrompt(null);
          resolve(scope);
        },
      });
    });
  };

  // Commits one user action — one or more planned changes — to the chosen
  // weeks: locally on every affected week-block's session, and on the backend
  // with one PATCH per recurring block. Shows a single toast naming what
  // changed, with an undo; a stable id per session set means rapid repeats on
  // the same session(s) update in place while different ones stack.
  //
  // The action is all-or-nothing. If any request fails, the local edits are
  // taken back, whatever did get saved is reverted, and the failure is
  // reported — so the grid never shows a change the server doesn't have, and
  // a swap or bulk move is never left half-applied.
  const commitPlans = (
    plans: ChangePlan[],
    scope: WeekScope,
    notice: { title: string; description: string },
  ) => {
    const toastId = `schedule-change-${plans.map((plan) => plan.ev.sessionId).join("-")}`;
    const applied = plans.map((plan) => {
      const slices = scope === "block" ? [...plan.inView, ...plan.outOfView] : plan.inView;
      const previous = slices.map((slice) => localEdits.overrides[slice.sessionId]);
      for (const slice of slices) localEdits.commit(slice.sessionId, plan.changed);
      return { plan, slices, previous };
    });
    const revertLocal = () => {
      for (const { plan, slices, previous } of applied) {
        slices.forEach((slice, index) =>
          localEdits.revert(slice.sessionId, plan.changed, previous[index]),
        );
      }
    };
    const requests = applied.flatMap(({ plan, slices }) => {
      const revert = revertPatchFor(plan.ev, plan.patch);
      return patchTargets(slices).map((target) => ({ target, patch: plan.patch, revert }));
    });
    const send = (request: (typeof requests)[number], kind: "patch" | "revert") =>
      saveSession(request.target.sessionId, { ...request[kind], weeks: request.target.weeks });

    let undone = false;
    void settleSaves(requests, send).then((outcome) => {
      // Undone in the meantime: the undo already put everything back.
      if (outcome === "saved" || undone) return;
      revertLocal();
      toast.dismiss(toastId);
      if (outcome === "inconsistent") {
        void sessionsQuery.refetch();
        toast.error("Não foi possível guardar todas as alterações.", {
          description: "Algumas podem ter ficado guardadas. O horário foi recarregado.",
        });
        return;
      }
      toast.error("Não foi possível guardar as alterações.", {
        description: "Nada foi alterado.",
      });
    });

    toast(notice.title, {
      id: toastId,
      description: notice.description,
      action: {
        label: "Desfazer",
        onClick: () => {
          undone = true;
          revertLocal();
          void Promise.allSettled(requests.map((request) => send(request, "revert"))).then(
            (results) => {
              if (results.some((result) => result.status === "rejected")) {
                toast.error("Não foi possível desfazer a alteração.");
              }
            },
          );
        },
      },
    });
  };

  // Whether `override` would strip a session that has turmas of all of them.
  // The backend would then drop every class/subject link and the session would
  // vanish from the timetable, so callers refuse instead of saving it.
  const leavesNoTurmas = (ev: WeekGridEvent, override: SessionOverride): boolean =>
    (ev.classes ?? []).length > 0 &&
    override.classes !== undefined &&
    override.classes.length === 0;

  // Grid placement click: commits the slot (weekday/start/duration) plus,
  // when the click landed in a turma the event didn't already have, the
  // turma reassignment too — never any other docente/sala/uc draft that
  // might also be pending, so it can't accidentally save an unrelated
  // unsaved field. Resolves false when the placement was refused or cancelled.
  const applyPlacement = async (
    editing: WeekGridEvent,
    nextState: EventDrawerFormState,
  ): Promise<boolean> => {
    const nextHhmm = timeToHhmm(nextState.startTime);
    const override: SessionOverride = {
      weekday: nextState.selectedWeekday,
      start_time: nextHhmm,
      duration: nextState.durationSlots,
      classes: resolveClasses(nextState.selectedTurmasOverride, editing, overrideLookups),
    };
    if (leavesNoTurmas(editing, override)) {
      toast.error("Selecione pelo menos uma turma.", {
        description: "Sem turmas, a aula deixaria de aparecer no horário.",
      });
      return false;
    }
    const plan = planChange(editing, override);
    if (!plan) return true;
    const scope = await chooseWeekScope([plan]);
    if (!scope) return false;
    const warning = warningFor(editing, nextState);
    const move = `${slotLabel(editing.weekday, editing.startTime)} → ${slotLabel(nextState.selectedWeekday, nextHhmm)}`;
    commitPlans([plan], scope, {
      title: eventLabel(editing),
      description: warning ? `${move} — ${warning}.` : `${move}.`,
    });
    return true;
  };

  // Clicking a second, different event while one is open trades their slots
  // *and* their turma — so each card actually crosses over into the other's
  // column when they belong to different classes, not just its own column at
  // a different time. Each class keeps its own length.
  const swapEvents = async (a: WeekGridEvent, b: WeekGridEvent) => {
    const [overrideA, overrideB] = swapOverrides(a, b);
    if (leavesNoTurmas(a, overrideA) || leavesNoTurmas(b, overrideB)) {
      toast.error("Não é possível trocar com uma aula sem turmas.");
      return;
    }
    // Each class keeps its own length, so the longer one may not fit where the
    // shorter one was — refuse rather than save a class that ends after 20:00.
    const landings: [WeekGridEvent, WeekGridEvent][] = [
      [a, b],
      [b, a],
    ];
    const overflow = landings.find(
      ([moved, into]) => !fitsInDay(hhmmToMinutes(into.startTime), moved.duration),
    );
    if (overflow) {
      const [moved, into] = overflow;
      toast.error("Não é possível trocar estas aulas.", {
        description: `${eventLabel(moved)} não cabe no horário a partir de ${slotLabel(into.weekday, into.startTime)}.`,
      });
      return;
    }
    const plans = [planChange(a, overrideA), planChange(b, overrideB)].filter(
      (plan): plan is ChangePlan => plan !== null,
    );
    if (plans.length > 0) {
      const scope = await chooseWeekScope(plans);
      if (!scope) return;
      commitPlans(plans, scope, {
        title: "Aulas trocadas",
        description: `${eventLabel(a)} (${slotLabel(a.weekday, a.startTime)}) ↔ ${eventLabel(b)} (${slotLabel(b.weekday, b.startTime)})`,
      });
    }
    closeEditor();
  };

  // Moves every selected session by the same day/time offset the anchor
  // (first selected) needs to reach the clicked slot. Each session clamps to
  // the day's bounds independently — its start no earlier than 07:00, its end
  // no later than 20:00 — so the offset can't push one off the edge even if
  // it fits for the others.
  const applyBulkMove = async (
    targetWeekday: Weekday,
    targetMinutes: number,
    selected: WeekGridEvent[],
  ) => {
    const anchor = selected[0];
    if (!anchor) return;
    const dayDelta = WEEKDAYS.indexOf(targetWeekday) - WEEKDAYS.indexOf(anchor.weekday);
    const minuteDelta = targetMinutes - hhmmToMinutes(anchor.startTime);

    const plans: ChangePlan[] = [];
    const moves: string[] = [];

    for (const ev of selected) {
      const dayIndex = Math.min(
        WEEKDAYS.length - 1,
        Math.max(0, WEEKDAYS.indexOf(ev.weekday) + dayDelta),
      );
      const newWeekday = WEEKDAYS[dayIndex]!;
      // The latest start depends on the class's own length, so a long class
      // is held back far enough to still end by the end of the day.
      const newMinutes = Math.min(
        latestStartMinutes(ev.duration),
        Math.max(DAY_START_MINUTES, hhmmToMinutes(ev.startTime) + minuteDelta),
      );
      const newHhmm = minutesToHhmm(newMinutes);
      const plan = planChange(ev, {
        weekday: newWeekday,
        start_time: newHhmm,
        duration: ev.duration,
      });
      if (!plan) continue;
      plans.push(plan);
      moves.push(
        `${eventLabel(ev)}: ${slotLabel(ev.weekday, ev.startTime)} → ${slotLabel(newWeekday, newHhmm)}`,
      );
    }

    if (plans.length > 0) {
      const scope = await chooseWeekScope(plans);
      if (!scope) return;
      commitPlans(plans, scope, {
        title: `${plans.length} aulas movidas`,
        description: moves.join(" · "),
      });
    }
    setSelectedSessionIds(new Set());
  };

  const handleEventClick = (clicked: WeekGridEvent, domEvent: MouseEvent<HTMLButtonElement>) => {
    if (domEvent.shiftKey) {
      toggleBulkSelection(clicked.sessionId);
      return;
    }
    const editing = eventEditor.isOpen ? eventEditor.editingEvent : null;
    if (editing && editing.sessionId !== clicked.sessionId) {
      void swapEvents(editing, clicked);
      return;
    }
    openEditor(clicked);
  };

  const saveEdit = async () => {
    const editing = eventEditor.editingEvent;
    if (!editing) return;
    const override = buildSessionOverride(formState, overrideLookups, editing);
    if (leavesNoTurmas(editing, override)) {
      toast.error("Selecione pelo menos uma turma.", {
        description: "Sem turmas, a aula deixaria de aparecer no horário.",
      });
      return;
    }
    const plan = planChange(editing, override);
    if (plan) {
      const scope = await chooseWeekScope([plan]);
      // Cancelled: keep the drawer open so the draft isn't lost.
      if (!scope) return;
      const warning = warningFor(editing, formState);
      commitPlans([plan], scope, {
        title: eventLabel(editing),
        description: warning ? `Guardado — ${warning}.` : "Alterações guardadas.",
      });
    }
    closeEditor();
  };

  // Live preview of the open event's draft, layered over committed edits, so
  // the grid, lanes, arcs and distribution all recompute as the user edits —
  // before Guardar makes it permanent.
  const effectiveOverrides = useMemo(() => {
    const editing = eventEditor.isOpen ? eventEditor.editingEvent : null;
    if (!editing) return localEdits.overrides;
    const draft = buildSessionOverride(formState, overrideLookups, editing);
    return {
      ...localEdits.overrides,
      [editing.sessionId]: { ...localEdits.overrides[editing.sessionId], ...draft },
    };
  }, [
    eventEditor.isOpen,
    eventEditor.editingEvent,
    formState,
    overrideLookups,
    localEdits.overrides,
  ]);

  const overriddenSessions = useMemo(
    () => applySessionOverrides(sessionsQuery.data, effectiveOverrides),
    [sessionsQuery.data, effectiveOverrides],
  );

  // --- derived filter view ---------------------------------------------
  const filters = useScheduleFilters({
    curso,
    anos,
    ucs,
    turnos,
    turmas,
    dias,
    semanas,
    selectedDegree,
    selectedYearDetail,
    selectedYearWeeks: overriddenSessions,
    hasSaturdaySessions,
  });

  // The grid starts at 08:00 to avoid two mostly-empty rows, but a class may
  // start as early as 07:00 — so pull the start back whenever one does, and
  // nothing is ever left hidden above the first row.
  const gridStartHhmm = useMemo(
    () => gridStartFor(filters.scheduleEvents),
    [filters.scheduleEvents],
  );

  const bulkSelectedEvents = useMemo(
    () =>
      [...selectedSessionIds]
        .map((id) => filters.scheduleEvents.find((ev) => ev.sessionId === id))
        .filter((ev): ev is WeekGridEvent => !!ev),
    [selectedSessionIds, filters.scheduleEvents],
  );
  const isBulkMode = bulkSelectedEvents.length > 1;
  const placementActive = placementMode || isBulkMode;
  const placementDurationSlots = isBulkMode
    ? Math.max(...bulkSelectedEvents.map((ev) => ev.duration))
    : formState.durationSlots;

  // --- cascade ops ------------------------------------------------------
  const { handleSelectTurnos, handleSelectTurmas } = useTurnoTurmaSync({
    classes: filters.selectedYearClasses,
    turnoOrder: filters.turnoOrder,
    turmaOrder: filters.turmaOrder,
    effectiveTurnos: filters.effectiveTurnos,
    effectiveTurmas: filters.effectiveTurmas,
    setTurnos,
    setTurmas,
  });

  useScheduleViewUrl({
    degrees,
    hasYearDetail: !!selectedYearDetail,
    hasYearWeeks: sessionsQuery.data !== undefined,
    selectedYearClasses: filters.selectedYearClasses,
    ucOptions: filters.ucOptions,
    turnoOrder: filters.turnoOrder,
    turmaOrder: filters.turmaOrder,
    allWeekValues: filters.allWeekValues,
    activeDegreeId: activeDegree?.id ?? "",
    ano: filters.effectiveAnos[0] ?? "",
    ucs,
    turmas,
    dias,
    semanas,
    setCurso,
    setAnos,
    setUcs,
    setTurnos,
    setTurmas,
    setDias,
    setSemanas,
  });

  // One palette for the whole page, keyed off the year's full UC list so each
  // UC keeps its colour as the user changes other filters (#10).
  const subjectPalette = useMemo(
    () => createSubjectPalette(filters.ucOptions),
    [filters.ucOptions],
  );

  const handleSelectCurso = (nextCurso: string) => {
    setCurso(nextCurso);
    setAnos([]);
    setUcs([]);
    setTurnos([]);
    setTurmas([]);
    setSemanas([]);
    localEdits.clear();
    setSelectedSessionIds(new Set());
  };

  if (!projectId) return null;

  // Without this, a project that fails to load (e.g. a 404) leaves the page
  // blank forever: the routing-guard effect only redirects a project that
  // loaded but isn't ingestion-ready, never one whose query errored.
  if (isProjectError) {
    return (
      <div className="h-screen bg-[#f0eeeb] flex items-center justify-center text-center text-gray-500 text-lg">
        Não foi possível carregar o projeto.
      </div>
    );
  }

  if (isProjectPending) {
    return (
      <div className="h-screen bg-[#f0eeeb] flex items-center justify-center text-center text-gray-500 text-lg">
        A carregar…
      </div>
    );
  }

  return (
    <div className="h-screen bg-[#f0eeeb] flex flex-col overflow-hidden">
      <title>{project ? `Horário · ${project.name} · AGH` : "Horário · AGH"}</title>
      <ScheduleNavbar
        anyDialogOpen={eventEditor.isOpen || isConflictsDrawerOpen || isDistributionOpen}
        projectId={projectId}
        curso={curso}
        setCurso={handleSelectCurso}
        anos={filters.effectiveAnos}
        setAnos={setAnos}
        ucs={filters.effectiveUcs}
        setUcs={setUcs}
        turnos={filters.effectiveTurnos}
        setTurnos={handleSelectTurnos}
        turmas={filters.effectiveTurmas}
        setTurmas={handleSelectTurmas}
        dias={filters.effectiveDias}
        setDias={setDias}
        semanas={filters.effectiveSemanas}
        setSemanas={setSemanas}
        weekOptions={filters.weekOptions}
        dayOptions={filters.dayOptions}
        ucOptions={filters.ucOptions}
        subjectPalette={subjectPalette}
        turnoTurmaGroups={filters.turnoTurmaGroups}
        yearOptions={filters.yearOptions}
        courseOptions={courseOptions}
        onViewConflicts={() => {
          void yearConflictsQuery.refetch();
          setIsConflictsDrawerOpen(true);
        }}
        onViewDistribution={() => setIsDistributionOpen(true)}
      />

      <WeekScopeDialog
        open={scopePrompt !== null}
        message={scopePrompt?.message ?? ""}
        selectedRange={scopePrompt?.selectedRange}
        blockRange={scopePrompt?.blockRange}
        onChoose={(scope) => scopePrompt?.resolve(scope)}
        onCancel={() => scopePrompt?.resolve(null)}
      />

      <DistributionModal
        open={isDistributionOpen}
        onClose={() => setIsDistributionOpen(false)}
        events={filters.scheduleEvents}
      />

      <ConflictsDrawer
        open={isConflictsDrawerOpen}
        onClose={() => setIsConflictsDrawerOpen(false)}
        conflicts={yearConflicts}
        isLoading={yearConflictsQuery.isFetching}
        onRefresh={() => void yearConflictsQuery.refetch()}
      />

      <div className="relative flex-1 min-h-0 overflow-hidden">
        <EditEventDrawer
          key={eventEditor.editingEvent?.id ?? "new"}
          open={eventEditor.isOpen}
          collapsed={eventEditor.isCollapsed}
          onCollapsedChange={eventEditor.setIsCollapsed}
          onClose={closeEditor}
          conflicts={yearConflicts}
          ucOptions={filters.ucOptions}
          turmaOptions={filters.turmaOrder}
          teacherOptions={teacherOptions}
          roomOptions={roomOptions}
          preferredUc={filters.effectiveUcs[0]}
          event={eventEditor.editingEvent}
          formState={formState}
          dispatch={dispatchFormAndWarn}
          placementMode={placementMode}
          onTogglePlacement={() => setPlacementMode((on) => !on)}
          onSave={() => void saveEdit()}
        />
        {!canShowSchedule ? (
          <div className="h-full flex items-center justify-center text-center text-gray-500 text-lg">
            Seleciona Curso para ver o horário
          </div>
        ) : sessionsQuery.isError ? (
          <div className="h-full flex items-center justify-center text-center text-gray-500 text-lg">
            Não foi possível carregar as sessões.
          </div>
        ) : sessionsQuery.data === undefined ? (
          // First-time load: degree resolved but sessions haven't arrived yet.
          // Background refetches on filter change keep the prior grid mounted
          // so users don't see the schedule flash to a spinner.
          <div className="h-full flex items-center justify-center text-center text-gray-500 text-lg">
            A carregar sessões…
          </div>
        ) : (
          <div className="h-full min-h-0">
            <WeekGrid
              events={filters.scheduleEvents}
              marks={unavailabilityMarks}
              emptyMessage="Sem eventos para mostrar"
              startTime={gridStartHhmm}
              endTime={1930}
              weekdayLabels={WEEKDAYS.map((weekday) => WEEKDAY_LABELS_UPPER[weekday])}
              turmaShifts={filters.turmaShifts}
              selectedTurmas={filters.effectiveTurmas}
              selectedWeeks={filters.selectedWeeks}
              weekNumbers={filters.weekNumbers}
              selectedDays={filters.effectiveDias}
              includeEndSlot
              headerHeightPx={22}
              hourLabelFontPx={12}
              slotHeightPx={30}
              showHalfHourLabels
              showHalfHourDividers
              editingEventId={eventEditor.isOpen ? eventEditor.editingEvent?.id : undefined}
              selectedSessionIds={selectedSessionIds}
              subjectPalette={subjectPalette}
              placementMode={placementActive}
              placementDurationSlots={placementDurationSlots}
              onSlotClick={(weekday, minutes, turma) => {
                if (isBulkMode) {
                  void applyBulkMove(weekday, minutes, bulkSelectedEvents);
                  return;
                }
                if (!eventEditor.editingEvent) return;
                const nextState = eventDrawerFormReducer(formState, {
                  type: "placeAt",
                  weekday,
                  minutes,
                  turma,
                });
                dispatchForm({ type: "placeAt", weekday, minutes, turma });
                // One click, one change: close so a follow-up click starts a
                // fresh selection instead of continuing to move this event.
                void applyPlacement(eventEditor.editingEvent, nextState).then((placed) => {
                  if (placed) closeEditor();
                });
              }}
              onEventClick={handleEventClick}
              onHorizontalScroll={() => eventEditor.setIsCollapsed(true)}
            />
          </div>
        )}
      </div>
    </div>
  );
}
