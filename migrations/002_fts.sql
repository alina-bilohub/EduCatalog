-- 002: повнотекстовий індекс (rowid = materials.id)
CREATE VIRTUAL TABLE materials_fts USING fts5(
  title, description, keywords, body,
  tokenize = 'unicode61 remove_diacritics 2'
);
