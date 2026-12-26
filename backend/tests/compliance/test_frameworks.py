"""An own framework: read from Excel cells or a CSV, mapped to library controls, never counted
as met when nothing maps."""

import asyncio
import io
import zipfile

from omnikrux.compliance import frameworks
from tests.compliance.test_isms import PERIOD

P = "/api/compliance/frameworks"
LIST = (
    "ref\ttitle\ttext\tcontrols\nC-1\tEncrypt backups\tAll of them\tGOV-1\nC-2\tTrain staff\t\t\n"
)


async def made(client, text=LIST, title="Customer contract"):
    return await client.post(P, json={"title": title, "text": text})


def test_a_german_excel_and_pasted_cells_with_line_breaks_are_read():
    german = 'ref;title;text;controls\r\nA1;Sicherheit für Größe;Zeile;5.1\r\nA2;Zweite;x;"A.5.2; CC1.3"\r\n'
    rows, problems = frameworks.parse(german)
    assert problems == [] and rows[0]["title"] == "Sicherheit für Größe"
    assert rows[0]["controls"] == ["GOV-1"] and "GOV-2" in rows[1]["controls"]
    pasted = 'ref\ttitle\ttext\nR1\t"Line one\nline two"\t"a ""quoted"" word"\nR2\tNext\t\n'
    rows, problems = frameworks.parse(pasted)
    assert problems == [] and rows[0]["title"] == "Line one\nline two" and rows[1]["ref"] == "R2"
    assert rows[0]["text"] == 'a "quoted" word'
    comma, _ = frameworks.parse('ref,title,controls\nX,"Has, comma","GOV-1, GOV-2"\n')
    assert comma[0]["title"] == "Has, comma" and comma[0]["controls"] == ["GOV-1", "GOV-2"]


def test_problems_name_the_row_and_the_reason():
    text = "ref;title;controls\nA;One;GOV-1\na;Two;\n;Three;\nB;;\nC;Four;XYZ-9\nD;Five;5.99\n"
    _, problems = frameworks.parse(text)
    said = {(p["row"], p["reason"].split(" ")[0]) for p in problems}
    assert (3, '"a"') in said  # the same reference again, on row 2
    assert any(p["row"] == 3 and "already on row 2" in p["reason"] for p in problems)
    assert any(p["row"] == 4 and "Ref is empty" in p["reason"] for p in problems)
    assert any(p["row"] == 5 and "Title is empty" in p["reason"] for p in problems)
    assert any(p["row"] == 6 and "XYZ-9" in p["reason"] for p in problems)
    assert any(p["row"] == 7 and "5.99" in p["reason"] for p in problems)
    assert frameworks.parse("ref;name\nA;B")[1][0]["row"] == 1  # a missing or unknown column
    assert frameworks.parse("")[1] and frameworks.parse("ref;title\n")[0] == []


def test_limits():
    assert frameworks.parse("ref;title\n" + "".join(f"R{n};T\n" for n in range(501)))[1]
    assert frameworks.parse("ref;title\n" + "".join(f"R{n};T\n" for n in range(500)))[1] == []
    assert frameworks.parse("ref;title\n" + "R" * 41 + ";T\n")[1]
    assert frameworks.parse("ref;title\nA;" + "T" * 301)[1]
    assert frameworks.parse("ref;title;text\nA;T;" + "x" * 4001)[1]
    assert frameworks.parse("ref;title\nA;" + "x" * 1_000_000)[1][0]["row"] == 0


async def test_nothing_is_saved_while_a_problem_remains(app_for):
    op = await app_for("operator")
    bad = "ref\ttitle\nA\tOne\nA\tTwo\n"
    preview = (await op.post(f"{P}/preview", json={"text": bad})).json()
    assert preview["problems"] and len(preview["rows"]) == 2
    assert (await made(op, bad)).status_code == 422
    assert (await op.get(P)).json() == []


async def test_a_formula_cell_is_kept_as_text_and_safe_in_the_export(comp, app_for):
    admin = await app_for("admin")
    text = "ref\ttitle\ttext\tcontrols\n=1+1\t@SUM(A1)\t-2\tGOV-1\n"
    fw = (await made(admin, text)).json()
    item = (await admin.get(f"{P}/{fw['id']}")).json()["items"][0]
    assert item["ref"] == "=1+1" and item["title"] == "@SUM(A1)"
    period = (
        await admin.post("/api/compliance/records/audit-period", json={"fields": PERIOD})
    ).json()["id"]
    answer = await admin.get(f"/api/compliance/export?period={period}")
    with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
        csv = z.read("own-frameworks/1.csv").decode()
        assert "'=1+1" in csv and "'@SUM(A1)" in csv and "'-2" in csv


