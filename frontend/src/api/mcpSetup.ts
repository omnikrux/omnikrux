export type Client = "claude-code" | "codex" | "vscode" | "other";

/** The setup for one client with the address and token filled in, and the one line on where it goes. */
export function setup(client: Client, url: string, token: string): { where: string; text: string } {
  switch (client) {
    case "claude-code": return { where: "Run this in a terminal on the computer where you use Claude Code.", text: `claude mcp add --scope user --transport http omnikrux ${url} --header "Authorization: Bearer ${token}"` };
    case "codex": return { where: "Add the entry to ~/.codex/config.toml, and set the variable in the shell that starts Codex.", text: `[mcp_servers.omnikrux]\nurl = "${url}"\nbearer_token_env_var = "OMNIKRUX_TOKEN"\n\n# in your shell:\nexport OMNIKRUX_TOKEN=${token}` };
    case "vscode": return { where: "Save this as .vscode/mcp.json in your project, then start the server in Copilot agent mode.", text: JSON.stringify({ servers: { omnikrux: { type: "http", url, headers: { Authorization: `Bearer ${token}` } } } }, null, 2) };
    default: return { where: "Any MCP client that speaks streamable HTTP takes the address and this header.", text: `${url}\nAuthorization: Bearer ${token}` };
  }
}
