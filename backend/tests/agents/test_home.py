"""The shell's files in the home: the take-over wipe and each program's MCP settings."""

import json
import os
import stat
import sys

import pytest

from omnikrux.agents.home import MCP_URL, Refused, connected, wipe_home, write_mcp

TOKEN = "omk_" + "t" * 40


def test_a_take_over_leaves_nothing_of_the_old_home(tmp_path):
    home = tmp_path / "home"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").write_text("not the person's")
    deep = home / ".config" / "locked" / "deeper"
    deep.mkdir(parents=True)
    (deep / "secret").write_text("x")
    (home / ".claude.json").write_text("{}")
    (home / "notes.txt").write_text("y")
    try:
        (home / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pass  # Windows without the right to make links
    os.chmod(deep / "secret", stat.S_IRUSR)
    os.chmod(deep, stat.S_IRUSR | stat.S_IXUSR)  # a folder the person made read-only
    os.chmod(home / ".config" / "locked", stat.S_IRUSR | stat.S_IXUSR)

    wipe_home(home)

    assert list(home.iterdir()) == []
    assert (outside / "kept").read_text() == "not the person's"  # links are not followed


def test_claude_code_gets_omnikrux_in_its_settings_and_keeps_the_rest(tmp_path):
    (tmp_path / ".claude.json").write_text(json.dumps({"theme": "dark", "mcpServers": {"x": {}}}))
    assert not connected(tmp_path, "claude-code")
    write_mcp(tmp_path, "claude-code", TOKEN)
    data = json.loads((tmp_path / ".claude.json").read_text())
    assert data["theme"] == "dark" and "x" in data["mcpServers"]
    assert data["mcpServers"]["omnikrux"] == {
        "type": "http",
        "url": MCP_URL,
        "headers": {"Authorization": f"Bearer {TOKEN}"},
    }
    assert connected(tmp_path, "claude-code")
    if sys.platform != "win32":
        assert stat.S_IMODE((tmp_path / ".claude.json").stat().st_mode) == 0o600


def test_codex_gets_one_omnikrux_section_and_keeps_the_rest(tmp_path):
    config = tmp_path / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(
        'model = "o4"\n[mcp_servers.omnikrux]\nurl = "old"\n'
        '[mcp_servers.omnikrux.env]\nA = "1"\n[mcp_servers.other]\nurl = "keep"\n'
    )
    write_mcp(tmp_path, "codex", TOKEN)
    write_mcp(tmp_path, "codex", TOKEN)
    text = config.read_text()
    assert 'model = "o4"' in text and 'url = "keep"' in text
    assert text.count("[mcp_servers.omnikrux]") == 1 and "old" not in text and "A = " not in text
    assert f'"Authorization" = "Bearer {TOKEN}"' in text and MCP_URL in text
    assert connected(tmp_path, "codex")
    if sys.platform != "win32":
        assert stat.S_IMODE(config.stat().st_mode) == 0o600


@pytest.mark.parametrize("token", ["short", "x" * 513, "a" * 20 + '"\n[evil]', "a" * 20 + " b"])
def test_a_token_that_could_break_the_settings_is_refused(tmp_path, token):
    for agent in ("claude-code", "codex"):
        with pytest.raises(Refused, match="bad_token"):
            write_mcp(tmp_path, agent, token)
    assert not (tmp_path / ".claude.json").exists() and not (tmp_path / ".codex").exists()


def test_settings_it_cannot_read_are_left_alone(tmp_path):
    (tmp_path / ".claude.json").write_text("{not json")
    with pytest.raises(Refused, match="unreadable_settings"):
        write_mcp(tmp_path, "claude-code", TOKEN)
    assert (tmp_path / ".claude.json").read_text() == "{not json"
    with pytest.raises(Refused, match="unknown_agent"):
        write_mcp(tmp_path, "vim", TOKEN)


@pytest.mark.skipif(sys.platform == "win32", reason="mode 000 and pipes need a POSIX system")
def test_folders_locked_at_any_depth_and_a_locked_home_still_go(tmp_path):
    home = tmp_path / "home"
    (home / "a" / "b").mkdir(parents=True)
    (home / "a" / "b" / "c").write_text("x")
    os.chmod(home / "a" / "b", 0)
    os.chmod(home, 0)

    wipe_home(home)

    assert list(home.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="mode 000 and pipes need a POSIX system")
def test_a_pipe_a_link_or_a_huge_file_as_settings_never_blocks_the_shell(tmp_path):
    os.mkfifo(tmp_path / ".claude.json")  # opening it plainly would wait for ever
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "config.toml").symlink_to("/dev/zero")
    assert not connected(tmp_path, "claude-code") and not connected(tmp_path, "codex")
    for agent in ("claude-code", "codex"):
        with pytest.raises(Refused, match="unreadable_settings"):
            write_mcp(tmp_path, agent, TOKEN)
    (tmp_path / ".codex" / "config.toml").unlink()
    (tmp_path / ".codex" / "config.toml").write_text("#" * (1024 * 1024 + 1))
    with pytest.raises(Refused, match="unreadable_settings"):
        write_mcp(tmp_path, "codex", TOKEN)


