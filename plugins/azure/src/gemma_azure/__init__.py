"""Microsoft Entra sign-in for Gemma, through the Azure CLI."""

import json
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from gemma import SignInError


@dataclass(frozen=True, slots=True, kw_only=True)
class AzureCli:
    """A Microsoft Entra token for whoever is signed in to the Azure CLI."""

    tenant: str
    scope: str

    def __call__(self) -> str:
        """Return an access token."""
        arguments = ("account", "get-access-token", "--tenant", self.tenant, "--scope", self.scope)
        return str(_azure_cli(*arguments, sign_in=f"az login --tenant {self.tenant}")["accessToken"])


def azure_user() -> str:
    """Return the name of whoever is signed in to the Azure CLI."""
    return str(_azure_cli("account", "show", sign_in="az login")["user"]["name"])


def _azure_cli(*arguments: str, sign_in: str) -> dict[str, Any]:
    executable = shutil.which("az")
    if executable is None:
        message = "The Azure CLI (az) is not installed."
        raise SignInError(message)
    answer = subprocess.run(  # noqa: S603 - The arguments come from the plugin, and no shell reads them
        [executable, *arguments, "--output", "json"], check=False, capture_output=True, text=True
    )
    if answer.returncode:
        message = f"{answer.stderr.strip()}\nSign in with: {sign_in}"
        raise SignInError(message)
    found: dict[str, Any] = json.loads(answer.stdout)
    return found
