package main

import (
	"context"
	"flag"
	"log"

	"github.com/hashicorp/terraform-plugin-framework/providerserver"
	"github.com/omnikrux/terraform-provider-omnikrux/internal/provider"
)

func main() {
	debug := flag.Bool("debug", false, "serve for a debugger")
	flag.Parse()
	err := providerserver.Serve(context.Background(), provider.New, providerserver.ServeOpts{
		Address: "registry.terraform.io/omnikrux/omnikrux",
		Debug:   *debug,
	})
	if err != nil {
		log.Fatal(err)
	}
}
