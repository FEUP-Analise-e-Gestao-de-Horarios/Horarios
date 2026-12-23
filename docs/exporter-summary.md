# Exporter Summary

## Overview

The exporter is the feature that turns timetable edits into a structured change report. Instead of only knowing that the current project database differs from the imported timetable, the system computes a domain-specific export payload that answers four practical questions:

- what sessions were added or removed;
- which resources are now in conflict;
- which modified sessions must move before others;
- how those changes should be presented to a user reviewing the timetable.

In this project, the exporter is not yet a direct integration with an external scheduling system. Its current role is to generate a reliable, human-readable description of timetable changes that can be inspected in the UI and downloaded as plain text.

The end-to-end flow is:

1. the frontend calls `POST /api/projects/<project_id>/export/`;
2. the backend compares `general_database.db` against `initial_database.db`;
3. the backend computes added/removed sessions, resource conflicts, and ordered modification steps;
4. the frontend renders the exporter page from that payload;
5. the same frontend data model also powers the plain-text download.

## Data Sources

The exporter works from the two timetable databases stored per project:

- `initial_database.db`: the imported baseline timetable;
- `general_database.db`: the current editable timetable after user changes.

The comparison is always relative to those two databases. That matters because the exporter is not reconstructing history from a log of edits. It infers the current change set by diffing the baseline and edited states.

## Backend Entry Point

The main HTTP entry point is `backend/src/projects/views/export.py`, implemented by `ProjectExportView`.

Its responsibilities are:

- verify that the user is authenticated;
- verify that the project exists.

The endpoint takes no input: the request body is ignored.

The export is computed from the two databases on every request and nothing is cached on the server, so the response always reflects the current timetable.

## Backend Pipeline

### 1. Project database setup

The exporter opens a session on the project's `general_database.db`. Inside that session it also attaches `initial_database.db` under a SQLite alias so both copies of the timetable can be queried from the same connection.

This attached-database strategy is what allows the exporter to compare the same tables across the baseline and edited states using direct SQLite `EXCEPT` queries and per-record diffs.

### 2. Added and removed sessions

Added and removed sessions are computed by `SessionDAO.get_added_removed_records()`.

This logic compares the `sessions` table in `main` and the attached initial database and returns:

- `added`: session ids present only in `general_database.db`;
- `removed`: session ids present only in `initial_database.db`.

At this layer the exporter intentionally keeps the added/removed payload minimal. For sessions it currently returns only ids, which is enough for the UI counts and for later expansion if needed.

### 3. Field-level modifications

Modified sessions are computed by `SessionDAO.get_changes_only()`. This starts from the generic record diffing logic in `BaseDAO.get_changes_only()`, which:

- matches rows present in both databases by primary key;
- compares non-primary-key columns;
- records only fields whose values differ;
- stores each field diff as `{ "old": ..., "new": ... }`.

`SessionDAO` then enriches that base diff with session-specific relation changes:

- room changes from `session_rooms`;
- teacher changes from `session_teachers`;
- class-subject relation changes from `session_class_subjects`.

Those relation changes are reshaped into exporter-friendly buckets:

- `rooms: { added: [...], removed: [...] }`
- `teachers: { added: [...], removed: [...] }`
- `class_subjects: { added: [...], removed: [...] }`

The enrichment step also resolves display data from related tables, such as:

- room name, type, size, and seats;
- teacher number, acronym, and name;
- class code and shift;
- subject number, code, acronym, and name.

The class-subject pair is kept together deliberately so the exporter does not misreport a subject reassignment as separate unrelated class and subject changes.

### 4. Conflict detection

Conflict detection is delegated to resource-specific DAOs backed by the shared `ConflictResourceDAO` in `backend/src/projects/projects_db/dao/conflict_resource_dao.py`.

The exporter computes three conflict families:

- `rooms_conflicts`;
- `teacher_conflicts`;
- `classes_conflicts`.

The shared conflict algorithm works in several passes:

