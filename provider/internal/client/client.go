// Package client is a thin client of the OmniKrux Cloud API, /api/infra/v1.
package client

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
)

const maxAnswer = 32 << 20

type Client struct {
	endpoint string
	token    string
	http     *http.Client
}

func New(endpoint, token string) *Client {
	return &Client{strings.TrimRight(endpoint, "/"), token, &http.Client{Timeout: 2 * time.Minute}}
}

// Error is an answer with detail {code, message}.
type Error struct {
	Status  int
	Code    string
	Message string
}

func (e *Error) Error() string { return fmt.Sprintf("%s (%s, HTTP %d)", e.Message, e.Code, e.Status) }

type Link struct {
	To   string `json:"to"`
	Kind string `json:"kind"`
}

type Definition struct {
	Key         string         `json:"key"`
	Type        string         `json:"type"`
	Provider    string         `json:"provider"`
	AccountID   string         `json:"account_id"`
	Region      string         `json:"region"`
	Core        map[string]any `json:"core"`
	Extras      map[string]any `json:"extras"`
	Links       []Link         `json:"links"`
	AdoptedFrom *string        `json:"adopted_from,omitempty"`
}

type Account struct {
	ID       string   `json:"id"`
	Provider string   `json:"provider"`
	Name     string   `json:"name"`
	State    string   `json:"state"`
	Regions  []string `json:"regions"`
}

type Environment struct {
	ID          string       `json:"id"`
	Service     string       `json:"service"`
	Name        string       `json:"name"`
	Region      *string      `json:"region"`
	Protected   bool         `json:"protected"`
	AccountIDs  []string     `json:"account_ids"`
	Status      string       `json:"status"`
	Definitions []Definition `json:"definitions"`
}

type Change struct {
	Key    string `json:"key"`
	Type   string `json:"type"`
	Action string `json:"action"`
}

type Plan struct {
	ID          string         `json:"id"`
	Status      string         `json:"status"`
	Changes     []Change       `json:"changes"`
	Destructive bool           `json:"destructive"`
	Error       map[string]any `json:"error"`
}

type Problem struct {
	Key     *string `json:"key"`
	Field   *string `json:"field"`
	Message string  `json:"message"`
}

func (c *Client) do(method, path string, in, out any) error {
	var body io.Reader
	if in != nil {
		raw, err := json.Marshal(in)
		if err != nil {
			return err
		}
		body = bytes.NewReader(raw)
	}
	req, err := http.NewRequest(method, c.endpoint+"/api/infra/v1"+path, body)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	if in != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	res, err := c.http.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(res.Body, maxAnswer+1))
	if err != nil {
		return err
	}
	if len(raw) > maxAnswer {
		return fmt.Errorf("the answer from %s is too large to be an OmniKrux answer", c.endpoint)
	}
	if res.StatusCode >= 300 {
		e := &Error{Status: res.StatusCode, Message: strings.TrimSpace(string(raw[:min(len(raw), 500)]))}
		var wrapped struct {
			Detail struct {
				Code    string `json:"code"`
				Message string `json:"message"`
			} `json:"detail"`
		}
		if json.Unmarshal(raw, &wrapped) == nil && wrapped.Detail.Code != "" {
			e.Code, e.Message = wrapped.Detail.Code, wrapped.Detail.Message
		}
		return e
	}
	if out == nil || len(raw) == 0 {
		return nil
	}
	return json.Unmarshal(raw, out)
}

func (c *Client) Accounts() (out []Account, err error) {
	return out, c.do("GET", "/accounts", nil, &out)
}

func (c *Client) Environments() (out []Environment, err error) {
	return out, c.do("GET", "/environments", nil, &out)
}

func (c *Client) Environment(id string) (out Environment, err error) {
	return out, c.do("GET", "/environments/"+url.PathEscape(id), nil, &out)
}

func (c *Client) CreateEnvironment(service, name, account string, region *string) (out Environment, err error) {
	body := map[string]any{"service": service, "name": name, "account_id": account, "region": region}
	return out, c.do("POST", "/environments", body, &out)
}

// SetProtected turns protection on, or off with the environment's name.
func (c *Client) SetProtected(id string, on bool, name string) error {
	return c.do("PATCH", "/environments/"+url.PathEscape(id),
		map[string]any{"protected": on, "confirm_name": name}, nil)
}

// PutDefinitions saves the draft and returns what OmniKrux says is wrong with it.
func (c *Client) PutDefinitions(id string, defs []Definition) ([]Problem, error) {
	var out struct {
		Problems []Problem `json:"problems"`
	}
	err := c.do("PUT", "/environments/"+url.PathEscape(id)+"/definitions",
		map[string]any{"definitions": defs}, &out)
	return out.Problems, err
}

func (c *Client) CreatePlan(id string) (out Plan, err error) {
	return out, c.do("POST", "/environments/"+url.PathEscape(id)+"/plans", nil, &out)
}

func (c *Client) Plan(id string) (out Plan, err error) {
	return out, c.do("GET", "/plans/"+url.PathEscape(id), nil, &out)
}

func (c *Client) Apply(id, confirmName string) (out Plan, err error) {
	return out, c.do("POST", "/plans/"+url.PathEscape(id)+"/apply",
		map[string]any{"confirm_name": confirmName}, &out)
}

func (c *Client) Cancel(id string) error {
	return c.do("POST", "/plans/"+url.PathEscape(id)+"/cancel", nil, nil)
}

func (c *Client) DeleteEnvironment(id, confirmName string) error {
	path := "/environments/" + url.PathEscape(id)
	if confirmName != "" {
		path += "?confirm_name=" + url.QueryEscape(confirmName)
	}
	return c.do("DELETE", path, nil, nil)
}
