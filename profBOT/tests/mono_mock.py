"""Імітація API monobank (еквайринг, регулярні платежі) для тестів."""
import base64
import itertools

from aiohttp import web
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class MonoMock:
    def __init__(self):
        self.subs = {}
        self.created = 0
        self.removed = []
        self.key = ec.generate_private_key(ec.SECP256R1())
        self._ids = itertools.count(1)

    def pub_b64(self) -> str:
        pem = self.key.public_key().public_bytes(serialization.Encoding.PEM,
                                                 serialization.PublicFormat.SubjectPublicKeyInfo)
        return base64.b64encode(pem).decode()

    def sign(self, body: bytes) -> str:
        return base64.b64encode(self.key.sign(body, ec.ECDSA(hashes.SHA256()))).decode()

    def app(self):
        async def auth(request):
            if request.headers.get("X-Token") != "test-token":
                raise web.HTTPForbidden(text='{"errCode":"FORBIDDEN"}')

        async def create(request):
            await auth(request)
            body = await request.json()
            assert body["amount"] == 4000 and body["interval"] == "1m" and body["ccy"] == 980
            sid = f"sub{id(self) % 100000}-{next(self._ids)}"
            self.created += 1
            self.subs[sid] = {"status": "pending", "payments": [], "body": body}
            return web.json_response({"subscriptionId": sid, "pageUrl": f"https://pay.mbnk.biz/{sid}"})

        async def status(request):
            await auth(request)
            s = self.subs.get(request.query["subscriptionId"])
            if not s or s["status"] == "pending":
                # до оплати банк ще не знає підписку як активну
                return web.json_response({"errCode": "NOT_FOUND"}, status=404) if not s else \
                    web.json_response({"subscriptionId": request.query["subscriptionId"], "status": "pending"})
            return web.json_response({"subscriptionId": request.query["subscriptionId"], "status": s["status"],
                                      "nextChargeDate": "2026-12-25T10:00:00+02:00", "amount": 4000, "ccy": 980})

        async def payments(request):
            await auth(request)
            assert "dateFrom" in request.query
            s = self.subs[request.query["subscriptionId"]]
            return web.json_response({"payments": s["payments"], "pagination": {}})

        async def remove(request):
            await auth(request)
            sid = (await request.json())["subscriptionId"]
            self.removed.append(sid)
            if sid in self.subs:
                self.subs[sid]["status"] = "cancelled"
            return web.json_response({})

        async def pubkey(request):
            await auth(request)
            return web.json_response({"key": self.pub_b64()})

        app = web.Application()
        app.router.add_post("/api/merchant/subscription/create", create)
        app.router.add_get("/api/merchant/subscription/status", status)
        app.router.add_get("/api/merchant/subscription/payments", payments)
        app.router.add_post("/api/merchant/subscription/remove", remove)
        app.router.add_get("/api/merchant/pubkey", pubkey)
        return app

    def pay(self, sid, when="2026-11-25T12:00:00+02:00", ok=True):
        self.subs[sid]["status"] = "active"
        self.subs[sid]["payments"].append({"amount": 4000, "ccy": 980, "status": "success" if ok else "failed",
                                           "chargedAt": when})
