package collector

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	time "time"

	"github.com/chenhg5/quantaly/store"
)

const baseURL = "https://api.zsxq.com"

// Collector fetches data from zsxq API and persists to store.
type Collector struct {
	token  string
	client *http.Client
	store  *store.Store
}

func New(token string, s *store.Store) *Collector {
	return &Collector{
		token: token,
		client: &http.Client{
			Timeout: 15 * time.Second,
		},
		store: s,
	}
}

// ---------- generic API helpers ----------

func (c *Collector) apiGet(ctx context.Context, path string, params map[string]string) (json.RawMessage, error) {
	req, err := http.NewRequestWithContext(ctx, "GET", baseURL+path, nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Cookie", "zsxq_access_token="+c.token)
	req.Header.Set("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
	req.Header.Set("Origin", "https://wx.zsxq.com")
	req.Header.Set("Referer", "https://wx.zsxq.com/")

	q := req.URL.Query()
	for k, v := range params {
		q.Set(k, v)
	}
	req.URL.RawQuery = q.Encode()

	resp, err := c.client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("request %s: %w", path, err)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, fmt.Errorf("read body: %w", err)
	}

	if resp.StatusCode == http.StatusUnauthorized {
		return nil, fmt.Errorf("unauthorized: token expired or invalid (path=%s)", path)
	}
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("api error: status %d, body: %s", resp.StatusCode, string(body))
	}

	// unwrap {"resp_data": ...}
	var wrapper struct {
		RespData json.RawMessage `json:"resp_data"`
	}
	if err := json.Unmarshal(body, &wrapper); err != nil {
		return nil, fmt.Errorf("parse response: %w (body: %s)", err, string(body))
	}
	return wrapper.RespData, nil
}

// ---------- high-level collection ----------

// Group represents a zsxq group (planet).
type Group struct {
	GroupID     int64  `json:"group_id"`
	Name        string `json:"name"`
	Type        string `json:"type"`
	MemberCount int    `json:"member_count"`
	JoinTime    string `json:"join_time"`
	Raw         json.RawMessage
}

// CollectGroups fetches all joined groups.
func (c *Collector) CollectGroups(ctx context.Context) ([]Group, error) {
	data, err := c.apiGet(ctx, "/v2/groups", nil)
	if err != nil {
		return nil, err
	}

	var resp struct {
		Groups []json.RawMessage `json:"groups"`
	}
	if err := json.Unmarshal(data, &resp); err != nil {
		return nil, fmt.Errorf("parse groups: %w", err)
	}

	var groups []Group
	for _, rg := range resp.Groups {
		var g struct {
			GroupID    int64  `json:"group_id"`
			Name       string `json:"name"`
			Type       string `json:"type"`
			Statistics struct {
				Members struct {
					Count int `json:"count"`
				} `json:"members"`
			} `json:"statistics"`
			UserSpecific struct {
				JoinTime string `json:"join_time"`
			} `json:"user_specific"`
		}
		if err := json.Unmarshal(rg, &g); err != nil {
			slog.Warn("skip malformed group", "error", err)
			continue
		}

		if err := c.store.UpsertGroup(g.GroupID, g.Name, g.Type, g.Statistics.Members.Count, g.UserSpecific.JoinTime, string(rg)); err != nil {
			slog.Warn("upsert group", "id", g.GroupID, "error", err)
		}
		groups = append(groups, Group{
			GroupID:     g.GroupID,
			Name:        g.Name,
			Type:        g.Type,
			MemberCount: g.Statistics.Members.Count,
			JoinTime:    g.UserSpecific.JoinTime,
			Raw:         rg,
		})
	}
	slog.Info("collected groups", "count", len(groups))
	return groups, nil
}

// CollectTopics fetches all topics for a group with pagination.
// If sinceDays > 0, only fetches topics created within the last N days.
func (c *Collector) CollectTopics(ctx context.Context, groupID int64, scope string, sinceDays int) (int, error) {
	count := 0
	var endTime string

	// Calculate cutoff time for --days filter
	var cutoff string
	if sinceDays > 0 {
		cutoff = time.Now().AddDate(0, 0, -sinceDays).Format(time.RFC3339)
	}

	for {
		params := map[string]string{
			"scope": scope,
			"count": "20",
		}
		if endTime != "" {
			params["end_time"] = endTime
		}

		data, err := c.apiGet(ctx, fmt.Sprintf("/v2/groups/%d/topics", groupID), params)
		if err != nil {
			return count, fmt.Errorf("fetch topics page (end_time=%s): %w", endTime, err)
		}

		var resp struct {
			Topics []json.RawMessage `json:"topics"`
		}
		if err := json.Unmarshal(data, &resp); err != nil {
			return count, fmt.Errorf("parse topics: %w", err)
		}

		if len(resp.Topics) == 0 {
			break
		}

		for _, raw := range resp.Topics {
			var t struct {
				TopicID    int64  `json:"topic_id"`
				GroupID    int64  `json:"group_id"`   // top-level may be 0; fallback to group.group_id
				TopicType  string `json:"topic_type"` // talk, q&a, task, solution
				Scope      string `json:"scope"`
				CreateTime string `json:"create_time"`
				Group      struct {
					GroupID int64  `json:"group_id"`
					Name    string `json:"name"`
				} `json:"group"`
			}
			if err := json.Unmarshal(raw, &t); err != nil {
				slog.Warn("skip malformed topic", "error", err)
				continue
			}

			// Fallback: if top-level group_id is 0, use nested group.group_id
			realGroupID := t.GroupID
			if realGroupID == 0 {
				realGroupID = t.Group.GroupID
			}

			// Apply --days cutoff filter
			if cutoff != "" && t.CreateTime < cutoff {
				slog.Info("reached cutoff", "group", groupID, "cutoff", cutoff, "last_topic_time", t.CreateTime)
				return count, nil
			}

			if err := c.store.UpsertTopic(t.TopicID, realGroupID, t.TopicType, t.Scope, t.CreateTime, string(raw)); err != nil {
				slog.Warn("upsert topic", "id", t.TopicID, "error", err)
			}

			// extract and upsert author
			c.upsertAuthors(raw)

			count++
		}

		slog.Info("topics page", "group", groupID, "page_count", len(resp.Topics), "total", count)

		// Use last topic's create_time as end_time for next page
		var last struct {
			CreateTime string `json:"create_time"`
		}
		json.Unmarshal(resp.Topics[len(resp.Topics)-1], &last)
		if last.CreateTime == "" || last.CreateTime == endTime {
			break
		}
		endTime = last.CreateTime

		// rate limit: 1.5s between pages
		select {
		case <-ctx.Done():
			return count, ctx.Err()
		case <-time.After(1500 * time.Millisecond):
		}
	}

	slog.Info("collected topics", "group_id", groupID, "total", count)
	return count, nil
}