async def test_two_people_mapping_at_once_get_the_changed_answer(app_for):
    admin = await app_for("admin")
    fw = (await made(admin)).json()
    item = (await admin.get(f"{P}/{fw['id']}")).json()["items"][1]
    path = f"{P}/{fw['id']}/items/{item['id']}"
    body = {"controls": ["GOV-2"], "version": item["version"]}
    first, second = await asyncio.gather(admin.put(path, json=body), admin.put(path, json=body))
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert (await admin.put(path, json={"controls": ["NOPE"]})).status_code == 422


async def test_removing_a_framework_keeps_controls_answers_and_evidence(app_for):
    admin = await app_for("admin")
    await admin.post(
        "/api/compliance/records/soa",
        json={"fields": {"title": "5.1", "applicable": "yes", "reason": "x"}},
    )
    await admin.post("/api/compliance/evidence", data={"controls": "GOV-1", "evidence_date": "2026-03-01"},
                     files={"file": ("a.txt", b"proof")})  # fmt: skip
    fw = (await made(admin)).json()
    assert (await admin.delete(f"{P}/{fw['id']}")).status_code == 204
    assert (await admin.get(P)).json() == []
    assert len((await admin.get("/api/compliance/records/soa")).json()) == 1
    assert len((await admin.get("/api/compliance/evidence")).json()) == 1
    assert (await admin.get("/api/compliance/controls")).json()["controls"]


async def test_rights_limits_and_the_audit_trail(comp, app_for):
    viewer, op, admin = await app_for("viewer"), await app_for("operator"), await app_for("admin")
    assert (await made(viewer)).status_code == 403
    fw = (await made(op)).json()
    assert fw["items"] == 2 and fw["mapped"] == 1  # one item maps to nothing
    assert (await viewer.get(P)).json()[0]["mapped"] == 1
    assert (await made(op)).status_code == 409  # the same title
    assert (await op.delete(f"{P}/{fw['id']}")).status_code == 403
    for n in range(9):
        assert (await made(op, title=f"F{n}")).status_code == 201
    assert (await made(op, title="one too many")).status_code == 409
    comp.hub.audit_down = True
    assert (await admin.delete(f"{P}/{fw['id']}")).status_code == 503
    assert len((await admin.get(P)).json()) == 10  # no audit, no change


def test_trailing_separators_blank_lines_and_extra_cells():
    text = "\n\nref;title;text;controls;\nA1;One;;ACC-1\n\nA2;Two;;ACC-1; ACC-2\n"
    _, problems = frameworks.parse(text)
    # leading and inner blank lines count as rows, as in the spreadsheet
    assert problems == [
        {
            "row": 6,
            "reason": "Has more cells than the header, put control lists with commas in quotes.",
        }
    ]


def test_an_unclosed_quote_is_refused_by_name_not_swallowed():
    rows, problems = frameworks.parse(
        'ref/title\nA = "strong passwords\nB = Two\nC = Three\n'.replace("/", ";").replace(
            " = ", ";"
        )
    )
    assert rows == [] and "quote is never closed" in problems[0]["reason"]


def test_controls_and_the_problem_list_are_capped():
    _, problems = frameworks.parse("ref;title;controls\nA;One;" + "ACC-1, " * 200 + "\n")
    assert problems == [{"row": 2, "reason": "Controls is over 1000 characters."}]
    bad = "ref;title\n" + "".join(f";x{n}\n" for n in range(300))
    _, problems = frameworks.parse(bad)
    assert len(problems) == 201 and problems[-1]["reason"] == "100 more problems are not shown."


async def test_an_iso_number_is_taken_in_the_item_editor_like_in_the_import(app_for):
    admin = await app_for("admin")
    fw = (await made(admin)).json()
    item = (await admin.get(f"{P}/{fw['id']}")).json()["items"][1]
    got = await admin.put(
        f"{P}/{fw['id']}/items/{item['id']}", json={"controls": ["5.1"], "version": item["version"]}
    )
    assert got.status_code == 200 and got.json()["controls"]
