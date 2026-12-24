package provider

import (
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/omnikrux/terraform-provider-omnikrux/internal/client"
)

// pollEvery is how often a plan is read while it runs; a test shortens it.
var pollEvery = 2 * time.Second

// waitLimit covers a plan, or an apply with the 10 minute delete wait.
var waitLimit = 30 * time.Minute

func retryable(err error) bool {
	var e *client.Error
	return !errors.As(err, &e) || e.Status >= 500
}

func wait(c *client.Client, id string, done func(string) bool) (client.Plan, error) {
	failed := 0
	for end := time.Now().Add(waitLimit); time.Now().Before(end); time.Sleep(pollEvery) {
		plan, err := c.Plan(id)
		if err != nil {
			// a blip must not abandon an apply that keeps running on the server
			if failed++; failed > 5 || !retryable(err) {
				return plan, err
			}
			continue
		}
		failed = 0
		if done(plan.Status) {
			return plan, nil
		}
	}
	return client.Plan{}, fmt.Errorf("OmniKrux plan %s did not finish in %s; an apply may still be running, check OmniKrux", id, waitLimit)
}

func reason(plan client.Plan) string {
	if m, ok := plan.Error["message"].(string); ok {
		return m
	}
	return "see the plan's History in OmniKrux"
}

// converge makes OmniKrux's environment hold exactly defs: save the draft, ask for a plan,
// refuse it if it deletes or replaces anything but `expected` (the keys Terraform showed as
// removed), then apply exactly that plan and wait for the result.
func converge(c *client.Client, id, name string, protected bool, defs []client.Definition, expected map[string]bool) error {
	problems, err := c.PutDefinitions(id, defs)
	if err != nil {
		return err
	}
	if len(problems) > 0 {
		var lines []string
		for _, p := range problems {
			lines = append(lines, p.Message)
		}
		return fmt.Errorf("OmniKrux refuses the definitions: %s", strings.Join(lines, "; "))
	}
	plan, err := c.CreatePlan(id)
	if err != nil {
		return err
	}
	if plan, err = wait(c, plan.ID, func(s string) bool { return s != "planning" }); err != nil {
		return err
	}
	if plan.Status != "ready" {
		return fmt.Errorf("OmniKrux could not plan (%s): %s", plan.Status, reason(plan))
	}
	var unseen []string
	changed, listed := false, false
	for _, ch := range plan.Changes {
		changed = changed || ch.Action != "none"
		if ch.Action == "delete" || ch.Action == "replace" {
			listed = true
			if !expected[ch.Key] {
				unseen = append(unseen, ch.Action+" "+ch.Key)
			}
		}
	}
	if plan.Destructive && !listed { // a delete the plan's changes do not name
		unseen = []string{"delete something no definition names"}
	}
	if len(unseen) > 0 {
		_ = c.Cancel(plan.ID)
		return fmt.Errorf("OmniKrux's plan would %s, which terraform plan did not show. Nothing was applied; the new definitions stay saved as a draft in OmniKrux. Check the plan there, or give a replaced resource a new key", strings.Join(unseen, ", "))
	}
	if !changed {
		_ = c.Cancel(plan.ID) // nothing to do; a plan that already ended is no failure
		return nil
	}
	confirm := ""
	if protected {
		confirm = name
	}
	if plan, err = c.Apply(plan.ID, confirm); err != nil {
		return err
	}
	if plan, err = wait(c, plan.ID, func(s string) bool { return s == "applied" || s == "failed" || s == "cancelled" }); err != nil {
		return err
	}
	if plan.Status != "applied" {
		return fmt.Errorf("OmniKrux apply %s: %s", plan.Status, reason(plan))
	}
	return nil
}
