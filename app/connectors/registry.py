from __future__ import annotations

from app.connectors.base import ERPConnector


class ConnectorRegistry:
    def __init__(self) -> None:
        self._connectors: dict[str, ERPConnector] = {}

    def register(self, connector: ERPConnector) -> None:
        name = connector.name.strip()
        if not name:
            raise ValueError("Connector name is required")
        if name in self._connectors:
            raise ValueError(f"Connector already registered: {name}")
        self._connectors[name] = connector

    def get(self, connector_name: str) -> ERPConnector:
        try:
            return self._connectors[connector_name]
        except KeyError as exc:
            raise ValueError(f"Unknown connector: {connector_name}") from exc

    def list(self) -> list[str]:
        return sorted(self._connectors)
