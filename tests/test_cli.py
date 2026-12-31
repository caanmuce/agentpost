from __future__ import annotations

import json
import os

from typer.testing import CliRunner

from agentpost.cli import app

runner = CliRunner()


def test_cli_init_channel_import_validate_status_and_run_once(tmp_path, monkeypatch):
    data_dir = tmp_path / "ap_cli_data"
    monkeypatch.setenv("AGENTPOST_DATA_DIR", str(data_dir))
    monkeypatch.delenv("AGENTPOST_DATABASE_URL", raising=False)

    res_init = runner.invoke(app, ["init"])
    assert res_init.exit_code == 0, res_init.output
    assert (data_dir / "agentpost.db").is_file()

    res_add = runner.invoke(
        app,
        [
            "channel",
            "add",
            "--slug",
            "yt-cli",
            "--platform",
            "youtube",
            "--mode",
            "api",
            "--name",
            "CLI YouTube",
        ],
    )
    assert res_add.exit_code == 0, res_add.output

    res_list = runner.invoke(app, ["channel", "list"])
    assert res_list.exit_code == 0, res_list.output
    assert "yt-cli" in res_list.output

    video = tmp_path / "ep.mp4"
    video.write_bytes(b"mp4bytes")
    sched = tmp_path / "sched.json"
    sched.write_text(
        json.dumps(
            [
                {
                    "idempotency_key": "cli-ep-1",
                    "channel_slug": "yt-cli",
                    "content_type": "youtube_long",
                    "scheduled_at": "2027-03-01T16:00:00-05:00",
                    "timezone": "America/Bogota",
                    "title": "CLI Synthetic Video",
                    "description": "CLI desc",
                    "video_source": str(video),
                }
            ]
        ),
        encoding="utf-8",
    )

    res_dry = runner.invoke(app, ["import", str(sched), "--dry-run"])
    assert res_dry.exit_code == 0, res_dry.output
    assert "created=1" in res_dry.output

    res_commit = runner.invoke(app, ["import", str(sched), "--commit"])
    assert res_commit.exit_code == 0, res_commit.output

    res_val = runner.invoke(app, ["validate", "--all"])
    assert res_val.exit_code == 0, res_val.output

    res_status = runner.invoke(app, ["status"])
    assert res_status.exit_code == 0, res_status.output
    assert "yt-cli" in res_status.output
    assert "Synthetic" in res_status.output
    assert "Video" in res_status.output

    res_run = runner.invoke(app, ["run-once", "--dry-run"])
    assert res_run.exit_code == 0, res_run.output
    assert "succeeded=1" in res_run.output


def test_cli_tiktok_auth_reads_token_from_stdin_and_sets_0600(tmp_path, monkeypatch):
    data_dir = tmp_path / "ap_tt_auth"
    monkeypatch.setenv("AGENTPOST_DATA_DIR", str(data_dir))
    monkeypatch.delenv("AGENTPOST_DATABASE_URL", raising=False)

    assert runner.invoke(app, ["init"]).exit_code == 0
    assert (
        runner.invoke(
            app,
            [
                "channel",
                "add",
                "--slug",
                "tt-cli",
                "--platform",
                "tiktok",
                "--mode",
                "api",
                "--name",
                "CLI TikTok",
            ],
        ).exit_code
        == 0
    )

    res_auth = runner.invoke(
        app,
        ["channel", "auth", "tt-cli", "--token-stdin"],
        input="SYNTHETIC_SECRET_TOKEN\n",
    )
    assert res_auth.exit_code == 0, res_auth.output
    assert "SYNTHETIC_SECRET_TOKEN" not in res_auth.output

    cred_file = data_dir / "credentials" / "tt-cli.json"
    assert cred_file.is_file()
    stored = json.loads(cred_file.read_text(encoding="utf-8"))
    assert stored["access_token"] == "SYNTHETIC_SECRET_TOKEN"
    if os.name == "posix":
        assert (cred_file.stat().st_mode & 0o777) == 0o600
