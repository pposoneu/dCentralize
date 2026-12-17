"""Тестові підписи: сертифікат з українським ПІБ, CMS (разом/окремо), PAdES, ASiC-E."""
import base64, datetime, hashlib, io, zipfile
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs7


def make_cert(cn="Петренко Олена Іванівна", surname="Петренко", given="Олена Іванівна", tax="1234567890"):
    key = ec.generate_private_key(ec.SECP256R1())
    subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn), x509.NameAttribute(NameOID.SURNAME, surname),
                      x509.NameAttribute(NameOID.GIVEN_NAME, given), x509.NameAttribute(NameOID.SERIAL_NUMBER, f"TINUA-{tax}"),
                      x509.NameAttribute(NameOID.COUNTRY_NAME, "UA")])
    issuer = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Тестовий КНЕДП"), x509.NameAttribute(NameOID.COMMON_NAME, "Test CA")])
    now = datetime.datetime(2026, 1, 1)
    cert = (x509.CertificateBuilder().subject_name(subj).issuer_name(issuer).public_key(key.public_key())
            .serial_number(123456789).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=730))
            .sign(key, hashes.SHA256()))
    return cert, key


def cms(data, cert, key, detached=False):
    opts = [pkcs7.PKCS7Options.Binary] + ([pkcs7.PKCS7Options.DetachedSignature] if detached else [])
    return pkcs7.PKCS7SignatureBuilder().set_data(data).add_signer(cert, key, hashes.SHA256()).sign(serialization.Encoding.DER, opts)


def pades(pdf_body: bytes, cert, key) -> bytes:
    """Мінімальний «підписаний PDF»: /ByteRange охоплює все, крім <hex CMS>."""
    placeholder = b"0" * 8192
    head = pdf_body + b"\n1 0 obj << /Type /Sig /Filter /Adobe.PPKLite /SubFilter /ETSI.CAdES.detached /ByteRange [0000000000 0000000000 0000000000 0000000000] /Contents <"
    tail = b"> >> endobj\n%%EOF\n"
    doc = head + placeholder + tail
    s1, l1 = 0, len(head) - 1               # до «<»
    s2 = len(head) + len(placeholder) + 1   # після «>»
    l2 = len(doc) - s2
    br = f"[{s1:010d} {l1:010d} {s2:010d} {l2:010d}]".encode()
    doc = doc.replace(b"[0000000000 0000000000 0000000000 0000000000]", br)
    signed = doc[s1:s1 + l1] + doc[s2:s2 + l2]
    sig = cms(signed, cert, key, detached=True).hex().encode()
    return doc[:len(head)] + sig + b"0" * (len(placeholder) - len(sig)) + doc[len(head) + len(placeholder):]


def asice(name: str, data: bytes, cert, key) -> bytes:
    dv = base64.b64encode(hashlib.sha256(data).digest()).decode()
    manifest = (f'<?xml version="1.0" encoding="UTF-8"?><asic:ASiCManifest xmlns:asic="http://uri.etsi.org/02918/v1.2.1#" '
                f'xmlns:ds="http://www.w3.org/2000/09/xmldsig#"><asic:SigReference URI="META-INF/signature001.p7s" '
                f'MimeType="application/pkcs7-signature"/><asic:DataObjectReference URI="{name}">'
                f'<ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/><ds:DigestValue>{dv}</ds:DigestValue>'
                f'</asic:DataObjectReference></asic:ASiCManifest>').encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.etsi.asic-e+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(name, data)
        z.writestr("META-INF/ASiCManifest001.xml", manifest)
        z.writestr("META-INF/signature001.p7s", cms(manifest, cert, key, detached=True))
    return buf.getvalue()


# ------------------------------------------------------------------ PAdES-B-T / B-LT / B-LTA (ручне кодування DER)
from cryptography.hazmat.primitives.asymmetric import ec as _ec

OID = {"data": "1.2.840.113549.1.7.1", "signedData": "1.2.840.113549.1.7.2", "contentType": "1.2.840.113549.1.9.3",
       "messageDigest": "1.2.840.113549.1.9.4", "signingTime": "1.2.840.113549.1.9.5",
       "tstInfo": "1.2.840.113549.1.9.16.1.4", "sigTs": "1.2.840.113549.1.9.16.2.14",
       "sha256": "2.16.840.1.101.3.4.2.1", "ecdsaSha256": "1.2.840.10045.4.3.2"}


def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag, content):
    return bytes([tag]) + _len(len(content)) + content


def seq(*xs):
    return tlv(0x30, b"".join(xs))


def set_(*xs):
    return tlv(0x31, b"".join(xs))


def ctx(n, content):
    return tlv(0xA0 | n, content)


def integer(n):
    b = n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big")
    return tlv(0x02, b)


def octet(b):
    return tlv(0x04, b)


