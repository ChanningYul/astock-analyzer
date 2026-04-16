package config

import (
	"os"
	"path/filepath"
)

type Config struct {
	Token   string // zsxq_access_token
	DBPath  string // SQLite database path
	DataDir string // data directory for files/images
}

func New() *Config {
	home, _ := os.UserHomeDir()
	dataDir := filepath.Join(home, ".quantaly")

	return &Config{
		Token:   os.Getenv("ZSXQ_TOKEN"),
		DBPath:  filepath.Join(dataDir, "quantaly.db"),
		DataDir: dataDir,
	}
}

func (c *Config) EnsureDirs() error {
	return os.MkdirAll(c.DataDir, 0o755)
}
