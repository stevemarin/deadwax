"""SQLite schema for the Discogs dump.

Everything in the dump is kept (the data is meant for more than just matching),
in normalized child tables. Indexes and the full-text index are created after
the bulk load, which is much faster than maintaining them during inserts.
"""

TABLES = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- Artists -----------------------------------------------------------------
CREATE TABLE artists (
    id           INTEGER PRIMARY KEY,
    name         TEXT,
    realname     TEXT,
    profile      TEXT,
    data_quality TEXT
);
CREATE TABLE artist_namevariations (artist_id INTEGER, name TEXT);
CREATE TABLE artist_aliases        (artist_id INTEGER, alias_id INTEGER, name TEXT);
CREATE TABLE artist_members        (group_id INTEGER, member_id INTEGER, name TEXT);
CREATE TABLE artist_urls           (artist_id INTEGER, url TEXT);

-- Labels ------------------------------------------------------------------
CREATE TABLE labels (
    id           INTEGER PRIMARY KEY,
    name         TEXT,
    contactinfo  TEXT,
    profile      TEXT,
    data_quality TEXT,
    parent_id    INTEGER,
    parent_name  TEXT
);
CREATE TABLE label_urls (label_id INTEGER, url TEXT);

-- Masters -----------------------------------------------------------------
CREATE TABLE masters (
    id              INTEGER PRIMARY KEY,
    title           TEXT,
    year            INTEGER,
    main_release_id INTEGER,
    notes           TEXT,
    data_quality    TEXT
);
CREATE TABLE master_artists (
    master_id INTEGER, position INTEGER, artist_id INTEGER,
    name TEXT, anv TEXT, join_str TEXT, role TEXT
);
CREATE TABLE master_genres (master_id INTEGER, genre TEXT);
CREATE TABLE master_styles (master_id INTEGER, style TEXT);

-- Releases ----------------------------------------------------------------
CREATE TABLE releases (
    id              INTEGER PRIMARY KEY,
    status          TEXT,
    title           TEXT,
    country         TEXT,
    released        TEXT,     -- as entered, e.g. '1999-03-00'
    year            INTEGER,  -- parsed from released
    notes           TEXT,
    data_quality    TEXT,
    master_id       INTEGER,
    is_main_release INTEGER,
    artists_display TEXT,     -- 'Artist A & Artist B', for display/search
    format_summary  TEXT,     -- '2*Vinyl (LP, Album, Gatefold)'
    is_vinyl        INTEGER,  -- any format is Vinyl
    vinyl_discs     INTEGER   -- total qty across Vinyl formats
);
CREATE TABLE release_artists (
    release_id INTEGER, position INTEGER, artist_id INTEGER,
    name TEXT, anv TEXT, join_str TEXT, role TEXT
);
CREATE TABLE release_extraartists (
    release_id INTEGER, artist_id INTEGER, name TEXT, anv TEXT,
    role TEXT, tracks TEXT
);
CREATE TABLE release_labels (
    release_id INTEGER, position INTEGER, label_id INTEGER,
    name TEXT, catno TEXT, catno_key TEXT
);
CREATE TABLE release_series (
    release_id INTEGER, series_id INTEGER, name TEXT, catno TEXT
);
CREATE TABLE release_formats (
    release_id INTEGER, position INTEGER, name TEXT, qty INTEGER,
    text TEXT, descriptions TEXT  -- '; '-joined
);
CREATE TABLE release_genres (release_id INTEGER, genre TEXT);
CREATE TABLE release_styles (release_id INTEGER, style TEXT);
CREATE TABLE release_tracks (
    release_id INTEGER,
    idx        INTEGER,          -- order within release, sub-tracks included
    parent_idx INTEGER,          -- index track this is a sub-track of, else NULL
    position   TEXT,             -- 'A1', 'C2', '1-3', ...
    title      TEXT,
    duration   TEXT
);
CREATE TABLE release_track_artists (
    release_id INTEGER, track_idx INTEGER, kind TEXT,  -- 'main' | 'extra'
    artist_id INTEGER, name TEXT, anv TEXT, join_str TEXT, role TEXT
);
CREATE TABLE release_identifiers (
    release_id  INTEGER,
    type        TEXT,   -- 'Barcode', 'Matrix / Runout', 'Label Code', ...
    description TEXT,   -- 'Side A runout etching', 'Scanned', ...
    value       TEXT,
    value_key   TEXT    -- normalize.identifier_key()
);
CREATE TABLE release_companies (
    release_id INTEGER, company_id INTEGER, name TEXT, catno TEXT,
    entity_type INTEGER, entity_type_name TEXT  -- 'Pressed By', 'Mastered At', ...
);

