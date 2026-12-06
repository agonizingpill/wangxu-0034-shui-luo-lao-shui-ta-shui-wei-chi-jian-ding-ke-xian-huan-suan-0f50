-- 旧纸带：一笔记一笔；离线辨字各交各的，整卷复原可以整体撤下。
CREATE TABLE tape_rolls (
    code text PRIMARY KEY,
    tower text NOT NULL REFERENCES water_towers(code),
    gauge text REFERENCES gauge_strips(code),
    calibration_job bigint REFERENCES jobs(id),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'review')),
    revision integer NOT NULL DEFAULT 0 CHECK (revision >= 0),
    note text,
    report jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    solved_at timestamptz,
    CHECK ((gauge IS NULL) = (calibration_job IS NULL))
);

CREATE TABLE tape_entries (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    roll text NOT NULL REFERENCES tape_rolls(code),
    seq integer NOT NULL CHECK (seq >= 1),
    observed_at timestamptz NOT NULL,
    handwriting text NOT NULL CHECK (length(handwriting) >= 1),
    UNIQUE (roll, seq),
    UNIQUE (roll, observed_at)
);

CREATE TABLE tape_passes (
    roll text NOT NULL REFERENCES tape_rolls(code),
    pass_ref text NOT NULL,
    transcriber text NOT NULL REFERENCES users(username),
    registered_at timestamptz NOT NULL DEFAULT now(),
    synced_at timestamptz,
    PRIMARY KEY (roll, pass_ref),
    UNIQUE (roll, transcriber)
);

CREATE TABLE tape_candidates (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entry_id bigint NOT NULL REFERENCES tape_entries(id),
    pass_ref text NOT NULL,
    tick numeric(8,3) NOT NULL CHECK (tick >= 0),
    confidence numeric(4,3) NOT NULL CHECK (confidence > 0 AND confidence <= 1),
    received_at timestamptz NOT NULL DEFAULT now(),
    voided_at timestamptz,
    void_reason text,
    CHECK ((voided_at IS NULL) = (void_reason IS NULL)),
    UNIQUE (entry_id, pass_ref, tick)
);
CREATE INDEX tape_candidates_entry ON tape_candidates(entry_id, pass_ref);

CREATE TABLE tape_resolutions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entry_id bigint NOT NULL REFERENCES tape_entries(id),
    candidate_id bigint NOT NULL REFERENCES tape_candidates(id),
    level_mm numeric(9,3) NOT NULL,
    gauge text NOT NULL REFERENCES gauge_strips(code),
    calibration_job bigint NOT NULL REFERENCES jobs(id),
    revision integer NOT NULL,
    computed_at timestamptz NOT NULL DEFAULT now(),
    withdrawn_at timestamptz
);
CREATE UNIQUE INDEX tape_resolution_current
    ON tape_resolutions(entry_id) WHERE withdrawn_at IS NULL;
