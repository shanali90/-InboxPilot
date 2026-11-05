from scripts.secret_scan import scan


def test_tracked_files_have_no_likely_secrets() -> None:
    assert scan() == []
