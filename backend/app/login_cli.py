"""The login server of the server package from the terminal (docs/runbooks/PRODUCTION.md).

``login-init`` sets it up at every start; ``login-add`` and ``login-reset`` make or reopen one account and
show its temporary password once. Only these commands hold the login server's administration secret. They
do not touch the application's database: an account opens nothing until the Owner has invited the same
address.
"""

from __future__ import annotations

import argparse
import ssl
from typing import Any

import httpx
from pydantic import ValidationError

from app.api.v1.schemas import UserInvite
from app.core.config import ConfigurationError, load_login_admin_settings
from app.infrastructure.login_admin import LoginAdmin, LoginAdminError

COMMANDS = ("login-init", "login-add", "login-reset")


def add_arguments(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    sub.add_parser("login-init", help="set up the login server (its administration secret)")
    add = sub.add_parser("login-add", help="make an account on the login server; shows a temporary password")
    add.add_argument("--email", required=True)
    add.add_argument("--display-name", required=True)
    again = sub.add_parser("login-reset", help="a new temporary password, and the code is set up again")
    again.add_argument("--email", required=True)


def run(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    try:
        return 0, {"command": args.command, "ok": True} | _run(args)
    except ConfigurationError as exc:
        why: dict[str, Any] = {"problems": exc.problems}
    except ValidationError as exc:  # names the fields only: pydantic messages may quote the input
        fields = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
        why = {"reason": "invalid input", "fields": fields}
    except LoginAdminError as exc:
        why = {"reason": str(exc)}
    except Exception as exc:  # noqa: BLE001 - e.g. a missing secret file; the message may quote input
        why = {"reason": type(exc).__name__}
    return 1, {"command": args.command, "ok": False} | why


def _run(args: argparse.Namespace) -> dict[str, Any]:
    settings = load_login_admin_settings().ensure_valid()
    trust: ssl.SSLContext | bool = True
    if settings.login_admin_ca_file:
        trust = ssl.create_default_context(cafile=settings.login_admin_ca_file)
    # No proxy: the login server is a neighbour on the package's own network.
    with httpx.Client(verify=trust, trust_env=False) as http:
        admin = LoginAdmin(
            http,
            url=settings.login_admin_url,
            client_id=settings.login_admin_client_id,
            secret=settings.login_admin_secret.get_secret_value(),
            realm=settings.realm,
        )
        if args.command == "login-init":
            return {
                "realm": admin.provision(
                    client_id=settings.oidc_client_id,
                    client_secret=settings.oidc_client_secret.get_secret_value(),
                    redirect_uri=settings.oidc_redirect_uri,
                    app_url=settings.app_base_url,
                )
            }
        # The address and the name as an invitation reads them, so the two are the same.
        name = args.display_name if args.command == "login-add" else "-"
        person = UserInvite.model_validate({"email": args.email, "display_name": name})
        email = person.email.lower()  # as the login server keeps it
        password = (
            admin.add_person(email=email, name=person.display_name)
            if args.command == "login-add"
            else admin.reset_person(email)
        )
        return {"email": email, "temporary_password": password}
