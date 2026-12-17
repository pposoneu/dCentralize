"""КЕП: розбір підписів CAdES (разом/окремо), PAdES, ASiC-E; прив'язка до документа; геш виданої заяви."""
import base64
import hashlib

import kepfix

PDF = b"%PDF-1.7\n% test document Olena PETRENKO\n"


def _sig():
    return kepfix.make_cert()


def test_cades_attached_and_detached():
    from corp import kep
    cert, key = _sig()
    r = kep.inspect("заява.pdf.p7s", kepfix.cms(PDF, cert, key))
    assert r["signed"] and r["format"].startswith("CAdES (підпис і дані")
    s = r["signers"][0]
    assert s["name"] == "Петренко Олена Іванівна" and s["tax_id_tail"] == "7890" and s["binding"] == "ok"
    assert r["document"] == PDF
    sig = kepfix.cms(PDF, cert, key, detached=True)
    r = kep.inspect("заява.p7s", sig, others={"заява.pdf": PDF})
    assert r["signers"][0]["binding"] == "ok" and r["document_name"] == "заява.pdf"
    assert kep.inspect("заява.p7s", sig, issued=[{"sha256": hashlib.sha256(PDF).hexdigest()}])["signers"][0]["binding"] == "issued"
    assert kep.inspect("заява.p7s", sig)["signers"][0]["binding"] == "unknown"


def test_pades_tamper_and_appended():
    from corp import kep
    cert, key = _sig()
    spdf = kepfix.pades(PDF, cert, key)
    r = kep.inspect("заява.pdf", spdf)
    assert r["signed"] and r["signers"][0]["binding"] == "ok" and not r["problems"] and not r["notes"]
    assert kep.inspect("заява.pdf", spdf.replace(b"Olena PETRENKO", b"Olena PETRENKA"))["signers"][0]["binding"] == "mismatch"
    r = kep.inspect("заява.pdf", spdf + b"\n2 0 obj << >> endobj\n%%EOF\n")
    assert r["signers"][0]["binding"] == "ok" and r["notes"]


def test_asice_and_unsigned():
    from corp import kep
    cert, key = _sig()
    r = kep.inspect("заява.asice", kepfix.asice("заява.pdf", PDF, cert, key))
    assert r["signed"] and r["signers"][0]["binding"] == "ok" and r["document_name"] == "заява.pdf"
    assert kep.inspect("заява.pdf", PDF)["problems"] == ["PDF без вбудованого електронного підпису"]
    assert "фото або скан" in kep.inspect("фото.jpg", b"\xff\xd8\xff\xe0" + b"0" * 50)["problems"][0]
    assert not kep.inspect("x.p7s", b"garbage")["signed"]
    pem = b"-----BEGIN PKCS7-----\n" + base64.encodebytes(kepfix.cms(PDF, cert, key)) + b"-----END PKCS7-----\n"
    assert kep.inspect("s.p7s", pem)["signed"]


def test_pades_levels_and_archive_timestamp():
    from corp import kep
    cert, key = _sig()
    for lvl in ("B-B", "B-T", "B-LT", "B-LTA"):
        doc = kepfix.pades_lta(PDF, cert, key, level=lvl)
        r = kep.inspect("заява.pdf", doc)
        assert r["pades"]["level"] == lvl and r["signers"][0]["binding"] == "ok" and kep.based_on(doc, PDF), lvl
        assert [s["name"] for s in r["signers"]] == ["Петренко Олена Іванівна"]      # позначка часу — не підписувач
    r = kep.inspect("заява.pdf", doc)
    assert r["format"].startswith("PAdES-B-LTA") and r["pades"]["archive_ts"] and r["pades"]["signature_ts"]
    bad = doc.replace(b"Olena PETRENKO", b"Olena PETRENKA")
    r = kep.inspect("заява.pdf", bad)
    assert r["signers"][0]["binding"] == "mismatch" and r["pades"]["level"] != "B-LTA"
    assert not kep.based_on(doc, b"%PDF-1.7 other")
    r = kep.inspect("заява.pdf", doc + b"\n99 0 obj << >> endobj\n%%EOF\n")
    assert r["pades"]["level"] == "B-LTA" and r["notes"]
