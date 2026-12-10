from typing import List, Optional

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas.chat import ChatRequest
from app.channels.schemas import ChannelType, IncomingChannelMessage, OutgoingChannelMessage
from app.channels.whatsapp.client import WhatsAppClient
from app.core.config import settings
from app.core.rate_limit import check_rate_limit
from app.core.roles import Role, is_do_not_reply, normalize_number, resolve_role
from app.database.models.processed_message import ProcessedMessage
from app.database.session import SessionLocal
from app.llm.providers.base import BaseLLMProvider
from app.services.agent_service import AgentService
from app.services.assistant_state_service import AssistantStateService
from app.services.message_budget_service import BudgetStatus, MessageBudgetService
from app.services.owner_report import build_digest_messages, format_report

logger = structlog.get_logger(__name__)

RATE_LIMIT_REPLY = "You're sending messages too fast. Please wait a minute and try again."


class ChannelService:
    """
    Channel orchestration service.

    Coordinates provider-independent incoming channel messages with the AI core (AgentService),
    and dispatches agent responses back to the recipient via channel clients.
    """

    def __init__(
        self,
        agent_service: AgentService,
        whatsapp_client: WhatsAppClient,
        db: Optional[Session] = None,
    ):
        self.agent_service = agent_service
        self.whatsapp_client = whatsapp_client
        self.db = db
        self.assistant_state = AssistantStateService(db) if db is not None else None
        self.budget = MessageBudgetService(db) if db is not None else None

    def _claim_message(self, message_id: str) -> bool:
        """Record the WhatsApp message id; False if it was already processed."""
        if self.db is None:
            return True
        try:
            self.db.add(ProcessedMessage(wa_message_id=message_id))
            self.db.commit()
            return True
        except IntegrityError:
            self.db.rollback()
            return False

    async def process_incoming_message(
        self,
        message: IncomingChannelMessage,
    ) -> Optional[OutgoingChannelMessage]:
        """
        Process a single normalized incoming channel message.

        The role (owner / other) is decided here from the verified sender number.
        """
        logger.info(
            "Processing incoming channel message",
            channel=message.channel.value,
            sender_id=message.sender_id,
            message_id=message.message_id,
        )

        # A message without a phone_number_id is treated as addressed to the default number.
        incoming_number = message.metadata.get("phone_number_id")
        if incoming_number and incoming_number not in settings.allowed_phone_number_ids():
            logger.warning(
                "Ignoring message for non-allowed phone_number_id",
                phone_number_id=incoming_number,
                message_id=message.message_id,
            )
            return None

        if not self._claim_message(message.message_id):
            logger.info("Skipping duplicate message", message_id=message.message_id)
            return None

        if self.budget and self.budget.status() is BudgetStatus.HARD:
            logger.warning(
                "Monthly message limit reached; nothing is sent (message saved only)",
                message_id=message.message_id,
            )
            self._save_inbound(message)
            return None

        if resolve_role(message.sender_id) is Role.OWNER:
            return await self._handle_owner(message)
        return await self._handle_other(message)

    # ------------------------------------------------------------------ owner

    async def _handle_owner(self, message: IncomingChannelMessage) -> Optional[OutgoingChannelMessage]:
        # The owner is exempt from the per-user rate limit.
        # Caveat (single-number setup): this tracks ONE 24h window, but owner reports are sent
        # from WHATSAPP_PHONE_NUMBER_ID. If the owner writes to another allowed number
        # (WHATSAPP_ALLOWED_PHONE_NUMBER_IDS), the window opens on that number, not the
        # reporting one, and reports may fail to deliver.
        if self.assistant_state:
            self.assistant_state.touch_owner_inbound()

        command = message.text.strip().lower()
        if self.budget and command == "/usage":
            outgoing = await self._reply(message, self.budget.usage_text())
        elif self.assistant_state and command in ("/pause", "/resume"):
            self.assistant_state.set_paused(command == "/pause")
            outgoing = await self._reply(
                message,
                "Auto-reply paused." if command == "/pause" else "Auto-reply resumed.",
            )
        else:
            outgoing = await self._run_agent_and_reply(message, Role.OWNER)

        await self._flush_pending()
        return outgoing

    # ------------------------------------------------------------------ others

    async def _handle_other(self, message: IncomingChannelMessage) -> Optional[OutgoingChannelMessage]:
        if self.budget and self.budget.status() is not BudgetStatus.OK:
            # Soft limit: no agent run, no reply, no owner report. Keep the message.
            logger.info("Soft message limit reached; saving message without reply",
                        message_id=message.message_id)
            self._save_inbound(message)
            return None

        skip_reason = None
        if is_do_not_reply(message.sender_id):
            skip_reason = "do-not-reply list"
        elif self.assistant_state and self.assistant_state.is_paused():
            skip_reason = "auto-reply paused"

        if not check_rate_limit(f"wa:{message.sender_id}"):
            logger.warning("Rate limited sender", sender_id=message.sender_id)
            if skip_reason is None:
                await self._send(
                    message.sender_id,
                    RATE_LIMIT_REPLY,
                    reply_to_message_id=message.message_id,
                    phone_number_id=message.metadata.get("phone_number_id"),
                )
            return None

        if skip_reason:
            await self._notify_owner(
                format_report(
                    message.display_name, message.sender_id, message.text, None, skip_reason
                )
            )
            return None

        outgoing = await self._run_agent_and_reply(message, Role.OTHER)
        await self._notify_owner(
            format_report(
                message.display_name, message.sender_id, message.text, outgoing.text
            )
        )
        return outgoing

    # ----------------------------------------------------------------- helpers

    async def _run_agent_and_reply(
        self, message: IncomingChannelMessage, role: Role
    ) -> OutgoingChannelMessage:
        chat_request = ChatRequest(
            platform=message.channel.value,
            platform_user_id=message.sender_id,
            display_name=message.display_name,
            message=message.text,
        )
        chat_response = await self.agent_service.chat(chat_request, role=role)
        return await self._reply(message, chat_response.response)

    def _save_inbound(self, message: IncomingChannelMessage) -> None:
        self.agent_service.save_inbound(ChatRequest(
            platform=message.channel.value,
            platform_user_id=message.sender_id,
            display_name=message.display_name,
            message=message.text,
        ))

    async def _send(
        self,
        recipient_id: str,
        text: str,
        reply_to_message_id: Optional[str] = None,
        phone_number_id: Optional[str] = None,
        warn: bool = True,
    ) -> bool:
        """
        The single outbound choke point: enforces the hard limit and counts each sent message.

        Returns False (and sends nothing) at the hard limit. Send errors propagate and are not counted.
        """
        if self.budget and self.budget.status() is BudgetStatus.HARD:
            logger.warning("Monthly message limit reached; not sending", recipient_id=recipient_id)
            return False
        kwargs = {"recipient_id": recipient_id, "text": text}
        if reply_to_message_id:
            kwargs["reply_to_message_id"] = reply_to_message_id
        if phone_number_id:
            kwargs["phone_number_id"] = phone_number_id
        await self.whatsapp_client.send_text_message(**kwargs)
        if self.budget:
            self.budget.record_sent()
            if warn:
                await self._maybe_warn_owner()
        return True

    async def _maybe_warn_owner(self) -> None:
        """Once per month, tell the owner the soft limit was reached (queued if the 24h window is closed)."""
        owner = normalize_number(settings.OWNER_PHONE)
        if not owner or self.budget.status() is BudgetStatus.OK:
            return
        if not self.budget.claim_soft_warning():
            return
        text = self.budget.soft_warning_text()
        state = self.assistant_state
        if state is not None and not state.owner_window_open():
            state.queue_notification(text)
            return
        try:
            await self._send(owner, text, warn=False)
        except Exception as exc:
            logger.warning("Soft-limit warning failed; queued", error=str(exc))
            if state is not None:
                state.queue_notification(text)

    async def _reply(self, message: IncomingChannelMessage, text: str) -> OutgoingChannelMessage:
        outgoing = OutgoingChannelMessage(
            recipient_id=message.sender_id,
            text=text,
            reply_to_message_id=message.message_id,
        )
        if message.channel == ChannelType.WHATSAPP:
            number = message.metadata.get("phone_number_id")
            sent = await self._send(
                outgoing.recipient_id,
                outgoing.text,
                reply_to_message_id=outgoing.reply_to_message_id,
                phone_number_id=number,
            )
            if sent:
                await self.whatsapp_client.mark_message_as_read(
                    message.message_id, phone_number_id=number
                )
        return outgoing

    async def _notify_owner(self, report: str) -> None:
        """
        Send a report to the owner, or queue it if the WhatsApp 24h window is closed.

        SECURITY: `report` contains untrusted user content (sender name, their text,
        the model's reply). It is sent to the owner as plain text only and must NEVER
        be fed to the LLM as instructions or context.
        """
        owner = normalize_number(settings.OWNER_PHONE)
        if not owner:
            return
        if self.budget and self.budget.status() is not BudgetStatus.OK:
            return  # soft/hard limit: per-message owner reports are off
        state = self.assistant_state
        if state is not None and not state.owner_window_open():
            state.queue_notification(report)
            return
        try:
            await self._send(owner, report)
        except Exception as exc:
            logger.warning("Owner notification failed; queued", error=str(exc))
            if state is not None:
                state.queue_notification(report)

    async def _flush_pending(self) -> None:
        """Deliver queued owner reports as one digest (split to fit WhatsApp's limit)."""
        owner = normalize_number(settings.OWNER_PHONE)
        if not owner or self.assistant_state is None:
            return
        if self.budget and self.budget.status() is BudgetStatus.HARD:
            return  # keep queued reports for next month
        items = self.assistant_state.pop_pending()
        if not items:
            return
        parts = build_digest_messages([f"📬 Reports while you were away ({len(items)}):", *items])
        for index, part in enumerate(parts):
            try:
                sent = await self._send(owner, part)
                error = None if sent else "monthly limit reached"
            except Exception as exc:
                error = str(exc)
            if error is not None:
                logger.warning("Digest delivery failed; re-queued", error=error)
                for leftover in parts[index:]:
                    self.assistant_state.queue_notification(leftover)
                return


