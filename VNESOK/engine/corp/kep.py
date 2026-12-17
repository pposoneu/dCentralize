"""Копія SPILKA/engine/corp/kep.py (тримати однаковими). Перевірка наявності кваліфікованого електронного підпису (КЕП) у файлі, який надіслав заявник.

Що перевіряється (без зовнішніх сервісів і без пропрієтарних бібліотек):
  * формат: CAdES (.p7s/.p7m, підпис і дані разом або окремо), PAdES (підписаний PDF), ASiC-E/ASiC-S (.asice/.asics,
    усередині CAdES або XAdES);
  * підписувач — із сертифіката в підписі: ПІБ (CN, прізвище, ім'я), РНОКПП (лише останні 4 цифри), видавець (КНЕДП),
    строк дії сертифіката, час підписання;
  * прив'язка підпису до документа: геш документа (SHA-2 або ДСТУ 7564 «Купина-256») має збігатися з тим, що
    підписано (атрибут messageDigest / посилання XAdES). Для підпису окремим файлом документ береться з інших файлів
    заявника або з гешу заяви, яку видав бот.

Рівні PAdES (ДСТУ EN 319 142-1): B-B — підпис ETSI.CAdES.detached у PDF; B-T — плюс позначка часу підпису
(атрибут signature-time-stamp, геш значення підпису); B-LT — плюс словник /DSS із сертифікатами й OCSP/CRL, доданий
після підпису; B-LTA — плюс архівна позначка часу документа (/DocTimeStamp, ETSI.RFC3161), що охоплює /DSS. Для
архіву ППОС ОНЕУ приймається лише PAdES-B-LTA (pades()).

Чого НЕ перевіряє: криптографічну правильність самого значення підпису (ДСТУ 4145 / ECDSA) і ланцюжок сертифікатів
до кореневого ЦЗО з OCSP — для цього потрібна сертифікована криптобібліотека (напр. UAPKI) і доступ до КНЕДП. Тому
результат — перша лінія перевірки; остаточно підпис можна перевірити на czo.gov.ua/verify.
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .kupyna import kupyna256

# ------------------------------------------------------------------ DER/BER
@dataclass
class Node:
    cls: int            # 0 universal, 1 application, 2 context, 3 private
    cons: bool
    tag: int
    raw: bytes          # усе кодування вузла (заголовок + значення)
    value: bytes        # значення (для конструйованих — вміст)
    kids: list = field(default_factory=list)

    def __getitem__(self, i):
        return self.kids[i]


class ASN1Error(ValueError):
    pass


def _parse(data: bytes, pos: int = 0, depth: int = 0) -> tuple[Node, int]:
    if depth > 60:
        raise ASN1Error("занадто глибока структура")
    start = pos
    if pos >= len(data):
        raise ASN1Error("неочікуваний кінець даних")
    b = data[pos]
    pos += 1
    cls, cons, tag = b >> 6, bool(b & 0x20), b & 0x1F
    if tag == 0x1F:
        tag = 0
        while True:
            if pos >= len(data):
                raise ASN1Error("обірваний тег")
            c = data[pos]
            pos += 1
            tag = (tag << 7) | (c & 0x7F)
            if not c & 0x80:
                break
    if pos >= len(data):
        raise ASN1Error("обірвана довжина")
    ln = data[pos]
    pos += 1
    kids: list[Node] = []
    if ln == 0x80:                       # BER: невизначена довжина (лише для конструйованих)
        if not cons:
            raise ASN1Error("невизначена довжина в простому типі")
        vstart = pos
        while True:
            if data[pos:pos + 2] == b"\x00\x00":
                vend = pos
                pos += 2
                break
            k, pos = _parse(data, pos, depth + 1)
            kids.append(k)
        return Node(cls, cons, tag, data[start:pos], data[vstart:vend], kids), pos
    if ln & 0x80:
        n = ln & 0x7F
        if n == 0 or n > 6:
            raise ASN1Error("неприпустима довжина")
        ln = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    vstart, vend = pos, pos + ln
    if vend > len(data):
        raise ASN1Error("довжина виходить за межі даних")
    if cons:
        p = vstart
        while p < vend:
            k, p = _parse(data, p, depth + 1)
            kids.append(k)
    return Node(cls, cons, tag, data[start:vend], data[vstart:vend], kids), vend


def parse(data: bytes) -> Node:
    node, _ = _parse(data, 0)
    return node


def oid(n: Node) -> str:
    v = n.value
    if not v:
        return ""
    first = v[0]
    parts = [str(min(first // 40, 2)), str(first - 40 * min(first // 40, 2))]
    acc = 0
    for c in v[1:]:
        acc = (acc << 7) | (c & 0x7F)
        if not c & 0x80:
            parts.append(str(acc))
            acc = 0
    return ".".join(parts)


def octets(n: Node) -> bytes:
    """OCTET STRING, зокрема конструйований (BER — сегменти)."""
    if n.cons:
        return b"".join(octets(k) for k in n.kids)
    return n.value


def text(n: Node) -> str:
    v = n.value
    if n.tag == 0x1E:                    # BMPString
        return v.decode("utf-16-be", "replace")
    if n.tag == 0x1C:                    # UniversalString
        return v.decode("utf-32-be", "replace")
    if n.tag in (0x0C,):                 # UTF8String
        return v.decode("utf-8", "replace")
    try:
        return v.decode("utf-8")
    except UnicodeDecodeError:
        return v.decode("latin-1")


def when(n: Node) -> str | None:
    s = n.value.decode("ascii", "replace")
    for fmt in ("%y%m%d%H%M%SZ", "%Y%m%d%H%M%SZ", "%y%m%d%H%MZ", "%Y%m%d%H%M%S.%fZ"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
        except ValueError:
            continue
    return None


# ------------------------------------------------------------------ довідники OID
OID_SIGNED_DATA = "1.2.840.113549.1.7.2"
OID_DATA = "1.2.840.113549.1.7.1"
OID_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
OID_SIGNING_TIME = "1.2.840.113549.1.9.5"
OID_TST_INFO = "1.2.840.113549.1.9.16.1.4"          # id-ct-TSTInfo (позначка часу RFC 3161)
OID_SIG_TIMESTAMP = "1.2.840.113549.1.9.16.2.14"    # id-aa-signatureTimeStampToken
NAME_OIDS = {"2.5.4.3": "cn", "2.5.4.4": "surname", "2.5.4.42": "given", "2.5.4.5": "serial", "2.5.4.6": "country",
             "2.5.4.7": "locality", "2.5.4.10": "org", "2.5.4.11": "unit", "2.5.4.12": "title",
             "2.5.4.97": "org_id"}
DIGESTS = {
    "1.3.14.3.2.26": ("SHA-1", "sha1"), "2.16.840.1.101.3.4.2.4": ("SHA-224", "sha224"),
    "2.16.840.1.101.3.4.2.1": ("SHA-256", "sha256"), "2.16.840.1.101.3.4.2.2": ("SHA-384", "sha384"),
    "2.16.840.1.101.3.4.2.3": ("SHA-512", "sha512"),
    "1.2.804.2.1.1.1.1.2.2.1": ("ДСТУ 7564 (Купина-256)", "kupyna256"),
    "1.2.804.2.1.1.1.1.2.2.2": ("ДСТУ 7564 (Купина-384)", None),
    "1.2.804.2.1.1.1.1.2.2.3": ("ДСТУ 7564 (Купина-512)", None),
    "1.2.804.2.1.1.1.1.2.1": ("ГОСТ 34.311-95", None),
}
XML_DIGESTS = {"http://www.w3.org/2001/04/xmlenc#sha256": "sha256", "http://www.w3.org/2001/04/xmldsig-more#sha384": "sha384",
               "http://www.w3.org/2001/04/xmlenc#sha512": "sha512", "http://www.w3.org/2000/09/xmldsig#sha1": "sha1"}


def sig_alg_label(o: str) -> str:
    if o.startswith("1.2.804.2.1.1.1.1.3"):
        return "ДСТУ 4145"
    if o.startswith("1.2.840.10045"):
        return "ECDSA"
    if o.startswith("1.2.840.113549.1.1"):
        return "RSA"
    return o


def digest(data: bytes, algo: str) -> bytes | None:
    if algo == "kupyna256":
        return kupyna256(data)
    if algo in ("sha1", "sha224", "sha256", "sha384", "sha512"):
        return hashlib.new(algo, data).digest()
    return None


# ------------------------------------------------------------------ сертифікат
def _name(n: Node) -> dict:
    out: dict[str, str] = {}
    for rdn in n.kids:
        for atv in rdn.kids:
            if len(atv.kids) >= 2 and atv[0].tag == 6:
                key = NAME_OIDS.get(oid(atv[0]))
                if key and key not in out:
                    out[key] = " ".join(text(atv[1]).split())
    return out


def certificate(n: Node) -> dict:
    tbs = n[0]
    i = 1 if tbs[0].cls == 2 and tbs[0].tag == 0 else 0     # [0] version
    serial = int.from_bytes(tbs[i].value, "big", signed=False)
    issuer = _name(tbs[i + 2])
    validity = tbs[i + 3]
    subject = _name(tbs[i + 4])
    return {"serial": serial, "issuer": issuer.get("org") or issuer.get("cn") or "", "issuer_cn": issuer.get("cn", ""),
            "subject": subject, "valid_from": when(validity[0]), "valid_to": when(validity[1])}


def person(cert: dict) -> dict:
    s = cert.get("subject") or {}
    full = s.get("cn") or " ".join(x for x in (s.get("surname"), s.get("given")) if x)
    tax = re.sub(r"\D", "", s.get("serial") or "")
    return {"name": full, "surname": s.get("surname", ""), "given": s.get("given", ""),
            "tax_id_tail": tax[-4:] if len(tax) >= 8 else "", "org": s.get("org", ""), "title": s.get("title", ""),
            "issuer": cert.get("issuer", ""), "valid_from": cert.get("valid_from"), "valid_to": cert.get("valid_to")}


# ------------------------------------------------------------------ CMS (CAdES)
def cms(data: bytes) -> dict:
    """Розбір CMS SignedData. Повертає {content, signers:[{person, digest_alg, digest_name, message_digest,
    signing_time, sig_alg}]}; content — дані, якщо підпис разом із ними."""
    root = parse(data)
    if not root.kids or root[0].tag != 6 or oid(root[0]) != OID_SIGNED_DATA:
        raise ASN1Error("це не підпис CMS (SignedData)")
    sd = root[1][0]
    k = 1                                   # version
    k += 1                                  # digestAlgorithms
    eci = sd[k]
    econtent_type = oid(eci[0]) if eci.kids else ""
    content = None
    if len(eci.kids) > 1:
        content = octets(eci[1][0])
    k += 1
    certs: list[dict] = []
    while k < len(sd.kids) and sd[k].cls == 2:
        if sd[k].tag == 0:
            for c in sd[k].kids:
                try:
                    certs.append(certificate(c))
                except (ASN1Error, IndexError, ValueError):
                    continue
        k += 1
    signers = []
    for si in sd[k].kids:
        j = 1
        sid = si[j]
        serial = None
        if sid.tag == 0x10 and len(sid.kids) == 2:          # IssuerAndSerialNumber
            serial = int.from_bytes(sid[1].value, "big", signed=False)
        j += 1
        dalg = oid(si[j][0])
        j += 1
        md = st = None
        if si[j].cls == 2 and si[j].tag == 0:               # signedAttrs
            for attr in si[j].kids:
                a = oid(attr[0])
                vals = attr[1].kids
                if a == OID_MESSAGE_DIGEST and vals:
                    md = vals[0].value
                elif a == OID_SIGNING_TIME and vals:
                    st = when(vals[0])
            j += 1
        salg = oid(si[j][0]) if j < len(si.kids) and si[j].kids else ""
        sigval = si[j + 1].value if j + 1 < len(si.kids) else b""
        ts_tokens, unsigned = [], []
        if j + 2 < len(si.kids) and si[j + 2].cls == 2 and si[j + 2].tag == 1:       # unsignedAttrs
            for attr in si[j + 2].kids:
                a = oid(attr[0])
                unsigned.append(a)
                if a == OID_SIG_TIMESTAMP:
                    ts_tokens += [v.raw for v in attr[1].kids]
        cert = next((c for c in certs if serial is not None and c["serial"] == serial), certs[0] if certs else None)
        dname, dkey = DIGESTS.get(dalg, (dalg, None))
        signers.append({"person": person(cert) if cert else {}, "digest_name": dname, "digest_alg": dkey,
                        "message_digest": md, "signing_time": st, "sig_alg": sig_alg_label(salg),
                        "signature_value": sigval, "unsigned": unsigned, "ts_tokens": ts_tokens})
    if not signers:
        raise ASN1Error("у підписі немає жодного підписувача")
    return {"content": content, "signers": signers, "econtent_type": econtent_type}


def tst_info(token: bytes) -> dict:
    """Позначка часу RFC 3161 (TimeStampToken): {gen_time, imprint_alg, imprint_name, imprint, tsa}."""
    c = cms(token)
    if c.get("econtent_type") != OID_TST_INFO or not c["content"]:
        raise ASN1Error("це не позначка часу (TSTInfo)")
    t = parse(c["content"])
    mi = t[2]
    alg = oid(mi[0][0])
    gen = next((when(k) for k in t.kids[3:] if k.cls == 0 and k.tag == 24), None)
    name, key = DIGESTS.get(alg, (alg, None))
    tsa = (c["signers"][0].get("person") or {}).get("name", "") if c["signers"] else ""
    return {"gen_time": gen, "imprint_alg": key, "imprint_name": name, "imprint": mi[1].value, "tsa": tsa}


def _ts_matches(token: bytes, data: bytes) -> tuple[str, dict | None]:
    """ok | mismatch | unsupported | invalid — чи позначка часу поставлена саме на ці дані."""
    try:
        info = tst_info(token)
    except (ASN1Error, IndexError, ValueError):
        return "invalid", None
    got = digest(data, info["imprint_alg"] or "")
    if got is None:
        return "unsupported", info
    return ("ok" if got == info["imprint"] else "mismatch"), info


# ------------------------------------------------------------------ PDF (PAdES)
SIG_RE = re.compile(rb"/ByteRange\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*\]")
SUBFILTER_RE = re.compile(rb"/SubFilter\s*/([A-Za-z0-9.#_-]+)")
TYPE_RE = re.compile(rb"/Type\s*/(Sig|DocTimeStamp)\b")
DSS_RE = re.compile(rb"/DSS\s*(?:(\d+)\s+(\d+)\s+R|<<)")


def pdf_signatures(pdf: bytes) -> list[dict]:
    """Підписи PDF: /ByteRange [s1 l1 s2 l2] — підписано все, крім проміжку [s1+l1, s2), де лежить <hex CMS>."""
    out = []
    for m in SIG_RE.finditer(pdf):
        s1, l1, s2, l2 = (int(x) for x in m.groups())
        gap = pdf[s1 + l1:s2]
        if not (gap.startswith(b"<") and gap.rstrip().endswith(b">")) or s2 + l2 > len(pdf):
            continue
        try:
            raw = bytes.fromhex(re.sub(rb"\s", b"", gap.strip()[1:-1]).decode())
        except ValueError:
            continue
        gap_start, gap_end = s1 + l1, s2
        head_start = pdf.rfind(b"obj", 0, gap_start)
        tail_end = pdf.find(b"endobj", gap_end)
        dtxt = pdf[head_start if head_start >= 0 else max(0, gap_start - 4000):gap_start] + \
            pdf[gap_end:tail_end if tail_end > 0 else gap_end + 2000]
        sf, ty = SUBFILTER_RE.search(dtxt), TYPE_RE.search(dtxt)
        out.append({"cms": raw, "signed": pdf[s1:s1 + l1] + pdf[s2:s2 + l2],
                    "appended": len(pdf.rstrip(b"\r\n\x00 ")) > s2 + l2 + 2,
                    "subfilter": sf.group(1).decode("latin-1") if sf else "",
                    "type": ty.group(1).decode() if ty else "", "gap_start": gap_start, "gap_end": gap_end,
                    "range_end": s2 + l2})
    return out


def _is_doc_ts(p: dict) -> bool:
    return p.get("subfilter") == "ETSI.RFC3161" or p.get("type") == "DocTimeStamp"


def _dss(pdf: bytes) -> dict | None:
    """Останній словник /DSS (дані для довготривалої перевірки): позиція і що в ньому є."""
    last = None
    for m in DSS_RE.finditer(pdf):
        last = m
    if not last:
        return None
    if last.group(1):
        om = None
        for o in re.finditer(rb"(?<![0-9])" + last.group(1) + rb"\s+" + last.group(2) + rb"\s+obj\b", pdf):
            om = o
        if not om:
            return None
        end = pdf.find(b"endobj", om.end())
        body = pdf[om.end():end if end > 0 else om.end() + 4000]
        pos = max(om.start(), last.start())
    else:
        body, pos = pdf[last.start():last.start() + 4000], last.start()
    return {"pos": pos, "certs": b"/Certs" in body, "ocsps": b"/OCSPs" in body, "crls": b"/CRLs" in body,
            "vri": b"/VRI" in body}


PADES_LABELS = {"B-B": "PAdES-B-B (базовий)", "B-T": "PAdES-B-T (з позначкою часу)",
                "B-LT": "PAdES-B-LT (з повними даними для перевірки)",
                "B-LTA": "PAdES-B-LTA (з повними даними для архівного зберігання)"}


def pades(pdf: bytes, sigs: list[dict] | None = None) -> dict:
    """Рівень PAdES підписаного PDF. level: B-B | B-T | B-LT | B-LTA | None (не PAdES)."""
    sigs = pdf_signatures(pdf) if sigs is None else sigs
    out = {"level": None, "signatures": 0, "signature_ts": [], "archive_ts": None, "dss": None, "problems": [],
           "notes": []}
    main = [p for p in sigs if not _is_doc_ts(p)]
    docts = [p for p in sigs if _is_doc_ts(p)]
    out["signatures"] = len(main)
    if not main:
        out["problems"].append("у PDF немає підпису — лише позначки часу")
        return out
    if any(p["subfilter"] != "ETSI.CAdES.detached" for p in main):
        out["problems"].append("підпис у PDF не відповідає PAdES (потрібен /SubFilter /ETSI.CAdES.detached, а не "
                               + ", ".join(sorted({p["subfilter"] or "?" for p in main})) + ")")
        return out
    has_t = True
    for p in main:
        try:
            c = cms(p["cms"])
        except (ASN1Error, IndexError, ValueError) as e:
            out["problems"].append(f"підпис у PDF не розпізнано: {e}")
            return out
        for sg in c["signers"]:
            ok_ts = False
            for tok in sg.get("ts_tokens") or []:
                st, info = _ts_matches(tok, sg.get("signature_value") or b"")
                if st == "mismatch":
                    out["problems"].append("позначка часу підпису поставлена на інші дані")
                elif st in ("ok", "unsupported") and info:
                    ok_ts = True
                    out["signature_ts"].append(info["gen_time"])
                    if st == "unsupported":
                        out["notes"].append(f"геш позначки часу підпису ({info['imprint_name']}) не перевірявся")
            has_t = has_t and ok_ts
    level = "B-T" if has_t and not out["problems"] else "B-B"
    last_sig_end = max(p["gap_end"] for p in main)
    dss = _dss(pdf)
    out["dss"] = dss
    has_lt = level == "B-T" and bool(dss) and dss["certs"] and (dss["ocsps"] or dss["crls"]) and dss["pos"] > last_sig_end
    if has_lt:
        level = "B-LT"
        for d in docts:
            if d["gap_start"] <= dss["pos"]:
                continue
            st, info = _ts_matches(d["cms"], d["signed"])
            if st == "mismatch":
                out["problems"].append("архівна позначка часу документа не відповідає вмісту PDF")
                continue
            if st in ("ok", "unsupported") and info:
                level = "B-LTA"
                out["archive_ts"] = info["gen_time"]
                if st == "unsupported":
                    out["notes"].append(f"геш архівної позначки часу ({info['imprint_name']}) не перевірявся")
                if len(pdf.rstrip(b"\r\n\x00 ")) > d["range_end"] + 2 and d is docts[-1]:
                    out["notes"].append("після архівної позначки часу до PDF додано ще дані")
    out["level"] = level
    return out


def based_on(pdf: bytes, original: bytes | None) -> bool:
    """Підписаний PDF — це надісланий документ із доданими ревізіями (підпис, DSS, позначка часу)?"""
    return bool(original) and len(pdf) > len(original) and pdf[:len(original)] == original


# ------------------------------------------------------------------ результат
def _check_binding(s: dict, data: bytes | None) -> str:
    if data is None or not s.get("message_digest"):
        return "unknown"
    got = digest(data, s.get("digest_alg") or "")
    if got is None:
        return "unsupported"
    return "ok" if got == s["message_digest"] else "mismatch"


def _signer_out(s: dict, binding: str) -> dict:
    return {**s["person"], "signing_time": s.get("signing_time"), "digest": s.get("digest_name"),
            "algorithm": s.get("sig_alg"), "binding": binding}


def inspect(filename: str, data: bytes, others: dict[str, bytes] | None = None,
            issued: list[dict] | None = None) -> dict:
    """Перевірка одного файлу. others — інші файли заявника (для підпису окремим файлом), issued — геші заяв,
    які видав бот ({sha256, kupyna256}). Результат: {file, format, signed, signers[], document (bytes|None),
    document_name, problems[]}."""
    others = others or {}
    name = filename or "file"
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    res = {"file": name, "format": "", "signed": False, "signers": [], "document": None, "document_name": "",
           "problems": [], "notes": []}
    if data[:4] == b"%PDF":
        res["format"] = "PDF"
        res["document"], res["document_name"] = data, name
        sigs = pdf_signatures(data)
        if not sigs:
            res["problems"].append("PDF без вбудованого електронного підпису")
            return res
        pv = pades(data, sigs)
        res["pades"] = pv
        res["format"] = PADES_LABELS.get(pv["level"], "PDF із підписом (не PAdES)")
        res["notes"] += pv["notes"]
        for p in sigs:
            if _is_doc_ts(p):
                continue                    # архівна позначка часу — не підписувач
            try:
                c = cms(p["cms"])
            except (ASN1Error, IndexError, ValueError) as e:
                res["problems"].append(f"підпис у PDF не розпізнано: {e}")
                continue
            for s in c["signers"]:
                res["signers"].append(_signer_out(s, _check_binding(s, p["signed"])))
            if p["appended"] and pv["level"] not in ("B-LT", "B-LTA"):
                res["notes"].append("після підпису до PDF додано дані (зміни документа?)")
        res["signed"] = bool(res["signers"])
        return res
    if data[:2] == b"PK":
        return _asic(name, data, res)
    if data[:3] in (b"\xff\xd8\xff",) or data[:8] == b"\x89PNG\r\n\x1a\n" or ext in ("jpg", "jpeg", "png", "heic", "webp"):
        res["format"] = "зображення"
        res["problems"].append("фото або скан — електронного підпису в ньому немає")
        return res
    raw = data
    if data[:5] == b"-----" or re.fullmatch(rb"[A-Za-z0-9+/=\s]+", data[:200] or b"x"):
        try:
            raw = base64.b64decode(re.sub(rb"-----[^-]+-----|\s", b"", data))
        except ValueError:
            raw = data
    try:
        c = cms(raw)
    except (ASN1Error, IndexError, ValueError) as e:
        res["format"] = ext.upper() or "невідомий"
        res["problems"].append(f"файл не є електронним підписом ({e})")
        return res
    res["format"] = "CAdES (підпис і дані в одному файлі)" if c["content"] is not None else "CAdES (окремий файл підпису)"
    doc = c["content"]
    doc_name = re.sub(r"\.(p7s|p7m|sig)$", "", name, flags=re.I) if doc is not None else ""
    for s in c["signers"]:
        if doc is not None:
            b = _check_binding(s, doc)
        else:
            b = "unknown"
            for oname, odata in others.items():              # той самий документ серед інших файлів заявника
                if _check_binding(s, odata) == "ok":
                    b, doc, doc_name = "ok", odata, oname
                    break
            if b == "unknown" and issued and s.get("message_digest"):
                for it in issued:                             # заява, яку видав бот (зберігаються лише геші)
                    if s["digest_alg"] == "sha256" and it.get("sha256") == s["message_digest"].hex() or \
                            s["digest_alg"] == "kupyna256" and it.get("kupyna256") == s["message_digest"].hex():
                        b = "issued"
                        break
        res["signers"].append(_signer_out(s, b))
    res["document"], res["document_name"] = doc, doc_name
    res["signed"] = True
    return res


def _asic(name: str, data: bytes, res: dict) -> dict:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        res["format"] = "ZIP"
        res["problems"].append("пошкоджений архів")
        return res
    names = z.namelist()
    files = {n: z.read(n) for n in names if not n.startswith("META-INF/") and n != "mimetype" and not n.endswith("/")}
    mime = z.read("mimetype").decode("ascii", "replace").strip() if "mimetype" in names else ""
    res["format"] = "ASiC-S" if "asic-s" in mime else "ASiC-E" if "asic-e" in mime or name.lower().endswith(".asice") else "ZIP"
    pdfs = [(n, b) for n, b in files.items() if b[:4] == b"%PDF"]
    if pdfs:
        res["document_name"], res["document"] = pdfs[0]
    p7s = [n for n in names if n.startswith("META-INF/") and n.lower().endswith(".p7s")]
    xmls = [n for n in names if n.startswith("META-INF/") and "signature" in n.lower() and n.lower().endswith(".xml")]
    for n in p7s:
        try:
            c = cms(z.read(n))
        except (ASN1Error, IndexError, ValueError) as e:
            res["problems"].append(f"{n}: підпис не розпізнано ({e})")
            continue
        manifest = next((z.read(m) for m in names if m.startswith("META-INF/") and "manifest" in m.lower()
                         and m.lower().endswith(".xml") and "asic" in m.lower()), None)
        for s in c["signers"]:
            b = "unknown"
            target = c["content"]
            if target is None and manifest is not None:
                target = manifest
            if target is None and len(files) == 1:
                target = next(iter(files.values()))
            if target is not None:
                b = _check_binding(s, target)
            if b == "ok" and manifest is not None and target is manifest:
                b = "ok" if _manifest_ok(manifest, files) else "mismatch"
            res["signers"].append(_signer_out(s, b))
    for n in xmls:
        try:
            res["signers"].extend(_xades(z.read(n), files))
        except Exception as e:  # noqa: BLE001 — пошкоджений XML не має валити перевірку
            res["problems"].append(f"{n}: XAdES не розпізнано ({e})")
    if res["signers"]:
        res["signed"] = True
        if res["format"] == "ZIP":
            res["format"] = "контейнер підпису (ZIP)"
    else:
        res["problems"].append("в архіві немає електронного підпису")
    return res


def _manifest_ok(manifest: bytes, files: dict[str, bytes]) -> bool:
    from lxml import etree
    root = etree.fromstring(manifest)
    ok = False
    for ref in root.iter("{*}DataObjectReference"):
        uri = ref.get("URI") or ""
        dm = ref.find("{*}DigestMethod")
        dv = ref.find("{*}DigestValue")
        algo = XML_DIGESTS.get(dm.get("Algorithm") if dm is not None else "", None)
        if uri in files and algo and dv is not None:
            if digest(files[uri], algo) != base64.b64decode(dv.text or ""):
                return False
            ok = True
    return ok


def _xades(xml: bytes, files: dict[str, bytes]) -> list[dict]:
    from lxml import etree
    root = etree.fromstring(xml)
    out = []
    for sig in root.iter("{http://www.w3.org/2000/09/xmldsig#}Signature"):
        cert_el = next(sig.iter("{http://www.w3.org/2000/09/xmldsig#}X509Certificate"), None)
        p = person(certificate(parse(base64.b64decode(cert_el.text or "")))) if cert_el is not None else {}
        st = next(sig.iter("{*}SigningTime"), None)
        binding = "unknown"
        for ref in sig.iter("{http://www.w3.org/2000/09/xmldsig#}Reference"):
            uri = (ref.get("URI") or "").lstrip("./")
            if uri not in files:
                continue
            dm = ref.find("{http://www.w3.org/2000/09/xmldsig#}DigestMethod")
            dv = ref.find("{http://www.w3.org/2000/09/xmldsig#}DigestValue")
            algo = XML_DIGESTS.get(dm.get("Algorithm") if dm is not None else "", None)
            if algo is None:
                binding = "unsupported"
                continue
            binding = "ok" if digest(files[uri], algo) == base64.b64decode(dv.text or "") else "mismatch"
            if binding == "mismatch":
                break
        sm = next(sig.iter("{http://www.w3.org/2000/09/xmldsig#}SignatureMethod"), None)
        alg = (sm.get("Algorithm") if sm is not None else "") or ""
        out.append({**p, "signing_time": st.text if st is not None else None, "digest": "",
                    "algorithm": "ДСТУ 4145" if "dstu" in alg.lower() else "ECDSA" if "ecdsa" in alg.lower() else
                    "RSA" if "rsa" in alg.lower() else alg, "binding": binding})
    return out


BINDING_LABELS = {"ok": "підписано саме цей документ", "issued": "підписано заяву, видану ботом",
                  "mismatch": "документ змінено після підписання", "unsupported": "алгоритм гешу не перевіряється",
                  "unknown": "документ, до якого підпис, не надіслано"}
