"""Фейкова сесія Telegram: бот «надсилає» повідомлення в список, нічого не йде в мережу."""
import datetime
import itertools

from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Chat, File, Message, PhotoSize, User, Document, Update, CallbackQuery, Contact
from aiogram.types import (ChatFullInfo, ChatInviteLink, ChatMemberAdministrator, ChatMemberLeft, ChatMemberMember,
                           ChatMemberOwner)

NOW = datetime.datetime(2026, 11, 25, 12, 0, tzinfo=datetime.timezone.utc)
BOT_USER = User(id=123456, is_bot=True, first_name="profBOT", username="test_profbot")


class MockSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self._mid = itertools.count(1000)
        self.members = {}                 # (chat_id, user_id) → "member" | "administrator" | "creator" | "left"
        self.bot_can_invite = True        # права бота-адміністратора в групах
        self.fail_invites = False         # імітація «not enough rights»
        self.pending = set()              # (chat_id, user_id) — подані заявки на вступ
        self._links = itertools.count(1)

    def sent(self, chat_id=None, kind=None):
        """Надіслане ботом. Видалення (DeleteMessage[s]) — лише якщо попросити kind явно."""
        out = []
        for m in self.calls:
            name = type(m).__name__
            if kind and name != kind:
                continue
            if not kind and name.startswith("Delete"):
                continue
            if chat_id is not None and getattr(m, "chat_id", None) != chat_id:
                continue
            out.append(m)
        return out

    def texts(self, chat_id):
        return [getattr(m, "text", None) or getattr(m, "caption", None) or "" for m in self.sent(chat_id)]

    def _msg(self, method, chat_id):
        photo = document = None
        if type(method).__name__ == "SendPhoto":
            photo = [PhotoSize(file_id=f"ph{next(self._mid)}", file_unique_id="u", width=1, height=1)]
        if type(method).__name__ == "SendDocument":
            name = getattr(method.document, "filename", None) if not isinstance(method.document, str) else None
            document = Document(file_id=method.document if isinstance(method.document, str) else f"doc{next(self._mid)}",
                                file_unique_id="u", file_name=name)
        return Message(message_id=next(self._mid), date=NOW, chat=Chat(id=chat_id, type="private"),
                       from_user=BOT_USER, text=getattr(method, "text", None), photo=photo, document=document)

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name == "GetMe":
            return BOT_USER
        if name in ("SendMessage", "SendPhoto", "SendDocument"):
            return self._msg(method, method.chat_id)
        if name == "SendMediaGroup":
            return [self._msg(method, method.chat_id) for _ in method.media]
        if name == "GetFile":
            return File(file_id=method.file_id, file_unique_id="u", file_path=f"documents/{method.file_id}.pdf")
        if name in ("AnswerCallbackQuery", "EditMessageReplyMarkup", "DeleteMessage", "DeleteMessages", "DeleteWebhook",
                    "EditMessageText", "EditMessageMedia", "BanChatMember", "UnbanChatMember"):
            return True
        if name == "GetChatMember":
            return self._member(method.chat_id, method.user_id)
        if name == "GetChat":
            return ChatFullInfo(id=method.chat_id, type="supergroup", title=f"Група {method.chat_id}",
                                accent_color_id=0, max_reaction_count=11)
        if name == "CreateChatInviteLink":
            if self.fail_invites:
                raise TelegramBadRequest(method=method, message="Bad Request: not enough rights to manage chat invite link")
            return ChatInviteLink(invite_link=f"https://t.me/+Test{next(self._links):04d}xyz", creator=BOT_USER,
                                  creates_join_request=bool(method.creates_join_request), is_primary=False,
                                  is_revoked=False, name=method.name, expire_date=method.expire_date,
                                  member_limit=method.member_limit)
        if name in ("ApproveChatJoinRequest", "DeclineChatJoinRequest"):
            key = (method.chat_id, method.user_id)
            if key not in self.pending:
                raise TelegramBadRequest(method=method, message="Bad Request: HIDE_REQUESTER_MISSING")
            self.pending.discard(key)
            if name == "ApproveChatJoinRequest":
                self.members[key] = "member"
            return True
        if name == "RevokeChatInviteLink":
            return ChatInviteLink(invite_link=method.invite_link, creator=BOT_USER, creates_join_request=False,
                                  is_primary=False, is_revoked=True)
        raise NotImplementedError(name)

    def _member(self, chat_id, user_id):
        if user_id == BOT_USER.id:
            return bot_admin(self.bot_can_invite)
        user = User(id=user_id, is_bot=False, first_name="U")
        st = self.members.get((chat_id, user_id), "left")
        if st == "creator":
            return ChatMemberOwner(user=user, is_anonymous=False)
        if st == "administrator":
            return ChatMemberAdministrator(user=user, **_ADMIN_RIGHTS, can_invite_users=True)
        return ChatMemberMember(user=user) if st == "member" else ChatMemberLeft(user=user)

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        yield b"%PDF-1.7 signed by KEP"

    async def close(self):
        pass


_ADMIN_RIGHTS = dict(can_be_edited=False, is_anonymous=False, can_manage_chat=True, can_delete_messages=True,
                     can_manage_video_chats=True, can_restrict_members=True, can_promote_members=False,
                     can_change_info=True, can_post_stories=False, can_edit_stories=False, can_delete_stories=False)


def bot_admin(can_invite=True):
    return ChatMemberAdministrator(user=BOT_USER, **_ADMIN_RIGHTS, can_invite_users=can_invite)


class Actor:
    """Учасник розмови: студент у приваті або адмін у групі."""
    _uid = itertools.count(1)

    def __init__(self, dp, bot, user_id, chat_id=None, chat_type="private", name="Студент"):
        self.dp, self.bot = dp, bot
        self.user = User(id=user_id, is_bot=False, first_name=name, username=f"u{user_id}")
        self.chat = Chat(id=chat_id or user_id, type=chat_type)

    def _m(self, **kw):
        return Message(message_id=next(self._uid), date=NOW, chat=self.chat, from_user=self.user, **kw)

    async def send(self, text):
        await self.dp.feed_update(self.bot, Update(update_id=next(self._uid), message=self._m(text=text)))

    async def send_contact(self, phone, user_id=None):
        c = Contact(phone_number=phone, first_name="X", user_id=user_id or self.user.id)
        await self.dp.feed_update(self.bot, Update(update_id=next(self._uid), message=self._m(contact=c)))

    async def send_document(self, file_id, name="zayava.pdf.p7s"):
        d = Document(file_id=file_id, file_unique_id=file_id, file_name=name, mime_type="application/pkcs7-mime",
                     file_size=2048)
        await self.dp.feed_update(self.bot, Update(update_id=next(self._uid), message=self._m(document=d)))

    async def press(self, data, message_id=None):
        """Натиснути inline-кнопку; message_id — повідомлення бота, під яким вона (інакше — нове фіктивне)."""
        msg = self._m(text="…")
        if message_id is not None:
            msg = msg.model_copy(update={"message_id": message_id})
        cq = CallbackQuery(id=str(next(self._uid)), from_user=self.user, chat_instance="ci", data=data, message=msg)
        await self.dp.feed_update(self.bot, Update(update_id=next(self._uid), callback_query=cq))
