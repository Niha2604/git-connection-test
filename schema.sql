-- WinterRoute database. Built by scripts/build_db.py, never edited by hand.
-- Dates are YYYY-MM-DD text. An empty date means "the source does not say".
PRAGMA foreign_keys = ON;
PRAGMA user_version = 1;

CREATE TABLE segments (
  id          TEXT PRIMARY KEY NOT NULL CHECK (trim(id) <> ''),
  name        TEXT NOT NULL CHECK (trim(name) <> ''),
  sort_order  INTEGER NOT NULL UNIQUE
);

CREATE TABLE notices (
  id               TEXT PRIMARY KEY NOT NULL CHECK (trim(id) <> ''),
  kind             TEXT NOT NULL CHECK (kind IN ('order', 'day_report', 'standing_page')),
  title            TEXT NOT NULL CHECK (trim(title) <> ''),
  summary          TEXT NOT NULL CHECK (trim(summary) <> ''),
  excerpt          TEXT NOT NULL CHECK (trim(excerpt) <> '' AND length(excerpt) <= 200),
  applies_to       TEXT NOT NULL CHECK (trim(applies_to) <> ''),
  source_name      TEXT NOT NULL CHECK (trim(source_name) <> ''),
  source_type      TEXT NOT NULL CHECK (source_type IN ('official', 'news')),
  source_url       TEXT NOT NULL CHECK (source_url LIKE 'https://_%'),
  published_on     TEXT CHECK (published_on IS NULL OR published_on IS date(published_on)),
  observed_on      TEXT CHECK (observed_on  IS NULL OR observed_on  IS date(observed_on)),
  valid_from       TEXT CHECK (valid_from   IS NULL OR valid_from   IS date(valid_from)),
  valid_until      TEXT CHECK (valid_until  IS NULL OR valid_until  IS date(valid_until)),
  listed_until     TEXT CHECK (listed_until IS NULL OR listed_until IS date(listed_until)),
  time_note        TEXT,
  uncertainty      TEXT,
  last_checked_at  TEXT NOT NULL CHECK (datetime(last_checked_at) IS NOT NULL),
  supersedes_id    TEXT REFERENCES notices(id) DEFERRABLE INITIALLY DEFERRED,

  -- Only a day report describes one observed day, and it must say which day.
  CHECK ((kind = 'day_report') = (observed_on IS NOT NULL)),
  -- Only an order can have a validity period.
  CHECK (kind = 'order' OR (valid_from IS NULL AND valid_until IS NULL)),
  -- An order with no dates at all would match every day ever.
  CHECK (kind <> 'order' OR published_on IS NOT NULL OR valid_from IS NOT NULL),
  CHECK (valid_from IS NULL OR valid_until IS NULL OR valid_from <= valid_until),
  CHECK (supersedes_id IS NULL OR supersedes_id <> id)
);

CREATE TABLE notice_segments (
  notice_id   TEXT NOT NULL REFERENCES notices(id),
  segment_id  TEXT NOT NULL REFERENCES segments(id),
  PRIMARY KEY (notice_id, segment_id)
);

CREATE INDEX idx_notice_segments_segment ON notice_segments(segment_id);

CREATE TABLE notice_rules (
  notice_id  TEXT NOT NULL REFERENCES notices(id),
  vehicle    TEXT NOT NULL CHECK (vehicle IN ('4x2', '4x4')),
  effect     TEXT NOT NULL CHECK (effect IN
             ('not_allowed', 'conditional', 'reported_open', 'not_stated')),
  condition  TEXT,
  PRIMARY KEY (notice_id, vehicle),
  -- A condition is required for 'conditional' and forbidden for anything else.
  CHECK ((effect = 'conditional') = (condition IS NOT NULL AND trim(condition) <> ''))
);