1. query all scheduled allocations for one resource kind;
2. bucket rows by resource identity, week, and weekday;
3. convert timetable slots into minute ranges;
4. cluster overlapping rows into one conflict window;
5. discard clusters that contain only one session;
6. group equivalent weekly conflicts across recurring weeks;
7. add `subject_labels` so the frontend can show useful subject context inside the conflict card.

Each grouped conflict row carries:

- the resource identity and display label;
- a representative `week`;
- optional `weeks` for recurring grouped conflicts;
- `weekday`, `start_time`, and `duration`;
- `session_ids` participating in the overlap;
- `collisions`, representing the maximum number of simultaneous sessions in the grouped window;
- `subject_labels`, used to make the UI more readable.

This design is important because the exporter does not simply flag pairwise overlaps. It tries to present resource conflicts as a single human-readable time window, even when the same pattern repeats across multiple weeks.

### 5. Modification ordering with dependency graphs

The most specialized backend logic lives in `backend/src/exporter/export_graph.py`.

Its job is not just to list changed sessions, but to answer the harder question: in what order should the user conceptually apply those changes?

To do that, `ExportGraph`:

- loads the current session snapshots for all changed sessions from `general_database.db`;
- loads the initial snapshots for the same sessions from `initial_database.db`;
- loads all weeks that belong to the original recurring block of each changed session;
- builds movement information for time and resources;
- records which resource slots the changed sessions occupy in the current timetable;
- builds a dependency graph between the changed sessions;
- condenses that graph into ordered change groups.

#### Session snapshots and occupancy

Snapshot loading is handled by `ExportSnapshotDAO` in `backend/src/projects/projects_db/dao/export_snapshot_dao.py`. The export view opens a session on each database and passes both to `ExportGraph`.

For each changed session, the loader builds a public snapshot that includes:

- id and original block id;
- week, weekday, start time, and duration;
- room names;
- teacher public details;
- class codes;
- subject details.

Internally, it also keeps normalized room, teacher, and class ids so graph construction can reason about resource occupancy without exposing those helper fields in the final API response.

Occupancy needs no query of its own. Only another changed session can block a change, so the current snapshots of the changed sessions already say who ends up in each resource/time slot.

#### Vacated slots

For each changed session, the exporter reconstructs:

- the old time placement from the diff plus the initial snapshot;
- the new time placement from the current snapshot;
- the old and new resource sets for rooms, teachers, and classes.

From those it works out, separately for rooms, teachers, and classes, which resource/time slots the session vacates:

- a session that changed week, weekday, or time leaves its old slots for every old resource;
- a session that only changed resources leaves the slots of the resources it no longer uses.

#### Dependency graph

The exporter then links each changed session to the changed sessions that end up in the slots it vacates, giving a session-level dependency graph. Each link records whether a room, a teacher, or a class causes it.

The edge direction is:

- `vacating_change -> occupying_change`

That means session B depends on session A when B ends up in a slot that A vacates, so A has to move first. This makes the graph meaningful for export ordering:

- if there is no cycle, a topological order gives a safe sequence of moves;
- if there is a cycle, the exporter checks whether it is an exact time-slot exchange.

#### `move` versus `exchange`

Strongly connected components are grouped together. A group becomes:

- `exchange` if all sessions in the cycle swap exact old and new time placements;
- `move` otherwise.

This distinction is what allows the frontend to present a genuine timetable swap differently from a normal relocation.

#### Grouping recurring changes

The exporter does not always emit one step per changed row. If multiple changed rows belong to the same recurring block and share the same meaningful modifications, they are grouped into a single export step.

That grouping key is based on:

- `original_block_id`;
- the set of groupable changes, excluding the raw `week` diff.

This is a deliberate presentation choice. Different weeks inside the same recurring block naturally differ by date, so keeping `week` in the grouping key would split a recurring modification back into separate rows even when the user expects one grouped change.

Each final modification step includes:

- `type`: `move` or `exchange`;
- `original_block_id`;
- `session_ids` participating in the grouped step;
- `weeks`;
- `week_range` with `start`, `end`, and `contiguous`;
- `applies_to_all_weeks`;
- `modifications`;
- `dependencies`;
- a representative `session` snapshot for display.

`week_range` is considered contiguous only when consecutive weeks are exactly seven days apart.

