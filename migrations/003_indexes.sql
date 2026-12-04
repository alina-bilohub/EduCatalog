-- 003: індекси для фільтрів, сортування та перевірок доступу
CREATE INDEX ix_materials_discipline ON materials(discipline_id);
CREATE INDEX ix_materials_category   ON materials(category_id);
CREATE INDEX ix_materials_status_upd ON materials(status, updated_at DESC);
CREATE INDEX ix_materials_author     ON materials(author_id);
CREATE INDEX ix_versions_material    ON material_versions(material_id, version_no DESC);
CREATE INDEX ix_downloads_version    ON download_records(version_id);
CREATE INDEX ix_enroll_user          ON enrollments(user_id);
CREATE INDEX ix_dt_user              ON discipline_teachers(user_id);
CREATE INDEX ix_audit_at             ON audit_log(at DESC);
CREATE INDEX ix_login_attempts       ON login_attempts(login, at);