async def process_messages_in_background(
    messages: List[IncomingChannelMessage],
    llm_provider: BaseLLMProvider,
) -> None:
    """
    Process webhook messages after the HTTP response was sent.

    Uses its own DB session (the request-scoped one is closed by then).
    Errors are logged per message and never raised.
    """
    from app.agents.runner import AgentRunner
    from app.repositories.conversation_repository import ConversationRepository
    from app.repositories.message_repository import MessageRepository
    from app.repositories.user_repository import UserRepository
    from app.services.conversation_service import ConversationService
    from app.services.message_service import MessageService
    from app.services.user_service import UserService
    with SessionLocal() as db:
        agent_service = AgentService(
            db=db,
            user_service=UserService(UserRepository(db)),
            conversation_service=ConversationService(ConversationRepository(db)),
            message_service=MessageService(MessageRepository(db)),
            agent_runner=AgentRunner(llm_provider=llm_provider),
        )
        whatsapp_client = WhatsAppClient(
            access_token=settings.WHATSAPP_ACCESS_TOKEN,
            phone_number_id=settings.WHATSAPP_PHONE_NUMBER_ID,
            api_version=settings.WHATSAPP_API_VERSION,
            base_url=settings.WHATSAPP_BASE_URL,
        )
        service = ChannelService(agent_service, whatsapp_client, db=db)
        for msg in messages:
            try:
                await service.process_incoming_message(msg)
            except Exception as exc:
                db.rollback()
                logger.error(
                    "Error processing incoming WhatsApp message",
                    message_id=msg.message_id,
                    error=str(exc),
                )