-- Videos (masters and releases) -------------------------------------------
CREATE TABLE videos (
    entity_kind TEXT,  -- 'master' | 'release'
    entity_id INTEGER, src TEXT, title TEXT, duration INTEGER
);
"""

INDEXES = """
CREATE INDEX ix_artist_namevariations ON artist_namevariations(artist_id);
CREATE INDEX ix_artist_aliases        ON artist_aliases(artist_id);
CREATE INDEX ix_artist_members        ON artist_members(group_id);
CREATE INDEX ix_artist_members_member ON artist_members(member_id);
CREATE INDEX ix_labels_parent         ON labels(parent_id);
CREATE INDEX ix_master_artists        ON master_artists(master_id);
CREATE INDEX ix_master_artists_artist ON master_artists(artist_id);

CREATE INDEX ix_releases_master       ON releases(master_id);
CREATE INDEX ix_releases_vinyl        ON releases(is_vinyl, master_id);
CREATE INDEX ix_release_artists       ON release_artists(release_id);
CREATE INDEX ix_release_artists_artist ON release_artists(artist_id);
CREATE INDEX ix_release_extraartists  ON release_extraartists(release_id);
CREATE INDEX ix_release_labels        ON release_labels(release_id);
CREATE INDEX ix_release_labels_catno  ON release_labels(catno_key);
CREATE INDEX ix_release_labels_label  ON release_labels(label_id);
CREATE INDEX ix_release_series        ON release_series(release_id);
CREATE INDEX ix_release_formats       ON release_formats(release_id);
CREATE INDEX ix_release_genres        ON release_genres(release_id);
CREATE INDEX ix_release_styles        ON release_styles(release_id);
CREATE INDEX ix_release_tracks        ON release_tracks(release_id);
CREATE INDEX ix_release_track_artists ON release_track_artists(release_id);
CREATE INDEX ix_release_identifiers   ON release_identifiers(release_id);
CREATE INDEX ix_release_identifiers_key ON release_identifiers(value_key, type);
CREATE INDEX ix_release_companies     ON release_companies(release_id);
CREATE INDEX ix_videos                ON videos(entity_kind, entity_id);
"""

# Contentless FTS5 index over releases: rowid = release id. Catalog numbers are
# indexed both as entered and as keys so 'SHVL 804' and 'SHVL804' both hit.
FTS = """
CREATE VIRTUAL TABLE release_fts USING fts5(
    title, artists, labels, catnos, tracks,
    content='', contentless_delete=1,
    tokenize='unicode61 remove_diacritics 2'
);

INSERT INTO release_fts(rowid, title, artists, labels, catnos, tracks)
SELECT r.id,
       r.title,
       r.artists_display,
       (SELECT group_concat(name, ' ') FROM release_labels  WHERE release_id = r.id),
       (SELECT group_concat(coalesce(catno, '') || ' ' || coalesce(catno_key, ''), ' ')
          FROM release_labels WHERE release_id = r.id),
       (SELECT group_concat(title, ' ') FROM release_tracks WHERE release_id = r.id)
FROM releases r;

INSERT INTO release_fts(release_fts) VALUES ('optimize');
"""

# Insert statements: table -> column list. Parser rows are tuples in this order.
COLUMNS: dict[str, tuple[str, ...]] = {
    "artists": ("id", "name", "realname", "profile", "data_quality"),
    "artist_namevariations": ("artist_id", "name"),
    "artist_aliases": ("artist_id", "alias_id", "name"),
    "artist_members": ("group_id", "member_id", "name"),
    "artist_urls": ("artist_id", "url"),
    "labels": ("id", "name", "contactinfo", "profile", "data_quality", "parent_id", "parent_name"),
    "label_urls": ("label_id", "url"),
    "masters": ("id", "title", "year", "main_release_id", "notes", "data_quality"),
    "master_artists": ("master_id", "position", "artist_id", "name", "anv", "join_str", "role"),
    "master_genres": ("master_id", "genre"),
    "master_styles": ("master_id", "style"),
    "releases": (
        "id",
        "status",
        "title",
        "country",
        "released",
        "year",
        "notes",
        "data_quality",
        "master_id",
        "is_main_release",
        "artists_display",
        "format_summary",
        "is_vinyl",
        "vinyl_discs",
    ),
    "release_artists": ("release_id", "position", "artist_id", "name", "anv", "join_str", "role"),
    "release_extraartists": ("release_id", "artist_id", "name", "anv", "role", "tracks"),
    "release_labels": ("release_id", "position", "label_id", "name", "catno", "catno_key"),
    "release_series": ("release_id", "series_id", "name", "catno"),
    "release_formats": ("release_id", "position", "name", "qty", "text", "descriptions"),
    "release_genres": ("release_id", "genre"),
    "release_styles": ("release_id", "style"),
    "release_tracks": ("release_id", "idx", "parent_idx", "position", "title", "duration"),
    "release_track_artists": (
        "release_id",
        "track_idx",
        "kind",
        "artist_id",
        "name",
        "anv",
        "join_str",
        "role",
    ),
    "release_identifiers": ("release_id", "type", "description", "value", "value_key"),
    "release_companies": (
        "release_id",
        "company_id",
        "name",
        "catno",
        "entity_type",
        "entity_type_name",
    ),
    "videos": ("entity_kind", "entity_id", "src", "title", "duration"),
}


def insert_sql(table: str) -> str:
    cols = COLUMNS[table]
    return f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