def oid_der(dotted):
    parts = [int(x) for x in dotted.split(".")]
    body = bytes([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        chunk = [p & 0x7F]
        p >>= 7
        while p:
            chunk.insert(0, 0x80 | (p & 0x7F))
            p >>= 7
        body += bytes(chunk)
    return tlv(0x06, body)


def gentime(dt):
    return tlv(0x18, dt.strftime("%Y%m%d%H%M%SZ").encode())


def utctime(dt):
    return tlv(0x17, dt.strftime("%y%m%d%H%M%SZ").encode())


def _attr(o, value):
    return seq(oid_der(OID[o]), set_(value))


def signed_data(data, cert, key, *, econtent_type="data", econtent=None, unsigned_for=None, when=None):
    """CMS SignedData з одним підписувачем (ECDSA P-256 + SHA-256). unsigned_for(signature) -> [атрибути]."""
    when = when or datetime.datetime(2026, 11, 28, 10, 0, 0)
    attrs = [_attr("contentType", oid_der(OID[econtent_type])), _attr("signingTime", utctime(when)),
             _attr("messageDigest", octet(hashlib.sha256(data).digest()))]
    sa = set_(*attrs)
    signature = key.sign(sa, _ec.ECDSA(hashes.SHA256()))
    unsigned = unsigned_for(signature) if unsigned_for else []
    si = seq(integer(1), seq(cert.issuer.public_bytes(), integer(cert.serial_number)), seq(oid_der(OID["sha256"])),
             ctx(0, b"".join(attrs)), seq(oid_der(OID["ecdsaSha256"])), octet(signature),
             *( [ctx(1, b"".join(unsigned))] if unsigned else []))
    encap = seq(oid_der(OID[econtent_type])) if econtent is None else seq(oid_der(OID[econtent_type]), ctx(0, octet(econtent)))
    sd = seq(integer(3), set_(seq(oid_der(OID["sha256"]))), encap,
             ctx(0, cert.public_bytes(serialization.Encoding.DER)), set_(si))
    return seq(oid_der(OID["signedData"]), ctx(0, sd))


def tst_token(data, tsa_cert, tsa_key, when=None):
    """Позначка часу RFC 3161 на дані (геш SHA-256)."""
    when = when or datetime.datetime(2026, 11, 28, 10, 0, 5)
    info = seq(integer(1), oid_der("1.2.3.4.5"), seq(seq(oid_der(OID["sha256"])), octet(hashlib.sha256(data).digest())),
               integer(42), gentime(when))
    return signed_data(info, tsa_cert, tsa_key, econtent_type="tstInfo", econtent=info, when=when)


def _sig_revision(prefix, obj_no, dict_head, contents_fn, dict_tail=b">> endobj\n%%EOF\n", size=12000):
    placeholder = b"0" * size
    head = prefix + b"\n" + str(obj_no).encode() + b" 0 obj << " + dict_head + \
        b" /ByteRange [0000000000 0000000000 0000000000 0000000000] /Contents <"
    tail = b"> " + dict_tail
    doc = head + placeholder + tail
    s1, l1 = 0, len(head) - 1
    s2 = len(head) + len(placeholder) + 1
    l2 = len(doc) - s2
    br = f"[{s1:010d} {l1:010d} {s2:010d} {l2:010d}]".encode()
    doc = doc.replace(b"[0000000000 0000000000 0000000000 0000000000]", br)
    signed = doc[s1:s1 + l1] + doc[s2:s2 + l2]
    sig = contents_fn(signed).hex().encode()
    assert len(sig) <= size
    return doc[:len(head)] + sig + b"0" * (size - len(sig)) + doc[len(head) + size:]


def pades_lta(pdf_body, cert, key, tsa=None, level="B-LTA"):
    """Підписаний PDF рівня B-B / B-T / B-LT / B-LTA (структура як у ДСТУ EN 319 142-1)."""
    tsa_cert, tsa_key = tsa or make_cert(cn="Тестова служба позначок часу", surname="TSA", given="Test", tax="0000000000")
    with_ts = level in ("B-T", "B-LT", "B-LTA")

    def sign(signed):
        uf = (lambda sig: [seq(oid_der(OID["sigTs"]), set_(tst_token(sig, tsa_cert, tsa_key)))]) if with_ts else None
        return signed_data(signed, cert, key, unsigned_for=uf)

    doc = _sig_revision(pdf_body, 10, b"/Type /Sig /Filter /Adobe.PPKLite /SubFilter /ETSI.CAdES.detached /M (D:20261128100000Z)", sign)
    if level in ("B-LT", "B-LTA"):
        doc += (b"\n11 0 obj << /Type /Catalog /Pages 2 0 R /DSS 12 0 R >> endobj\n"
                b"12 0 obj << /Certs [13 0 R] /OCSPs [14 0 R] /CRLs [15 0 R] >> endobj\n"
                b"13 0 obj << /Length 4 >> stream\ncert\nendstream endobj\n"
                b"14 0 obj << /Length 4 >> stream\nocsp\nendstream endobj\n"
                b"15 0 obj << /Length 3 >> stream\ncrl\nendstream endobj\n%%EOF\n")
    if level == "B-LTA":
        doc = _sig_revision(doc, 16, b"/Type /DocTimeStamp /Filter /Adobe.PPKLite /SubFilter /ETSI.RFC3161",
                            lambda signed: tst_token(signed, tsa_cert, tsa_key))
    return doc
