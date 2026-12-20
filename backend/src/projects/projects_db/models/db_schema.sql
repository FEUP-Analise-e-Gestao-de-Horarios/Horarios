-- This file is only here for reference and documentation,
-- this file is not actually used anywhere

-----------------------------------------------------------
-- Rooms
-----------------------------------------------------------

CREATE TABLE rooms (
    id     UUID PRIMARY KEY,
    name   TEXT UNIQUE NOT NULL,
    type   TEXT,
    size   TEXT,
    seats  TEXT
);

CREATE TABLE room_red_blocks (
    id       UUID PRIMARY KEY,
    hour     INT NOT NULL,
    weekday  TEXT NOT NULL,

    room_id  UUID NOT NULL REFERENCES rooms(id)
);


-----------------------------------------------------------
-- Teachers
-----------------------------------------------------------

CREATE TABLE teachers (
    id       UUID PRIMARY KEY,
    number   INT UNIQUE NOT NULL,
    acronym  TEXT NOT NULL,
    name     TEXT NOT NULL
);

CREATE TABLE teacher_red_blocks (
    id          UUID PRIMARY KEY,
    hour        INT NOT NULL,
    weekday     TEXT NOT NULL,

    teacher_id  UUID NOT NULL REFERENCES teachers(id)
);


-----------------------------------------------------------
-- Subjects
-----------------------------------------------------------

CREATE TABLE degrees (
    id       UUID PRIMARY KEY,
    acronym  TEXT UNIQUE NOT NULL,
    name     TEXT NOT NULL
);

CREATE TABLE years (
    id         UUID PRIMARY KEY,
    number     INT NOT NULL,

    degree_id  UUID NOT NULL REFERENCES degrees(id),

    UNIQUE (degree_id, number)
);

CREATE TABLE subjects (
    id       UUID PRIMARY KEY,
    number   INT UNIQUE NOT NULL,
    code     TEXT UNIQUE NOT NULL,
    acronym  TEXT NOT NULL,
    name     TEXT NOT NULL
);

-- A subject can be taught across several years (shared/optional UCs).
CREATE TABLE subject_years (
    subject_id  UUID NOT NULL REFERENCES subjects(id),
    year_id     UUID NOT NULL REFERENCES years(id),

    PRIMARY KEY (subject_id, year_id)
);


-----------------------------------------------------------
-- Classes
-----------------------------------------------------------

CREATE TABLE classes (
    id       UUID PRIMARY KEY,
    code     TEXT UNIQUE NOT NULL,
    shift    INT NOT NULL,

    year_id  UUID NOT NULL REFERENCES years(id)
);

CREATE TABLE class_red_blocks (
    id        UUID PRIMARY KEY,
    hour      INT NOT NULL,
    weekday   TEXT NOT NULL,

    class_id  UUID NOT NULL REFERENCES classes(id)
);


-----------------------------------------------------------
-- Sessions
-----------------------------------------------------------

CREATE TABLE sessions (
    id                 UUID PRIMARY KEY,
    week               DATE NOT NULL,
    weekday            TEXT NOT NULL,
    start_time         INT NOT NULL,
    duration           INT NOT NULL,
    type               TEXT NOT NULL,
    original_block_id  UUID NOT NULL,

    UNIQUE (week, original_block_id)
);

CREATE INDEX ix_sessions_conflict_slot
    ON sessions(week, weekday, start_time, duration, id);

CREATE TABLE session_rooms (
    session_id  UUID NOT NULL REFERENCES sessions(id),
    room_id     UUID NOT NULL REFERENCES rooms(id),

    PRIMARY KEY (session_id, room_id)
);

CREATE INDEX ix_session_rooms_room_session
    ON session_rooms(room_id, session_id);

CREATE TABLE session_teachers (
    session_id  UUID NOT NULL REFERENCES sessions(id),
    teacher_id  UUID NOT NULL REFERENCES teachers(id),

    PRIMARY KEY (session_id, teacher_id)
);

CREATE INDEX ix_session_teachers_teacher_session
    ON session_teachers(teacher_id, session_id);

CREATE TABLE sessions_classes_subject (
    session_id  UUID NOT NULL REFERENCES sessions(id),
    class_id    UUID NOT NULL REFERENCES classes(id),
    subject_id  UUID NOT NULL REFERENCES subjects(id),

    PRIMARY KEY (session_id, class_id, subject_id),
    UNIQUE (session_id, class_id)
);

CREATE INDEX ix_sessions_classes_subject_class_session
    ON sessions_classes_subject(class_id, session_id);


-----------------------------------------------------------
-- Parallel blocks
-----------------------------------------------------------

CREATE TABLE parallel_block_group_members (
    parallel_block_group_id  UUID NOT NULL,
    original_block_id        UUID NOT NULL,

    PRIMARY KEY (parallel_block_group_id, original_block_id),
    UNIQUE (original_block_id)
);

-- Candidate groups the user has marked as reviewed/confirmed. A subject is
-- confirmed only when every one of its current candidate components is listed
-- here; the candidates endpoint prunes ids that no longer belong to a
-- fully-confirmed subject on every read.
CREATE TABLE parallel_confirmed_candidates (
    candidate_group_id  UUID NOT NULL,

    PRIMARY KEY (candidate_group_id)
);


-----------------------------------------------------------
-- Exporter
-----------------------------------------------------------

CREATE TABLE modified_sessions (
    modification_number  INT PRIMARY KEY,
    session_id           UUID NOT NULL UNIQUE REFERENCES sessions(id) ON DELETE CASCADE,
    step_type            TEXT NOT NULL,
    step_key             TEXT NOT NULL,
    step_payload         TEXT NOT NULL
);

CREATE INDEX ix_modified_sessions_session_id ON modified_sessions(session_id);
CREATE INDEX ix_modified_sessions_modification_number
    ON modified_sessions(modification_number);

CREATE TABLE export_cache (
    cache_key   TEXT PRIMARY KEY,
    payload     TEXT NOT NULL,
    updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Exporter work items the user has ticked off.
CREATE TABLE export_checklist_items (
    item_key    TEXT PRIMARY KEY,
    updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-----------------------------------------------------------
-- Migrations
-----------------------------------------------------------

-- The tables and triggers below are not ORM models: they are created by the
-- per-project migrations in `projects_db/migrations/`, which run whenever a
-- project database is opened through `init_engine`.

CREATE TABLE project_db_migrations (
    migration_id  TEXT PRIMARY KEY,
    applied_at    DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Holds the `project_export_dirty` flag ('1' = the cached export is stale).
CREATE TABLE export_state (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- One trigger per (table, action) sets the dirty flag, for INSERT, UPDATE and
-- DELETE on: sessions, session_rooms, session_teachers,
-- sessions_classes_subject, rooms, teachers, classes, subjects.
-- They are named `export_dirty_<table>_<action>` and all share this body:
CREATE TRIGGER export_dirty_sessions_update
AFTER UPDATE ON sessions
BEGIN
    INSERT OR IGNORE INTO export_state (key, value, updated_at)
    VALUES ('project_export_dirty', '1', CURRENT_TIMESTAMP);
    UPDATE export_state
    SET value = '1',
        updated_at = CURRENT_TIMESTAMP
    WHERE key = 'project_export_dirty';
END;
