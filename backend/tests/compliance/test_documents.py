from omnikrux.compliance import documents as d
from omnikrux.compliance import library


def test_templates_point_at_real_controls_and_are_complete():
    known = {c["id"] for c in library.as_json()["controls"]}
    for doc in (*d.POLICIES, *d.RECORDS):
        assert doc.controls and set(doc.controls) <= known, doc.id
    assert len({p.id for p in d.POLICIES}) == len(d.POLICIES) == 18
    for kind in d.RECORDS:
        names = [f.name for f in kind.fields]
        assert len(set(names)) == len(names) and "title" in names, kind.id
        for f in kind.fields:
            assert f.type in {"text", "long", "date", "choice", "person"}, (kind.id, f.name)
            assert bool(f.choices) == (f.type == "choice"), (kind.id, f.name)


def test_the_supplier_prefill_fits_its_kind():
    supplier = next(k for k in d.RECORDS if k.id == "supplier")
    assert {f.name for f in supplier.fields if f.required} <= set(d.SELF_SUPPLIER)


def test_wording_never_claims_a_certificate():
    text = " ".join([p.body for p in d.POLICIES] + [d.SYSTEM_DESCRIPTION]).lower()
    assert "certified" not in text and "compliant" not in text
    assert "—" not in text and " -- " not in text
