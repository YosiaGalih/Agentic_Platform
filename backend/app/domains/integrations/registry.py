"""Every service of somebody else this office works with, and how (docs/phase-9/DESIGN.md section 7).

The list is code, because a connection is code. A service is MANUAL when people do it and record it: nothing
here leaves the application. A real connection comes with its adapter, its ADR and its place to keep a token;
only then does its state stop being MANUAL. The state of the others is read from what runs: one nobody knows
is UNKNOWN, and one whose newest call got no answer is UNPROVEN, never CONNECTED. The database, the file
storage and the scanner are parts of the application wherever they run, so they are not here."""

from __future__ import annotations

from enum import StrEnum


class IntegrationKey(StrEnum):
    CLAUDE = "CLAUDE"
    LOGIN = "LOGIN"
    FACEBOOK = "FACEBOOK"
    INSTAGRAM = "INSTAGRAM"
    TIKTOK = "TIKTOK"
    ADOBE_STOCK = "ADOBE_STOCK"
    SHUTTERSTOCK = "SHUTTERSTOCK"
    SALES_CHANNELS = "SALES_CHANNELS"
    PAYMENTS = "PAYMENTS"
    MESSAGES = "MESSAGES"


class State(StrEnum):
    CONNECTED = "CONNECTED"
    UNPROVEN = "UNPROVEN"
    SIMULATED = "SIMULATED"
    MANUAL = "MANUAL"
    UNKNOWN = "UNKNOWN"
