from pathlib import Path

import yaml

from omnikrux.config import Settings, parse_port_range

COMPOSE = Path(__file__).resolve().parents[3] / "docker-compose.yml"
HOST = "${OMNIKRUX_PORT_FORWARD_HOST:-127.0.0.2}"


def test_compose_publishes_the_forward_range_on_loopback_only():
    service = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["kubernetes"]
    ports = parse_port_range(Settings().port_forward_ports)
    low, high = ports[0], ports[-1]
    # 127.0.0.2: Docker Desktop's gateway reaches only the host's 127.0.0.1 (S-17).
    assert f"127.0.0.2:{low}-{high}:{low}-{high}" in str(service["ports"]).replace(
        "${OMNIKRUX_PORT_FORWARD_PORTS:-30000-30019}", f"{low}-{high}"
    ).replace(HOST, "127.0.0.2")
    assert all(str(p).startswith(f"{HOST}:") for p in service["ports"])
    # Bound inside the container so the published range reaches it, and shown where it is published.
    assert service["environment"]["OMNIKRUX_PORT_FORWARD_BIND"] == "0.0.0.0"
    assert service["environment"]["OMNIKRUX_PORT_FORWARD_HOST"] == HOST


def test_compose_range_follows_the_setting():
    service = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["kubernetes"]
    var = "${OMNIKRUX_PORT_FORWARD_PORTS:-30000-30019}"
    assert f"{HOST}:{var}:{var}" in service["ports"]
    assert service["environment"]["OMNIKRUX_PORT_FORWARD_PORTS"] == var
