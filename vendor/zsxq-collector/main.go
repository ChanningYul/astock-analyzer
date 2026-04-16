package main

import (
	"context"
	"flag"
	"fmt"
	"log/slog"
	"os"
	"os/signal"
	"strconv"
	"syscall"

	"github.com/chenhg5/quantaly/collector"
	"github.com/chenhg5/quantaly/config"
	"github.com/chenhg5/quantaly/store"
)

func main() {
	slog.SetDefault(slog.New(slog.NewTextHandler(os.Stderr, &slog.HandlerOptions{Level: slog.LevelInfo})))

	cfg := config.New()

	fs := flag.NewFlagSet("quantaly", flag.ExitOnError)
	tokenFlag := fs.String("token", "", "zsxq_access_token (overrides ZSXQ_TOKEN env)")
	dbFlag := fs.String("db", "", "SQLite database path")
	fs.Parse(os.Args[1:])

	if *tokenFlag != "" {
		cfg.Token = *tokenFlag
	}
	if *dbFlag != "" {
		cfg.DBPath = *dbFlag
	}

	if len(fs.Args()) == 0 {
		printUsage()
		return
	}

	cmd := fs.Arg(0)
	args := fs.Args()[1:]

	if err := cfg.EnsureDirs(); err != nil {
		slog.Error("create data dir", "error", err)
		os.Exit(1)
	}

	s, err := store.New(cfg.DBPath)
	if err != nil {
		slog.Error("open database", "error", err)
		os.Exit(1)
	}
	defer s.Close()

	ctx, cancel := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer cancel()

	c := collector.New(cfg.Token, s)

	switch cmd {
	case "groups":
		cmdGroups(ctx, c)
	case "collect":
		cmdCollect(ctx, c, args)
	case "comments":
		cmdComments(ctx, c)
	case "stats":
		cmdStats(s)
	default:
		fmt.Printf("unknown command: %s\n", cmd)
		printUsage()
	}
}

func printUsage() {
	fmt.Println(`quantaly - 知识星球数据采集器

Usage:
  quantaly [flags] <command> [args]

Commands:
  groups                  List all joined groups
  collect [group_id]      Collect topics for a group (all groups if omitted)
                          Optional: --scope digests|all (default: all)
                          Optional: --days N  (only topics in last N days)
  comments                Collect comments for all topics
  stats                   Show collection statistics

Flags:
  -token string   zsxq_access_token (overrides ZSXQ_TOKEN env)
  -db string      SQLite database path (default: ~/.quantaly/quantaly.db)

Environment:
  ZSXQ_TOKEN       Required: your zsxq_access_token`)
}

func cmdGroups(ctx context.Context, c *collector.Collector) {
	groups, err := c.CollectGroups(ctx)
	if err != nil {
		slog.Error("collect groups", "error", err)
		os.Exit(1)
	}
	fmt.Printf("\n%-8s %-30s %-8s %s\n", "ID", "Name", "Type", "Members")
	fmt.Println(stringRepeat("-", 70))
	for _, g := range groups {
		fmt.Printf("%-8d %-30s %-8s %d\n", g.GroupID, g.Name, g.Type, g.MemberCount)
	}
	fmt.Printf("\nTotal: %d groups\n", len(groups))
}

func cmdCollect(ctx context.Context, c *collector.Collector, args []string) {
	scope := "all"
	sinceDays := 0 // 0 = no cutoff

	// parse flags from args
	filtered := make([]string, 0, len(args))
	for i := 0; i < len(args); i++ {
		if args[i] == "--scope" && i+1 < len(args) {
			scope = args[i+1]
			i++
			continue
		}
		if args[i] == "--days" && i+1 < len(args) {
			sinceDays, _ = strconv.Atoi(args[i+1])
			i++
			continue
		}
		filtered = append(filtered, args[i])
	}
	args = filtered

	if len(args) > 0 && args[0] != "" {
		groupID, err := strconv.ParseInt(args[0], 10, 64)
		if err != nil {
			fmt.Printf("invalid group_id: %s\n", args[0])
			os.Exit(1)
		}
		n, err := c.CollectTopics(ctx, groupID, scope, sinceDays)
		if err != nil {
			slog.Error("collect topics", "group_id", groupID, "error", err)
			os.Exit(1)
		}
		fmt.Printf("Collected %d topics for group %d\n", n, groupID)
		return
	}

	// collect for all groups
	groups, err := c.CollectGroups(ctx)
	if err != nil {
		slog.Error("collect groups", "error", err)
		os.Exit(1)
	}

	total := 0
	for _, g := range groups {
		n, err := c.CollectTopics(ctx, g.GroupID, scope, sinceDays)
		if err != nil {
			slog.Error("collect topics", "group", g.Name, "error", err)
			continue
		}
		fmt.Printf("[%s] %d topics\n", g.Name, n)
		total += n
	}
	fmt.Printf("\nTotal: %d topics across %d groups\n", total, len(groups))
}

func cmdComments(ctx context.Context, c *collector.Collector) {
	n, err := c.CollectAllComments(ctx)
	if err != nil {
		slog.Error("collect comments", "error", err)
		os.Exit(1)
	}
	fmt.Printf("Collected %d comments\n", n)
}

func cmdStats(s *store.Store) {
	groups, topics, comments, err := s.Stats()
	if err != nil {
		slog.Error("get stats", "error", err)
		os.Exit(1)
	}
	fmt.Printf(`Collection Statistics
─────────────────────
Groups:   %d
Topics:   %d
Comments: %d
`, groups, topics, comments)
}

func stringRepeat(s string, n int) string {
	out := make([]byte, len(s)*n)
	for i := range out {
		out[i] = s[i%len(s)]
	}
	return string(out)
}
