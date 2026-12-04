-- 001: доменна модель (користувачі, дисципліни, матеріали, версії, доступ, журнали)
CREATE TABLE users (
  id            INTEGER PRIMARY KEY,
  login         TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(login) BETWEEN 3 AND 32),
  display_name  TEXT NOT NULL CHECK (length(display_name) BETWEEN 2 AND 100),
  role          TEXT NOT NULL CHECK (role IN ('student','teacher','admin')),
  password_hash TEXT NOT NULL,
  is_active     INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE disciplines (
  id          INTEGER PRIMARY KEY,
  code        TEXT NOT NULL UNIQUE CHECK (length(code) BETWEEN 2 AND 20),
  title       TEXT NOT NULL CHECK (length(title) BETWEEN 3 AND 150),
  description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE discipline_teachers (
  discipline_id INTEGER NOT NULL REFERENCES disciplines(id) ON DELETE CASCADE,
  user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY (discipline_id, user_id)
);

CREATE TABLE enrollments (
  discipline_id INTEGER NOT NULL REFERENCES disciplines(id) ON DELETE CASCADE,
  user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY (discipline_id, user_id)
);

CREATE TABLE access_categories (
  id          INTEGER PRIMARY KEY,
  code        TEXT NOT NULL UNIQUE,
  title       TEXT NOT NULL,
  description TEXT NOT NULL
);
INSERT INTO access_categories (id, code, title, description) VALUES
 (1,'public','Відкритий','Будь-який авторизований користувач'),
 (2,'course','Для студентів дисципліни','Студенти, записані на дисципліну, та її викладачі'),
 (3,'staff','Лише викладачі','Усі викладачі та адміністратори'),
 (4,'private','Закритий','Лише автор і адміністратор');

CREATE TABLE materials (
  id                 INTEGER PRIMARY KEY,
  discipline_id      INTEGER NOT NULL REFERENCES disciplines(id),
  title              TEXT NOT NULL CHECK (length(title) BETWEEN 3 AND 200),
  description        TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
  keywords           TEXT NOT NULL DEFAULT '' CHECK (length(keywords) <= 300),
  category_id        INTEGER NOT NULL REFERENCES access_categories(id),
  author_id          INTEGER NOT NULL REFERENCES users(id),
  status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
  current_version_id INTEGER,
  created_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  updated_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  archived_at        TEXT,
  archived_by        INTEGER REFERENCES users(id)
);

CREATE TABLE material_versions (
  id            INTEGER PRIMARY KEY,
  material_id   INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
  version_no    INTEGER NOT NULL CHECK (version_no >= 1),
  original_name TEXT NOT NULL,
  stored_name   TEXT NOT NULL UNIQUE,
  ext           TEXT NOT NULL,
  mime_type     TEXT NOT NULL,
  size_bytes    INTEGER NOT NULL CHECK (size_bytes > 0),
  sha256        TEXT NOT NULL,
  comment       TEXT NOT NULL DEFAULT '' CHECK (length(comment) <= 500),
  text_status   TEXT NOT NULL CHECK (text_status IN ('indexed','unsupported','empty','failed')),
  uploaded_by   INTEGER NOT NULL REFERENCES users(id),
  uploaded_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  UNIQUE (material_id, version_no)
);

CREATE TABLE download_records (
  id         INTEGER PRIMARY KEY,
  version_id INTEGER NOT NULL REFERENCES material_versions(id) ON DELETE CASCADE,
  user_id    INTEGER NOT NULL REFERENCES users(id),
  at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE audit_log (
  id          INTEGER PRIMARY KEY,
  at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
  user_id     INTEGER,
  action      TEXT NOT NULL,
  object_type TEXT NOT NULL DEFAULT '',
  object_id   INTEGER,
  detail      TEXT NOT NULL DEFAULT ''
);

CREATE TABLE login_attempts (
  id    INTEGER PRIMARY KEY,
  login TEXT NOT NULL COLLATE NOCASE,
  at    INTEGER NOT NULL
);
