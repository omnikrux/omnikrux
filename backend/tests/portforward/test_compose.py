from pathlib import Path

import yaml

from omnikrux.config import Settings, parse_port_range

COMPOSE = Path(__file__).resolve().parents[3] / "docker-compose.yml"


def test_compose_publishes_the_forward_range_on_loopback_only():
    service = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["kubernetes"]
    ports = parse_port_range(Settings().port_forward_ports)
    low, high = ports[0], ports[-1]
    assert f"127.0.0.1:{low}-{high}:{low}-{high}" in str(service["ports"]).replace(
        "${OMNIKRUX_PORT_FORWARD_PORTS:-30000-30019}", f"{low}-{high}"
    )
    assert all(str(p).startswith("127.0.0.1:") for p in service["ports"])
    # Bound inside the container so the published range reaches it.
    assert service["environment"]["OMNIKRUX_PORT_FORWARD_BIND"] == "0.0.0.0"


def test_compose_range_follows_the_setting():
    service = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["kubernetes"]
    var = "${OMNIKRUX_PORT_FORWARD_PORTS:-30000-30019}"
    assert f"127.0.0.1:{var}:{var}" in service["ports"]
    assert service["environment"]["OMNIKRUX_PORT_FORWARD_PORTS"] == var
