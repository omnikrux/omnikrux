"""The control library: every Annex A id and SOC 2 criterion once, every mapping real."""

import re

from omnikrux.compliance import library

ANNEX_A = (
    [f"5.{n}" for n in range(1, 38)]
    + [f"6.{n}" for n in range(1, 9)]
    + [f"7.{n}" for n in range(1, 15)]
    + [f"8.{n}" for n in range(1, 35)]
)
SOC2 = (
    [f"CC1.{n}" for n in range(1, 6)]
    + [f"CC2.{n}" for n in range(1, 4)]
    + [f"CC3.{n}" for n in range(1, 5)]
    + ["CC4.1", "CC4.2", "CC5.1", "CC5.2", "CC5.3"]
    + [f"CC6.{n}" for n in range(1, 9)]
    + [f"CC7.{n}" for n in range(1, 6)]
    + ["CC8.1", "CC9.1", "CC9.2", "A1.1", "A1.2", "A1.3", "C1.1", "C1.2"]
    + [f"PI1.{n}" for n in range(1, 6)]
    + ["P1.1", "P2.1", "P3.1", "P3.2", "P4.1", "P4.2", "P4.3", "P5.1", "P5.2"]
    + [f"P6.{n}" for n in range(1, 8)]
    + ["P7.1", "P8.1"]
)


def test_the_93_annex_a_ids_once_each():
    assert len(ANNEX_A) == 93
    assert list(library.ISO) == ANNEX_A


def test_every_soc2_criterion_of_the_five_categories():
    assert list(library.SOC2) == SOC2
    assert {c for c, _ in library.SOC2.values()} == set(library.SOC2_CATEGORIES)


def test_every_control_maps_and_every_mapped_id_exists():
    ids = [c.id for c in library.CONTROLS]
    assert len(ids) == len(set(ids))
    for control in library.CONTROLS:
        assert control.iso or control.soc2, control.id
        assert set(control.iso) <= set(library.ISO), control.id
        assert set(control.soc2) <= set(library.SOC2), control.id
        assert control.area in library.AREAS, control.id
        assert re.fullmatch(r"[A-Z]{3}-\d+", control.id)


def test_every_framework_id_is_covered_by_a_control():
    iso = {i for c in library.CONTROLS for i in c.iso}
    soc2 = {i for c in library.CONTROLS for i in c.soc2}
    assert set(library.ISO) - iso == set()
    assert set(library.SOC2) - soc2 == set()


def test_wording_is_short_and_plain():
    texts = [*library.ISO.values(), *(t for _, t in library.SOC2.values())]
    texts += [t for c in library.CONTROLS for t in (c.title, c.guidance)]
    for text in texts:
        assert text and "\u2014" not in text and " -- " not in text, text
    assert all(len(t) <= 60 for t in library.ISO.values())


async def test_the_controls_api_answers_viewers_and_auditors(app_for):
    for role in ("viewer", "auditor"):
        client = await app_for(role)
        body = (await client.get("/api/compliance/controls")).json()
        assert len(body["frameworks"]["iso27001"]["items"]) == 93
        assert body["frameworks"]["soc2"]["items"]["CC6.1"]["category"] == "security"
        first = body["controls"][0]
        assert set(first) == {"id", "area", "title", "guidance", "iso", "soc2"}
