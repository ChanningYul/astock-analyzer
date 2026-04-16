package store

import (
	"database/sql"
	"fmt"
	"os"
	"path/filepath"

	_ "github.com/mattn/go-sqlite3"
)

type Store struct {
	db *sql.DB
}

func New(dbPath string) (*Store, error) {
	if err := os.MkdirAll(filepath.Dir(dbPath), 0o755); err != nil {
		return nil, fmt.Errorf("create db dir: %w", err)
	}

	db, err := sql.Open("sqlite3", dbPath+"?_journal_mode=WAL&_foreign_keys=on")
	if err != nil {
		return nil, fmt.Errorf("open db: %w", err)
	}

	s := &Store{db: db}
	if err := s.migrate(); err != nil {
		db.Close()
		return nil, fmt.Errorf("migrate: %w", err)
	}
	return s, nil
}

func (s *Store) Close() error {
	return s.db.Close()
}

// DB returns the underlying database connection for queries.
func (s *Store) DB() *sql.DB {
	return s.db
}

func (s *Store) migrate() error {
	schema := `
CREATE TABLE IF NOT EXISTS groups (
	group_id   INTEGER PRIMARY KEY,
	name       TEXT NOT NULL,
	type       TEXT NOT NULL DEFAULT '',
	member_count INTEGER NOT NULL DEFAULT 0,
	join_time  TEXT NOT NULL DEFAULT '',
	raw        TEXT NOT NULL DEFAULT '',
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS topics (
	topic_id   INTEGER PRIMARY KEY,
	group_id   INTEGER NOT NULL,
	topic_type TEXT NOT NULL DEFAULT '',  -- talk / q&a / task / solution
	scope      TEXT NOT NULL DEFAULT '',  -- all / digests
	created_at TEXT NOT NULL DEFAULT '',
	raw        TEXT NOT NULL DEFAULT '',
	fetched_at DATETIME DEFAULT CURRENT_TIMESTAMP,
	UNIQUE(topic_id)
);

CREATE INDEX IF NOT EXISTS idx_topics_group ON topics(group_id);
CREATE INDEX IF NOT EXISTS idx_topics_created ON topics(created_at);

CREATE TABLE IF NOT EXISTS comments (
	comment_id INTEGER PRIMARY KEY,
	topic_id   INTEGER NOT NULL,
	owner_name TEXT NOT NULL DEFAULT '',
	owner_id  INTEGER NOT NULL DEFAULT 0,
	likes_count INTEGER NOT NULL DEFAULT 0,
	raw        TEXT NOT NULL DEFAULT '',
	fetched_at DATETIME DEFAULT CURRENT_TIMESTAMP,
	FOREIGN KEY(topic_id) REFERENCES topics(topic_id)
);

CREATE INDEX IF NOT EXISTS idx_comments_topic ON comments(topic_id);

CREATE TABLE IF NOT EXISTS authors (
	author_id  INTEGER PRIMARY KEY,
	name       TEXT NOT NULL DEFAULT '',
	avatar_url TEXT NOT NULL DEFAULT '',
	raw        TEXT NOT NULL DEFAULT '',
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
`
	_, err := s.db.Exec(schema)
	return err
}

// --- Upsert helpers ---

func (s *Store) UpsertGroup(groupID int64, name, typ string, memberCount int, joinTime, raw string) error {
	_, err := s.db.Exec(`
		INSERT INTO groups (group_id, name, type, member_count, join_time, raw, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
		ON CONFLICT(group_id) DO UPDATE SET
			name=excluded.name, type=excluded.type, member_count=excluded.member_count,
			join_time=excluded.join_time, raw=excluded.raw, updated_at=CURRENT_TIMESTAMP`,
		groupID, name, typ, memberCount, joinTime, raw)
	return err
}

func (s *Store) UpsertTopic(topicID, groupID int64, topicType, scope, createdAt, raw string) error {
	_, err := s.db.Exec(`
		INSERT INTO topics (topic_id, group_id, topic_type, scope, created_at, raw)
		VALUES (?, ?, ?, ?, ?, ?)
		ON CONFLICT(topic_id) DO UPDATE SET
			topic_type=excluded.topic_type, scope=excluded.scope,
			created_at=excluded.created_at, raw=excluded.raw`,
		topicID, groupID, topicType, scope, createdAt, raw)
	return err
}

func (s *Store) UpsertComment(commentID, topicID int64, ownerName string, ownerID, likesCount int, raw string) error {
	_, err := s.db.Exec(`
		INSERT INTO comments (comment_id, topic_id, owner_name, owner_id, likes_count, raw)
		VALUES (?, ?, ?, ?, ?, ?)
		ON CONFLICT(comment_id) DO UPDATE SET
			owner_name=excluded.owner_name, owner_id=excluded.owner_id,
			likes_count=excluded.likes_count, raw=excluded.raw`,
		commentID, topicID, ownerName, ownerID, likesCount, raw)
	return err
}

func (s *Store) UpsertAuthor(authorID int64, name, avatarURL, raw string) error {
	_, err := s.db.Exec(`
		INSERT INTO authors (author_id, name, avatar_url, raw, updated_at)
		VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
		ON CONFLICT(author_id) DO UPDATE SET
			name=excluded.name, avatar_url=excluded.avatar_url,
			raw=excluded.raw, updated_at=CURRENT_TIMESTAMP`,
		authorID, name, avatarURL, raw)
	return err
}

// GetLatestTopicTime returns the most recent topic created_at for incremental sync.
func (s *Store) GetLatestTopicTime(groupID int64) (string, error) {
	var t string
	err := s.db.QueryRow(
		`SELECT created_at FROM topics WHERE group_id = ? ORDER BY created_at DESC LIMIT 1`, groupID).Scan(&t)
	if err == sql.ErrNoRows {
		return "", nil
	}
	return t, err
}

// Stats returns collection statistics.
func (s *Store) Stats() (groups, topics, comments int, err error) {
	s.db.QueryRow(`SELECT COUNT(*) FROM groups`).Scan(&groups)
	s.db.QueryRow(`SELECT COUNT(*) FROM topics`).Scan(&topics)
	s.db.QueryRow(`SELECT COUNT(*) FROM comments`).Scan(&comments)
	return
}
