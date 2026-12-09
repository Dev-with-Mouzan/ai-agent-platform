from typing import List, Optional

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas.chat import ChatRequest
from app.channels.schemas import ChannelType, IncomingChannelMessage, OutgoingChannelMessage
from app.channels.whatsapp.client import WhatsAppClient
from app.core.rate_limit import check_rate_limit
from app.database.models.processed_message import ProcessedMessage
from app.database.session import SessionLocal
from app.llm.providers.base import BaseLLMProvider
from app.services.agent_service import AgentService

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
        Process a single normalized incoming channel message through the AI platform pipeline.

        Args:
            message: Provider-independent incoming message model.

        Returns:
            Optional[OutgoingChannelMessage]: Response message dispatched to recipient.
        """
        logger.info(
            "Processing incoming channel message",
            channel=message.channel.value,
            sender_id=message.sender_id,
            message_id=message.message_id,
        )

        chat_request = ChatRequest(
            platform=message.channel.value,
            platform_user_id=message.sender_id,
            display_name=message.display_name,
            message=message.text,
        )

        if not self._claim_message(message.message_id):
            logger.info("Skipping duplicate message", message_id=message.message_id)
            return None

        if not check_rate_limit(f"wa:{message.sender_id}"):
            logger.warning("Rate limited sender", sender_id=message.sender_id)
            await self.whatsapp_client.send_text_message(
                recipient_id=message.sender_id,
                text=RATE_LIMIT_REPLY,
                reply_to_message_id=message.message_id,
            )
            return None

        logger.info("Calling AgentService")
        
        # Call AI core (AgentService)
        chat_response = await self.agent_service.chat(chat_request)
        
        logger.info(
            "AgentService returned",
            response=chat_response.response,
        )
        
        outgoing_msg = OutgoingChannelMessage(
            recipient_id=message.sender_id,
            text=chat_response.response,
            reply_to_message_id=message.message_id,
        )
        
        logger.info(
            "Sending WhatsApp reply",
            recipient=outgoing_msg.recipient_id,
        )

        # Dispatch according to channel
        if message.channel == ChannelType.WHATSAPP:
            await self.whatsapp_client.send_text_message(
                recipient_id=outgoing_msg.recipient_id,
                text=outgoing_msg.text,
                reply_to_message_id=outgoing_msg.reply_to_message_id,
            )
            # Mark incoming message as read asynchronously
            await self.whatsapp_client.mark_message_as_read(message.message_id)

        logger.info("WhatsApp send completed")

        logger.info(
            "Successfully processed and delivered channel response",
            channel=message.channel.value,
            recipient_id=outgoing_msg.recipient_id,
        )

        return outgoing_msg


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
    from app.core.config import settings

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