// CollectComments fetches comments for a single topic.
func (c *Collector) CollectComments(ctx context.Context, topicID int64) (int, error) {
	data, err := c.apiGet(ctx, fmt.Sprintf("/v1/topics/%d/comments", topicID), nil)
	if err != nil {
		return 0, err
	}

	var resp struct {
		Comments []json.RawMessage `json:"comments"`
	}
	if err := json.Unmarshal(data, &resp); err != nil {
		return 0, fmt.Errorf("parse comments: %w", err)
	}

	for _, raw := range resp.Comments {
		var cm struct {
			CommentID int64 `json:"comment_id"`
			Owner     struct {
				Name   string `json:"name"`
				UserID int64  `json:"user_id"`
			} `json:"owner"`
			LikesCount int `json:"likes_count"`
		}
		if err := json.Unmarshal(raw, &cm); err != nil {
			continue
		}

		if err := c.store.UpsertComment(cm.CommentID, topicID, cm.Owner.Name, int(cm.Owner.UserID), cm.LikesCount, string(raw)); err != nil {
			slog.Warn("upsert comment", "id", cm.CommentID, "error", err)
		}
	}

	return len(resp.Comments), nil
}

// CollectAllComments fetches comments for all stored topics missing comments.
func (c *Collector) CollectAllComments(ctx context.Context) (int, error) {
	// Get topic IDs that don't have comments yet
	rows, err := c.store.DB().Query(`
		SELECT t.topic_id FROM topics t
		LEFT JOIN comments c ON t.topic_id = c.topic_id
		GROUP BY t.topic_id
		HAVING COUNT(c.comment_id) = 0
		ORDER BY t.topic_id DESC`)
	if err != nil {
		return 0, err
	}
	defer rows.Close()

	total := 0
	for rows.Next() {
		var topicID int64
		if err := rows.Scan(&topicID); err != nil {
			continue
		}

		n, err := c.CollectComments(ctx, topicID)
		if err != nil {
			slog.Warn("collect comments", "topic_id", topicID, "error", err)
			continue
		}
		total += n

		select {
		case <-ctx.Done():
			return total, ctx.Err()
		case <-time.After(800 * time.Millisecond):
		}
	}
	slog.Info("collected comments", "total", total)
	return total, nil
}

// upsertAuthors extracts author info from a topic raw JSON and persists it.
func (c *Collector) upsertAuthors(raw json.RawMessage) {
	// Topics have "talk" or "question"/"answer" sub-objects with author info
	var t struct {
		Talk     json.RawMessage `json:"talk"`
		Question json.RawMessage `json:"question"`
		Answer   json.RawMessage `json:"answer"`
	}
	json.Unmarshal(raw, &t)

	for _, block := range []json.RawMessage{t.Talk, t.Question, t.Answer} {
		if len(block) == 0 {
			continue
		}
		var a struct {
			Author struct {
				UserID    int64  `json:"user_id"`
				Name      string `json:"name"`
				AvatarURL string `json:"avatar_url"`
			} `json:"author"`
		}
		if err := json.Unmarshal(block, &a); err != nil {
			continue
		}
		if a.Author.UserID > 0 {
			c.store.UpsertAuthor(a.Author.UserID, a.Author.Name, a.Author.AvatarURL, string(block))
		}
	}
}

// SearchTopics does a full-text search across topics.
func (c *Collector) SearchTopics(ctx context.Context, groupID int64, query string) ([]json.RawMessage, error) {
	// zsxq doesn't have a search API; we search in local DB.
	return nil, fmt.Errorf("not implemented: use local DB queries")
}

// PublishText publishes a text topic to a group.
func (c *Collector) PublishText(ctx context.Context, groupID int64, text string) error {
	payload := map[string]interface{}{
		"req_data": map[string]interface{}{
			"post": map[string]interface{}{
				"concern": map[string]string{
					"text": text,
				},
			},
		},
	}
	body, _ := json.Marshal(payload)

	req, err := http.NewRequestWithContext(ctx, "POST",
		fmt.Sprintf("%s/api/v2/groups/%d/topics", baseURL, groupID), bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Cookie", "zsxq_access_token="+c.token)

	resp, err := c.client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		b, _ := io.ReadAll(resp.Body)
		return fmt.Errorf("publish failed: %d %s", resp.StatusCode, string(b))
	}

	slog.Info("published topic", "group_id", groupID)
	return nil
}
