from __future__ import annotations

from typing import Protocol

from app.connectors.models import ConnectorCommand, ConnectorHealth, ConnectorResult, VerificationRequest, VerificationResult


class ERPConnector(Protocol):
    name: str

    def health_check(self) -> ConnectorHealth:
        ...

    def execute(self, command: ConnectorCommand) -> ConnectorResult:
        ...

    def verify(self, request: VerificationRequest) -> VerificationResult:
        ...