def test_the_instructions_are_written_between_markers_and_the_persons_text_survives(tmp_path):
    from omnikrux.agents.home import BEGIN, END, instructions_path, write_instructions

    path = instructions_path(tmp_path, "claude-code")
    path.parent.mkdir()
    mine = "# Mine\r\nkeep  this \xe9\n"
    path.write_bytes(mine.encode())
    assert write_instructions(tmp_path, "claude-code")
    first = path.read_bytes().decode()
    assert first.startswith(mine) and BEGIN in first and first.endswith(END + "\n")
    assert not write_instructions(tmp_path, "claude-code")  # a second start changes nothing
    path.write_bytes((first + "after me\n").replace("# Mine", "# Mine2").encode())
    assert write_instructions(tmp_path, "claude-code") is False  # already current
    again = path.read_bytes().decode()
    assert again.startswith("# Mine2\r\n") and again.endswith("after me\n")
    assert again.count(BEGIN) == 1


def test_a_link_or_damaged_markers_leave_the_instructions_alone(tmp_path):
    from omnikrux.agents.home import BEGIN, instructions_path, write_instructions

    if sys.platform == "win32":
        pytest.skip("links need a privilege here")
    secret = tmp_path / "secret"
    secret.write_text("x")
    path = instructions_path(tmp_path, "codex")
    path.parent.mkdir()
    path.symlink_to(secret)
    assert not write_instructions(tmp_path, "codex")
    assert secret.read_text() == "x" and path.is_symlink()
    path.unlink()
    path.write_text(f"{BEGIN}\nhalf")
    assert not write_instructions(tmp_path, "codex")
    assert path.read_text() == f"{BEGIN}\nhalf"


def test_the_text_names_only_tools_that_exist():
    import re

    from omnikrux.agents.home import INSTRUCTIONS
    from omnikrux.assistant.docs import READ_TOOL, SEARCH_TOOL

    names = set(re.findall(r"`([a-z_]+)`", INSTRUCTIONS)) - {"omnikrux"}
    assert names == {SEARCH_TOOL["name"], READ_TOOL["name"]}


def test_a_marker_quoted_in_a_sentence_is_not_a_marker(tmp_path):
    from omnikrux.agents.home import BEGIN, END, with_instructions

    mine = f"I saw `{BEGIN}` and `{END}` in a doc\n"
    assert with_instructions(mine) is None
    assert with_instructions(f"{BEGIN}\nold\n{END}\n".replace("\n", "\r\n")).count("old") == 0


def test_a_crlf_file_does_not_grow_a_blank_line_each_start(tmp_path):
    from omnikrux.agents.home import BEGIN, END, with_instructions

    first = with_instructions(f"mine\r\n{BEGIN}\r\nold\r\n{END}\r\nafter\r\n")
    assert first.startswith("mine\r\n") and first.endswith(f"{END}\nafter\r\n")
    assert with_instructions(first) == first


@pytest.mark.skipif(sys.platform == "win32", reason="links need privileges on Windows")
def test_the_instructions_never_write_through_a_link_at_the_temp_name(tmp_path):
    from omnikrux.agents.home import write_instructions

    (tmp_path / ".codex").mkdir()
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (tmp_path / ".codex" / ".AGENTS.md.omnikrux").symlink_to(victim)
    assert write_instructions(tmp_path, "codex")
    assert victim.read_text() == "keep"
    assert (tmp_path / ".codex" / "AGENTS.md").read_text().startswith("<!-- omnikrux:begin")


@pytest.mark.skipif(sys.platform == "win32", reason="hard links need privileges on Windows")
def test_a_hard_linked_instructions_file_is_left_alone(tmp_path):
    from omnikrux.agents.home import write_instructions

    (tmp_path / ".codex").mkdir()
    (tmp_path / "dot").write_text("mine")
    os.link(tmp_path / "dot", tmp_path / ".codex" / "AGENTS.md")
    assert not write_instructions(tmp_path, "codex")
    assert (tmp_path / "dot").read_text() == "mine"
