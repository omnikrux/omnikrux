package provider

import (
	"testing"

	"github.com/hashicorp/terraform-plugin-framework/types"
)

func TestJSONOfKeepsFormattingAndNullsEmpty(t *testing.T) {
	was := types.StringValue(`{ "size": "s" }`)
	if got := jsonOf(was, map[string]any{"size": "s"}); got != was {
		t.Fatalf("formatting only must keep the configured text, got %v", got)
	}
	if got := jsonOf(types.StringNull(), map[string]any{}); !got.IsNull() {
		t.Fatalf("empty must be null, got %v", got)
	}
	if got := jsonOf(was, map[string]any{"size": "m"}); got.ValueString() != `{"size":"m"}` {
		t.Fatalf("a real change must show the server's value, got %v", got)
	}
}

func TestRemovedNamesOnlyTheDroppedKeys(t *testing.T) {
	a, b := defModel{Key: types.StringValue("a")}, defModel{Key: types.StringValue("b")}
	got := removed([]defModel{a, b}, []defModel{b})
	if len(got) != 1 || !got["a"] {
		t.Fatalf("got %v", got)
	}
}
