from pathlib import Path


def test_a_commit_names_the_person_and_keeps_omnikrux_as_committer(tmp_path: Path):
    from omnikrux.infra.engine.git import author_of, git_env

    assert author_of("ana@example.com") == "ana"
    assert author_of("Ana Pop") == "Ana Pop"
    assert author_of("local") == author_of(None) == author_of("omnikrux") == "OmniKrux"
    env = git_env(tmp_path, None, "https", "ana@example.com")
    assert env["GIT_AUTHOR_NAME"] == "ana" and env["GIT_COMMITTER_NAME"] == "OmniKrux"