## Payload Shape

The API schemas live in `backend/src/exporter/schemas.py`. The response is a `ProjectExportPayload`, which contains:

- `added_removed_sessions`;
- `rooms_conflicts`;
- `teacher_conflicts`;
- `classes_conflicts`;
- `modification_steps`;
- `checked_item_keys`.

All display data is embedded directly in each record, so the frontend renders the payload as it arrives. Each step's `modifications` lists only the fields that changed.

## Frontend Fetch

The frontend exporter page lives in `frontend/src/pages/ExporterPage.tsx`.

The page uses:

- `useProject()` to load project metadata for the page title and navbar;
- `useProjectExport()` to fetch exporter data.

`useProjectExport()` is defined in `frontend/src/api/hooks/useDashboard.ts`. It posts to `/api/projects/<project_id>/export/` and returns the response as a `ProjectExportPayload`, typed in `frontend/src/types/exporter.ts`.

## Frontend Rendering Flow

### 1. Page shell

`ExporterPage.tsx` renders the page shell and passes the export query state into `ExportStatusSection`.

It also persists exporter scroll position in `sessionStorage`, keyed by project id. That state is only restored when returning to the page without a more specific selected-conflict target.

### 2. Status section

`frontend/src/components/exporter/ExportStatusSection.tsx` is the top-level UI wrapper for the exporter content.

It handles:

- loading state;
- error state;
- success state;
- the `Recalcular` button;
- the `Exportar texto` button.

On success it renders `ExportResults`.

### 3. Results composition

`frontend/src/components/exporter/ExportResults.tsx` assembles the main exporter sections:

- summary stats;
- conflicts;
- added/removed sessions;
- modification plan.

Before rendering, it derives several helper structures from the payload:

- grouped modification-plan items with `buildModificationPlanItems()`;
- dependency lookup with `buildDependencyLookup()`;
- set of session ids involved in conflicts with `buildConflictSessionIds()`;
- lookup from changed session id to the first matching conflict card with `buildConflictLookup()`.

These helpers allow the UI to cross-link change steps and conflicts without changing the backend payload.

### 4. Summary stats

`ExporterStats.tsx` renders top-level counts for:

- steps;
- changes;
- added sessions;
- removed sessions;
- conflicts.

This gives the user an immediate high-level read of the export result before they inspect details.

### 5. Conflicts section

`ExporterConflictsSection.tsx` renders separate columns for:

- room conflicts;
- teacher conflicts;
- class conflicts.

Each conflict row is rendered by `ConflictRows.tsx` as a real clickable `Link`, not just a styled card. The card shows:

- the resource label;
- optional subject labels;
- recurring week label;
- weekday;
- start time;
- number of impacted sessions.

Each card links to the corresponding timetable detail view for the affected resource, using helpers from `frontend/src/utils/exporter/conflictLinks.ts`.

Those helpers build URLs for:

- room detail route;
- teacher detail route;
- class detail route.

They also append query parameters describing the conflicting weeks and sessions so the destination timetable can open on the correct context and highlight the relevant sessions.

### 6. Exporter-specific navigation state

Exporter navigation state is handled by `useExporterNavigationState()` plus utility helpers in `frontend/src/utils/exporter/pageState.ts`.

This layer persists:

- whether the conflicts section is open;
- which conflict card was clicked before navigation away from the exporter;
- the exporter scroll position.

It also provides smooth-scroll highlighting for:

- jumping from a dependency reference to another modification step;
- jumping from a modification step with an unresolved conflict to the matching conflict card;
- restoring the previously selected conflict card when the user returns from a timetable detail page.

That navigation work matters because the exporter is meant to be investigatory. A user often clicks from a conflict card into a timetable, then needs to come back to the same card and continue reviewing the export.

### 7. Modification plan rendering

The modification plan UI lives mainly in `ModificationPlanSection.tsx` and related components under `frontend/src/components/exporter/modification-plan/`.

It renders one card per plan item, where a plan item is either:

- a single step;
- a clustered exchange group.

`buildModificationPlanItems()` groups exchange steps that depend on each other into one UI cluster. This prevents a multi-session swap from being shown as unrelated separate cards.

