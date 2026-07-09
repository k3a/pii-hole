from unittest.mock import patch

from piihole.cli import main


def test_serve_invokes_uvicorn(monkeypatch):
    monkeypatch.setenv("PIIHOLE_PORT", "9123")
    with patch("piihole.cli.uvicorn.run") as run, patch(
        "piihole.cli.create_app"
    ) as factory:
        main(["serve"])
    factory.assert_called_once()
    assert run.call_args.kwargs["port"] == 9123
    assert run.call_args.kwargs["host"] == "127.0.0.1"
