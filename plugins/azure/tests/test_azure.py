"""The Azure CLI's token."""

import shutil
import subprocess

import pytest

from gemma import SignInError
from gemma_azure import AzureCli, azure_user

TOKEN = AzureCli(tenant="contoso", scope="https://api.example/.default")


def azure_cli(monkeypatch: pytest.MonkeyPatch, code: int, stdout: str = "", stderr: str = "") -> None:
    monkeypatch.setattr(shutil, "which", lambda _: "az")
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], code, stdout, stderr))


def test_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    azure_cli(monkeypatch, 0, '{"accessToken": "abc"}')

    assert TOKEN() == "abc"


def test_who_is_signed_in(monkeypatch: pytest.MonkeyPatch) -> None:
    azure_cli(monkeypatch, 0, '{"user": {"name": "someone@example.com"}}')

    assert azure_user() == "someone@example.com"


def test_signed_out_says_how_to_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    azure_cli(monkeypatch, 1, stderr="Please run az login")

    with pytest.raises(SignInError, match="az login --tenant contoso"):
        TOKEN()


def test_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _: None)

    with pytest.raises(SignInError, match="not installed"):
        TOKEN()