Each step card shows:

- whether it is `Mover` or `Troca`;
- the representative session title built from classes, subjects, weekday, and start time;
- whether it applies only to selected weeks;
- the session attributes in a collapsible detail block;
- field-by-field modifications;
- dependency links to later steps;
- an unresolved conflict warning if the changed session still appears in a conflict group.

Dependency links use anchor ids derived from session ids, so clicking a dependency highlights and scrolls to the relevant step card. Conflict warnings likewise jump back to the relevant conflict card inside the conflicts section.

### 8. Added and removed sessions

The exporter renders added and removed session groups in `AddedRemovedSessions.tsx`.

These rows are simpler than the modification-plan cards because they describe sessions that only exist on one side of the diff. They still serve an important role in the report because they cover changes that are not expressible as a move or exchange.

## Plain-Text Export

The downloadable text export is generated entirely on the frontend by `frontend/src/utils/exporter/exportPlainText.ts`.

It reuses the same computed helpers as the visual exporter:

- grouped modification-plan items;
- dependency lookup;
- conflict lookup;
- unresolved-conflict detection.

The text file currently contains:

- a title and generation timestamp;
- added-session and removed-session sections;
- the ordered modification plan;
- per-step detail lines for week scope, duration, visible dependencies, unresolved conflicts, and field-level changes.

The UI exposes this through the `Exportar texto` button in `ExportStatusSection.tsx`, which creates a Blob and downloads a file named like:

- `alteracoes-horario-YYYY-MM-DD.txt`

This is useful because the human-readable export is not tied to the browser view. The user can generate a shareable snapshot of the current timetable change set without a separate backend export format.

## Important Design Decisions

Several implementation choices define how the exporter behaves:

### Baseline-versus-current diffing

The exporter compares two full timetable states, not a mutation log. That keeps the feature robust even if edits happened through multiple UI paths, but it also means the export always describes the net effect, not the exact chronological history of user actions.

### Occupancy from changed sessions only

The graph algorithm takes resource occupancy from the changed sessions it has already loaded, which keeps graph construction proportional to the number of changes instead of the size of the timetable.

### Grouped recurring changes

Recurring sessions are grouped by original block and shared modifications, with explicit week metadata. This makes the report read more like timetable operations and less like raw row diffs.

## Supporting Files

Beyond the main request/response and UI files, a few supporting files are relevant to understanding or testing the exporter:

- `backend/src/projects/projects_db/dao/export_snapshot_dao.py`: loads session snapshots for graph construction;
- `backend/src/exporter/export_graph_types.py`: shared typed structures for placements, resource movements, and graph nodes;
- `frontend/src/types/exporter.ts`: frontend type definitions for the export payload;
- `frontend/src/utils/exporter/conflicts.ts`: conflict lookups and anchor generation;
- `frontend/src/utils/exporter/modificationPlan.ts`: exchange clustering and dependency label mapping;
- `frontend/src/utils/exporter/dashboardNavigation.ts`: detail-page helpers for conflict highlighting.

There are also exporter-focused tests in both backend and frontend utility files, including tests around conflict navigation helpers, modification-plan grouping, and plain-text generation.

## Current Scope and Limitations

The exporter is already a full end-to-end feature, but its scope is still bounded:

- it describes the current diff between baseline and edited timetable state, not an audit trail of user actions;
- it is designed for internal review and text export, not yet for direct publication into an external scheduling platform;
- added and removed sessions are currently represented more minimally than modification steps;
- dependency ordering is strongest for changed sessions that interact through rooms, teachers, or classes, which is exactly the domain the export graph models.

## Conclusion

From a backend perspective, the exporter is a pipeline that compares two timetable databases, detects conflicts, builds a dependency-aware change graph, and groups recurring modifications.

From a frontend perspective, it is a page that fetches the export, renders summaries, conflicts, and modification steps, preserves navigation state while the user investigates timetable details, and produces a downloadable plain-text report from the same data.

Taken together, the exporter is the project's explanation layer for timetable edits: it translates low-level database differences into an ordered, inspectable, report-ready description of schedule change.
