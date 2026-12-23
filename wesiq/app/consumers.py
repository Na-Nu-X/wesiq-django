import json
from app.templatetags.filters import article_image_version
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.db import database_sync_to_async
from .models import Users, Post, ChatRoom, ChatRoomMember, Chat, MessageReaction, ChatAttachment, VoiceMessage, MutedUser, Articles
from django.db import transaction
from rest_framework_simplejwt.tokens import AccessToken
from urllib.parse import parse_qs
from django.utils.translation import gettext as _
from django.db.models import Count, Q
from django.conf import settings
from django.http.request import validate_host
from urllib.parse import urlparse
from .security import visible_posts_q
from .chat_rooms import GroupChatError, get_dm_partner, get_or_create_dm_room, room_group_name, touch_room, serialize_reply_preview, clean_poll_input, create_poll_for_chat, get_poll_with_votes, toggle_poll_vote, serialize_poll
from django.db.models import Avg
from django.utils import timezone as django_timezone

MAX_MESSAGE_LENGTH = 250 # Defines The Maximum Message Length
MAX_EMOJI_LENGTH = 10 # Defines The Maximum Emoji Length
MAX_ATTACHMENTS_PER_MESSAGE = 10 # Defines The Maximum Attachments Per Message
REPLYABLE_ACTIONS = {"new", "send_attachment", "send_voice_message"} # Defines The Replyable Actions

# Function For Check The Origin Of A Cookie-Authenticated WebSocket (Cross-Site WebSocket Hijacking Protection)
def is_same_site_origin(scope):
    headers = dict(scope.get("headers", [])) # Gets The Headers
    origin = headers.get(b"origin") # Gets The Origin

    if not origin:
        return False

    host = urlparse(origin.decode("latin1")).hostname or "" # Gets The Host
    return validate_host(host, settings.ALLOWED_HOSTS)

# Function For Get The JWT Token From The Query String (Native App)
def get_query_token(scope):
    query_params = parse_qs(scope.get("query_string", b"").decode("utf-8")) # Gets The Query Params
    token_list = query_params.get("token") # Gets The Token List
    return token_list[0] if token_list else None

# Function For Get An Active User From The JWT Access Token (Native App)
@database_sync_to_async
def get_user_from_token(token_key):
    try:
        validated_token = AccessToken(token_key) # Validates Signature And Expiration
        return Users.objects.get(id = validated_token["user_id"], account_status = "OK")

    except Exception:
        return None

# Function For Get The Clean Text
def clean_text(value):
    if not isinstance(value, str):
        return None

    value = value.strip()

    if not value or len(value) > MAX_MESSAGE_LENGTH:
        return None

    return value

class ChatConsumer(AsyncWebsocketConsumer):
    # Function For Connect
    async def connect(self):
        self.sender = None
        self.room = None
        self.receiver = None # The Other Member Of A DM Room (None In Group Chats)

        # Cookie (Session) Auth Is Only Accepted From Our Own Origin, Otherwise Any Website Could Open The Socket With The Victim's Cookies
        if is_same_site_origin(self.scope):
            self.sender = await self.get_logged_in_user() # Gets The Sender (Logged In User) From The Session (Only On Web)

        # Gets The Sender (Logged In User) From The JWT Token (Native App)
        if not self.sender:
            token = get_query_token(self.scope) # Gets The JWT Token (Native App)

            if token:
                self.sender = await get_user_from_token(token) # Gets The Sender (Logged In User) From The JWT Token (Native App)

        # Closes The Connection
        if not self.sender:
            await self.close()
            return

        kwargs = self.scope["url_route"]["kwargs"]

        # Unified Room Connection For DMs And Groups (ws/chat/room/<room_id>/)
        if "room_id" in kwargs:
            self.room = await self.get_room_for_member(kwargs["room_id"])

        # Legacy 1-on-1 Connection (ws/chat/<username>/, Used By The Website And Older App Versions)
        elif "username" in kwargs:
            receiver = await self.get_user_by_username(kwargs["username"]) # Gets The Receiver

            if receiver:
                self.room = await self.get_or_create_dm_room(receiver)

        # Closes The Connection
        if not self.room:
            await self.close()
            return

        self.receiver = await self.get_dm_partner()
        self.room_group_name = room_group_name(self.room.id) # Unified Channel Group For Both DMs And Groups

        # Adds The Group
        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )

        await self.accept()

    # Function For Disconnect
    async def disconnect(self, close_code):
        if hasattr(self, "room_group_name"):
            await self.channel_layer.group_discard(
                self.room_group_name,
                self.channel_name
            )

    # Function For Receive The Events
    async def receive(self, text_data = None, bytes_data = None):
        # Malformed Input Must Not Crash The Consumer (An Unhandled Exception Closes The Socket)
        try:
            json_data = json.loads(text_data or "") # Gets The Received JSON Data

            if not isinstance(json_data, dict):
                return

            await self.handle_action(json_data)

        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            await self.send_error("invalid_payload")

        except (Post.DoesNotExist, Articles.DoesNotExist, Chat.DoesNotExist, PermissionError):
            await self.send_error("not_allowed")

    async def send_error(self, code):
        await self.send(text_data = json.dumps({"action": "error", "error": code}))

    # Function For Send A New Message To The Room And Notify The Members Who Didn't Mute The Sender
    async def broadcast_new_message(self, chat_id, formatted_time, message_type, notification_message, message = None, attachments = None, post = None, voice_message = None, article = None, reply_on = None, poll = None):
        recipient_ids = await self.get_notification_recipient_ids()

        for recipient_id in recipient_ids:
            # Sends Data To The Recipient's Notification Channel
            await self.channel_layer.group_send(
                f"user_{recipient_id}_notifications",

                {
                    "type": "new_message_notification", # Calls The Function "New Message Notification"
                    "chat_id": chat_id,
                    "room_id": self.room.id,
                    "is_group": self.room.is_group,
                    "room_name": self.room.name,
                    "message": notification_message,
                    "sender_id": self.sender.id,
                    "sender_username": self.sender.username,
                    "sender_profile_picture_name": self.sender.profile_picture_name
                }
            )

        # Sends Data Back To The Front-End
        await self.channel_layer.group_send(
            self.room_group_name,

            {
                "type": "new", # Calls The Function "New"
                "chat_id": chat_id,
                "room_id": self.room.id,
                "message_type": message_type,
                "reply_on": reply_on,
                "message": message,
                "attachments": attachments or [],
                "post": post,
                "voice_message": voice_message,
                "article": article,
                "poll": poll,
                "formatted_time": formatted_time,
                "sender_id": self.sender.id,
                "sender_username": self.sender.username,
                "sender_profile_picture_name": self.sender.profile_picture_name
            }
        )

    async def handle_action(self, json_data):
        action = json_data.get("action", "new") # Gets The Action (New By Default)

        # Someone Removed From A Group Can't Keep Using A Socket That Was Open Before
        if self.room.is_group and not await self.is_room_member():
            await self.send_error("not_allowed")
            return await self.close()

        # Optional Reply Target, It Must Be A Message Of This Same Conversation (Otherwise Any Message Could Be Quoted Into Any Room)
        reply_on = None
        reply_on_data = None

        if action in REPLYABLE_ACTIONS and json_data.get("reply_on") is not None:
            reply_on, reply_on_data = await self.get_reply_target(int(json_data["reply_on"]))

            if reply_on is None:
                return await self.send_error("invalid_reply")

        # New Message Action
        if action == "new":
            message = clean_text(json_data.get("message")) # Gets The Message (Non-Empty, Max 250 Characters)

            if message is None:
                return await self.send_error("invalid_message")

            new_chat = await self.save_message(message, reply_on) # Saves The Message

            await self.broadcast_new_message(new_chat.id, new_chat.formatted_time, "text", message, message = message, reply_on = reply_on_data)

        # Edit Message Action
        elif action == "edit":
            chat_id = int(json_data["chat_id"]) # Gets The Chat ID
            message = clean_text(json_data.get("message")) # Gets The Message

            if message is None:
                return await self.send_error("invalid_message")

            # Only Broadcasts When The Sender Really Edited Their Own Message (Otherwise Anyone Could Spoof An Edit Event)
            if not await self.edit_message(chat_id, message):
                return await self.send_error("not_allowed")

            await self.channel_layer.group_send(self.room_group_name, {"type": "edit", "chat_id": chat_id, "message": message})

        # Delete Message Action
        elif action == "delete":
            chat_id = int(json_data["chat_id"]) # Gets The Chat ID

            if not await self.delete_message(chat_id):
                return await self.send_error("not_allowed")

            await self.channel_layer.group_send(self.room_group_name, {"type": "delete", "chat_id": chat_id})

        # Adds The Message Reaction Action
        elif action == "add_reaction":
            chat_id = int(json_data["chat_id"]) # Gets The Chat ID
            emoji = json_data.get("emoji") # Gets The Emoji

            if not isinstance(emoji, str) or not emoji.strip() or len(emoji) > MAX_EMOJI_LENGTH:
                return await self.send_error("invalid_emoji")

            if not await self.add_reaction_to_message(chat_id, emoji):
                return await self.send_error("not_allowed")

            await self.channel_layer.group_send(self.room_group_name, {"type": "add_reaction", "chat_id": chat_id, "emoji": emoji, "emoji_sender_username": self.sender.username})

        # Removes The Message Reaction Action
        elif action == "remove_reaction":
            chat_id = int(json_data["chat_id"]) # Gets The Chat ID
            emoji = json_data.get("emoji") # Gets The Emoji

            if not isinstance(emoji, str):
                return await self.send_error("invalid_emoji")

            if not await self.remove_reaction_from_message(chat_id, emoji):
                return

            await self.channel_layer.group_send(self.room_group_name, {"type": "remove_reaction", "chat_id": chat_id, "emoji": emoji})

        # Mark As Read Message Action
        elif action == "mark_as_read":
            await self.mark_messages_as_read()

        # Send Attachment Action
        elif action == "send_attachment":
            attachment_ids = json_data.get("attachment_ids") # Gets The Attachment IDs

            if not isinstance(attachment_ids, list) or not attachment_ids or len(attachment_ids) > MAX_ATTACHMENTS_PER_MESSAGE:
                return await self.send_error("invalid_attachments")

            attachment_ids = [int(one_id) for one_id in attachment_ids]

            raw_message = json_data.get("message") # Gets The Message
            message = clean_text(raw_message) if raw_message else None

            if raw_message and message is None:
                return await self.send_error("invalid_message")

            new_chat = await self.save_attachments(message, attachment_ids, reply_on)

            if not new_chat:
                return await self.send_error("not_allowed")

            attachments_data = await self.get_attachments_data(new_chat) # Gets The Attachments Data

            await self.broadcast_new_message(new_chat.id, new_chat.formatted_time, "text", message or str(_("Nové prílohy")), message = message, attachments = attachments_data, reply_on = reply_on_data)

        # Share Post Action
        elif action == "share_post":
            post_id = str(json_data["post_id"]) # Gets The Post ID (Public ID)

            new_chat = await self.share_post(post_id) # Shares The Post (Raises Post.DoesNotExist If The Sender Can't See It)
            notification_message = str(_("Zdielaný príspevok od %(post_creator_username)s") % {"post_creator_username": new_chat["post"]["user"]["username"]})

            await self.broadcast_new_message(new_chat["id"], new_chat["formatted_time"], "post", notification_message, post = new_chat["post"])

        # Send Voice Message
        elif action == "send_voice_message":
            voice_message_id = json_data.get("voice_message_id") # Gets The Voice Message ID

            if not voice_message_id:
                return await self.send_error("invalid_attachments")

            new_chat = await self.save_voice_message(voice_message_id, reply_on)

            if not new_chat:
                return await self.send_error("not_allowed")

            voice_message_data = await self.get_voice_message_data(new_chat) # Gets The Voice Message Data

            await self.broadcast_new_message(new_chat.id, new_chat.formatted_time, "voice", str(_("Nová hlasová správa")), message = "", voice_message = voice_message_data, reply_on = reply_on_data)

        # Share Article Action
        elif action == "share_article":
            article_id = str(json_data["article_id"]) # Gets The Article ID

            new_chat = await self.share_article(article_id) # Shares The Article (Raises Articles.DoesNotExist For An Unknown Article)
            notification_message = str(_("Zdielaný článok: %(article_title)s") % {"article_title": new_chat["article"]["title"]})

            await self.broadcast_new_message(new_chat["id"], new_chat["formatted_time"], "article", notification_message, article = new_chat["article"])

        # Create Poll Action (Group Chats Only)
        elif action == "create_poll":
            if not self.room.is_group:
                return await self.send_error("not_allowed")

            cleaned_poll = clean_poll_input(json_data.get("question"), json_data.get("options"), json_data.get("allow_multiple", False))

            if cleaned_poll is None:
                return await self.send_error("invalid_poll")

            new_chat, poll_data = await self.save_poll(*cleaned_poll)

            await self.broadcast_new_message(new_chat.id, new_chat.formatted_time, "poll", f"📊 {poll_data['question']}", message = poll_data["question"], poll = poll_data)

        # Vote Poll Action (Tapping The Option The User Already Voted For Takes The Vote Back)
        elif action == "vote_poll":
            chat_id = int(json_data["chat_id"]) # Gets The Chat ID Of The Poll Message
            option_id = int(json_data["option_id"]) # Gets The Option ID

            poll_data = await self.vote_on_poll(chat_id, option_id)

            if poll_data is None:
                return await self.send_error("not_allowed")

            await self.channel_layer.group_send(self.room_group_name, {"type": "poll_updated", "chat_id": chat_id, "poll": poll_data})

    # Function For Send Data Of The New Message To The Front-End
    async def new(self, event):
        await self.send(text_data = json.dumps({
            "action": "new",
            "chat_id": event["chat_id"],
            "room_id": event.get("room_id"),
            "message_type": event.get("message_type", "text"),
            "reply_on": event.get("reply_on"),
            "message": event["message"],
            "content": event["message"],
            "attachments": event.get("attachments", []),
            "post": event.get("post", None),
            "voice_message": event.get("voice_message", None),
            "article": event.get("article", None),
            "poll": event.get("poll", None),
            "formatted_time": event["formatted_time"],
            "sender_id": event["sender_id"],
            "sender_username": event.get("sender_username"),
            "sender_profile_picture_name": event["sender_profile_picture_name"]
        }))

    # Function For Send A System Message (Members Added, Group Created) To The Front-End
    async def system(self, event):
        await self.send(text_data = json.dumps({
            "action": "system",
            "message_type": "system",
            "room_id": event["room_id"],
            "message_id": event["message_id"],
            "chat_id": event["message_id"],
            "message": event["message"],
            "content": event["message"],
            "formatted_time": event.get("formatted_time", ""),
            "sender_id": event.get("sender_id"),
            "added_users": event.get("added_users", []),
            "removed_user_ids": event.get("removed_user_ids", []),
            "avatar_changed": event.get("avatar_changed", False),
            "avatar": event.get("avatar")
        }))

        # A Removed Member Sees Why, Then Their Socket Closes
        if self.sender.id in event.get("removed_user_ids", []):
            await self.close()

    # Function For Send Data Of The Edited Message To The Front-End
    async def edit(self, event):
        await self.send(text_data = json.dumps({
            "action": "edit",
            "chat_id": event["chat_id"],
            "message": event["message"]
        }))

    # Function For Send Data Of The Deleted Message To The Front-End
    async def delete(self, event):
        await self.send(text_data = json.dumps({
            "action": "delete",
            "chat_id": event["chat_id"]
        }))

    # Function For Send Data Of The Added Message Reaction To The Front-End
    async def add_reaction(self, event):
        await self.send(text_data = json.dumps({
            "action": "add_reaction",
            "chat_id": event["chat_id"],
            "emoji": event["emoji"],
            "emoji_sender_username": event["emoji_sender_username"]
        }))

    # Function For Send Data Of The Removed Message Reaction To The Front-End
    async def remove_reaction(self, event):
        await self.send(text_data = json.dumps({
            "action": "remove_reaction",
            "chat_id": event["chat_id"],
            "emoji": event["emoji"]
        }))

    # Function For Send The New Votes Of A Poll To The Front-End
    async def poll_updated(self, event):
        await self.send(text_data = json.dumps({
            "action": "poll_updated",
            "chat_id": event["chat_id"],
            "poll": event["poll"]
        }))

    # ---------- Room ----------

    # Function For Get The Room If The Sender Is Its Member
    @database_sync_to_async
    def get_room_for_member(self, room_id):
        return ChatRoom.objects.filter(id = int(room_id), members__user = self.sender).first()

    # Function For Get The Information If The Sender Is Still A Member Of The Room
    @database_sync_to_async
    def is_room_member(self):
        return ChatRoomMember.objects.filter(room = self.room, user = self.sender).exists()

    # Function For Get (Or Create) The DM Room With The Receiver
    @database_sync_to_async
    def get_or_create_dm_room(self, receiver):
        try:
            return get_or_create_dm_room(self.sender, receiver)

        except GroupChatError:
            return None

    # Function For Get The Other Member Of A DM Room
    @database_sync_to_async
    def get_dm_partner(self):
        return get_dm_partner(self.room, self.sender)

    # Function For Get The Members To Notify (Everyone Except The Sender And Members Who Muted The Sender)
    @database_sync_to_async
    def get_notification_recipient_ids(self):
        muted_by_ids = MutedUser.objects.filter(muted_user = self.sender).values_list("user_id", flat = True)

        return list(
            ChatRoomMember.objects.filter(room = self.room)
            .exclude(user = self.sender)
            .exclude(user_id__in = muted_by_ids)
            .values_list("user_id", flat = True)
        )

    # Function For Save A Message Into The Room (DMs Keep Filling The Receiver For The Website)
    def create_chat(self, **fields):
        new_chat = Chat.objects.create(
            room = self.room,
            sender = self.sender,
            receiver = self.receiver,
            **fields
        )

        touch_room(self.room, reader = self.sender)
        return new_chat

    # Function For Get The Messages Of This Conversation Only (Room Messages And DM Messages Sent Before Rooms Existed)
    def conversation_messages(self):
        query = Q(room = self.room)

        if self.receiver:
            query |= Q(room__isnull = True) & (Q(sender = self.sender, receiver = self.receiver) | Q(sender = self.receiver, receiver = self.sender))

        return Chat.objects.filter(query).exclude(message_type = "system")

    # Function For Get The Message Being Replied To (Only From This Conversation) And Its Preview
    @database_sync_to_async
    def get_reply_target(self, reply_on_id):
        reply_on = self.conversation_messages().select_related("sender").prefetch_related("attachments").filter(id = reply_on_id).first()

        if reply_on is None:
            return None, None

        return reply_on, serialize_reply_preview(reply_on)

    # ---------- Data ----------

    @database_sync_to_async
    def get_attachments_data(self, chat):
        return [
            {
                "attachment_url": one_attachment.file.url,
                "attachment_thumbnail": one_attachment.thumbnail.url if one_attachment.thumbnail else None,
                "attachment_type": one_attachment.type,
                "original_filename": one_attachment.original_filename,
                "original_size": one_attachment.original_size,
                "compressed_size": one_attachment.compressed_size
            }

            for one_attachment in chat.attachments.all()
        ]

    @database_sync_to_async
    def get_voice_message_data(self, chat):
        voice_message = chat.voice_message.first() # Gets The Voice Message

        if not voice_message or not voice_message.file:
            return None

        return {
            "id": voice_message.id,
            "file": voice_message.file.name if voice_message.file else None,
            "duration": voice_message.duration,
            "waveform": voice_message.waveform or []
        }

    # Function For Get The Logged In User
    @database_sync_to_async
    def get_logged_in_user(self):
        try:
            session = self.scope.get("session", {}) # Gets The Session
            logged_in_user_id = session.get("logged_in_user_id") # Gets The Logged In User ID

            if logged_in_user_id:
                return Users.objects.get(id = logged_in_user_id, account_status = "OK") # Gets The Logged In User

        except Exception:
            return None

        return None

    # Function For Get The User By Username
    @database_sync_to_async
    def get_user_by_username(self, username):
        try:
            return Users.objects.get(username = username) # Gets The User

        except Users.DoesNotExist:
            try:
                return Users.objects.get(username = f"@{username.lstrip('@')}") # Gets The User (Fallback)

            except Users.DoesNotExist:
                return None

    # Function For Save The New Message
    @database_sync_to_async
    def save_message(self, content, reply_on = None):
        return self.create_chat(content = content, message_type = "text", reply_on = reply_on)

    # Function For Edit The Message
    @database_sync_to_async
    def edit_message(self, id, content):
        message_for_edit = self.conversation_messages().filter(id = id, sender = self.sender, post__isnull = True).exclude(message_type = "poll").first() # Gets The Message For Edit (Own Text Message In This Conversation; A Poll's Text Is Its Question)

        if not message_for_edit or message_for_edit.is_older_than_15_minutes:
            return False

        Chat.objects.filter(id = id, sender = self.sender).update(content = content, is_edited = True)
        return True

    # Function For Delete The Message
    @database_sync_to_async
    def delete_message(self, id):
        message_for_deletion = self.conversation_messages().filter(id = id, sender = self.sender).first() # Gets The Message For Deletion

        if not message_for_deletion or message_for_deletion.is_older_than_1_day:
            return False

        message_for_deletion.delete() # Deletes The Message
        return True

    # Function For Add The Reaction To Message
    @database_sync_to_async
    def add_reaction_to_message(self, chat_id, emoji):
        # Reactions Are Only Allowed On Messages Of This Conversation
        if not self.conversation_messages().filter(id = chat_id).exists():
            return None

        with transaction.atomic():
            # Gets All Of The Logged In User's Reactions To The Message
            user_reactions = MessageReaction.objects.filter(chat_id = chat_id, user = self.sender).order_by("created_at")

            # If The User Has Already Added Maximum Of 3 Reactions
            if user_reactions.count() >= 3:
                user_reactions.first().delete() # Deletes The Oldest Reaction

            return MessageReaction.objects.create(chat_id = chat_id, user = self.sender, emoji = emoji)

    # Function For Remove The Reaction From Message
    @database_sync_to_async
    def remove_reaction_from_message(self, chat_id, emoji):
        if not self.conversation_messages().filter(id = chat_id).exists():
            return False

        deleted, _deleted_per_model = MessageReaction.objects.filter(chat_id = chat_id, user = self.sender, emoji = emoji).delete()
        return deleted > 0

    # Function For Mark Messages As Read
    @database_sync_to_async
    def mark_messages_as_read(self):
        # Updates The Read Timestamp For The Current User In This Room (Works For Both DMs And Groups)
        ChatRoomMember.objects.filter(room = self.room, user = self.sender).update(last_read_at = django_timezone.now())

        # Keeps 1-on-1 Read Receipts Working (Including Older Messages Without A Room)
        if self.receiver:
            Chat.objects.filter(
                Q(room = self.room) | Q(room__isnull = True, sender = self.receiver),
                receiver = self.sender,
                is_read = False
            ).update(is_read = True)

    # Function For Save The Attachments
    @database_sync_to_async
    def save_attachments(self, content, attachment_ids, reply_on = None):
        with transaction.atomic():
            # Only The Sender's Own, Not Yet Sent Attachments (Previously Any Attachment ID Could Be Pulled Into Any Chat)
            chat_attachments = ChatAttachment.objects.select_for_update().filter(
                id__in = attachment_ids,
                sent_by = self.sender,
                chat__isnull = True
            )

            if chat_attachments.count() != len(set(attachment_ids)):
                return None

            new_chat_with_attachments = self.create_chat(content = content, message_type = "text", reply_on = reply_on)
            chat_attachments.update(chat = new_chat_with_attachments) # Saves The Updated Chat Attachments

        return new_chat_with_attachments # Returns The New Chat With Attachments

    # Function For Save The New Message With The Shared Post
    @database_sync_to_async
    def share_post(self, post_id):
        # The Sender Can Only Share Posts They Are Allowed To See (Followers-Only / Private Accounts)
        post = Post.objects.filter(visible_posts_q(self.sender.id)).distinct().get(public_id = post_id) # Gets The Post

        new_chat = self.create_chat(post = post, message_type = "post")

        # Gets The New Chat With Shared Post
        new_chat_with_shared_post = Chat.objects.select_related(
            "post",
            "post__user",
            "post__user__subscription"
        ).prefetch_related(
            "post__media"
        ).annotate(
            post_comments_amount = Count("post__comments", filter=~Q(post__comments__status = "hidden"), distinct = True)
        ).get(id = new_chat.id)

        post_media_list = list(new_chat_with_shared_post.post.media.all()) if new_chat_with_shared_post.post else [] # Gets The Post Media List
        first_post_media = post_media_list[0] if post_media_list else None # Gets The First Post Media

        # Creates Valid Format Of New Chat With Shared Post For JSON Response
        return {
            "id": new_chat_with_shared_post.id,
            "formatted_time": new_chat_with_shared_post.formatted_time,

            "post": {
                "id": new_chat_with_shared_post.post.public_id, # Public ID (Same As The REST API), Never The Internal Database ID

                "user": {
                    "id": new_chat_with_shared_post.post.user.id,
                    "username": new_chat_with_shared_post.post.user.username,
                    "profile_picture_name": new_chat_with_shared_post.post.user.profile_picture_name,

                    "subscription": {
                        "is_active": new_chat_with_shared_post.post.user.subscription.is_active
                    } if hasattr(new_chat_with_shared_post.post.user, "subscription") and new_chat_with_shared_post.post.user.subscription else None,
                },

                "description": new_chat_with_shared_post.post.description if new_chat_with_shared_post.post.description else None,
                "public_visibility": new_chat_with_shared_post.post.public_visibility,
                "allow_comments": new_chat_with_shared_post.post.allow_comments,
                "hide_likes": new_chat_with_shared_post.post.hide_likes,
                "likes": new_chat_with_shared_post.post.likes, # The Post Keeps Its Like Count In The "likes" Field
                "comments": getattr(new_chat_with_shared_post, "post_comments_amount", 0),
                "created_at": new_chat_with_shared_post.post.created_at.isoformat(),

                "media": {
                    "id": first_post_media.id,
                    "file": first_post_media.file.name if first_post_media.file else None,
                    "thumbnail": first_post_media.thumbnail.name if first_post_media.thumbnail else None,
                    "is_video": first_post_media.is_video
                } if first_post_media else None
            } if new_chat_with_shared_post.post else None
        }

    # Function For Save The Voice Message
    @database_sync_to_async
    def save_voice_message(self, voice_message_id, reply_on = None):
        with transaction.atomic():
            # Gets The Voice Message (Only The Sender's Own, Not Yet Sent One)
            voice_message = VoiceMessage.objects.select_for_update().filter(
                id = voice_message_id,
                sent_by = self.sender,
                chat__isnull = True
            ).first()

            if not voice_message:
                return None

            new_chat_voice_message = self.create_chat(message_type = "voice", reply_on = reply_on)

            voice_message.chat = new_chat_voice_message
            voice_message.save(update_fields = ["chat"]) # Saves The Updated Voice Message

        return new_chat_voice_message # Returns The New Chat With Voice Message

    # Function For Save The New Message With The Shared Article
    @database_sync_to_async
    def share_article(self, article_id):
        article = Articles.objects.get(id = int(article_id)) # Gets The Article

        new_chat = self.create_chat(article = article, message_type = "article")

        # Gets The New Chat With Shared Article
        new_chat_with_shared_article = Chat.objects.filter(
            id = new_chat.id
        ).select_related(
            "article"
        ).annotate(
            average_rating = Avg("article__articlerating__rating"),
        ).first()

        shared_article = new_chat_with_shared_article.article

        # Creates Valid Format Of New Chat With Shared Article For JSON Response
        return {
            "id": new_chat_with_shared_article.id,
            "formatted_time": new_chat_with_shared_article.formatted_time,

            "article": {
                "id": shared_article.id,
                "title": shared_article.title,
                "description": shared_article.description,
                "image_name": shared_article.image_name,
                "image_version": article_image_version(shared_article.image_name),
                "html_filename": shared_article.html_filename,
                "link": shared_article.link,
                "categories": shared_article.categories,
                "visitors": shared_article.visitors,
                "creation_time": shared_article.creation_time.isoformat() if shared_article.creation_time else None,
                "average_rating": new_chat_with_shared_article.average_rating
            }
        }

    # Function For Save A New Poll Message (The Question Is Also Its Text, So Reply Quotes Show It)
    @database_sync_to_async
    def save_poll(self, question, options, allow_multiple):
        with transaction.atomic():
            new_chat = self.create_chat(content = question, message_type = "poll")
            poll = create_poll_for_chat(new_chat, question, options, allow_multiple)

        return new_chat, serialize_poll(get_poll_with_votes(poll.id))

    # Function For Vote In A Poll Of This Conversation (Returns The New Poll Data, None When Voting Isn't Possible)
    @database_sync_to_async
    def vote_on_poll(self, chat_id, option_id):
        poll_message = self.conversation_messages().filter(id = chat_id, message_type = "poll").select_related("poll").first()
        poll = getattr(poll_message, "poll", None) if poll_message else None

        if poll is None or not toggle_poll_vote(poll, option_id, self.sender):
            return None

        return serialize_poll(get_poll_with_votes(poll.id))

class NotificationConsumer(AsyncWebsocketConsumer):
    @database_sync_to_async
    def get_logged_in_user(self):
        try:
            session = self.scope.get("session", {}) # Gets The Session
            logged_in_user_id = session.get("logged_in_user_id") # Gets The Logged In User ID

            # Falls Back To Django Authentication Only When Custom Session ID Is Missing
            if not logged_in_user_id:
                scope_user = self.scope.get("user")

                if scope_user and scope_user.is_authenticated:
                    logged_in_user_id = scope_user.pk

            # Only Returns An Active Account
            if logged_in_user_id:
                return Users.objects.filter(
                    id=logged_in_user_id,
                    account_status="OK"
                ).first()

        except Exception:
            return None

        return None

    # Function For Connect
    async def connect(self):
        self.user = None

        # Cookie (Session) Auth Is Only Accepted From Our Own Origin
        if is_same_site_origin(self.scope):
            self.user = await self.get_logged_in_user()

        if not self.user or not self.user.is_authenticated:
            token = get_query_token(self.scope) # Gets The User From The JWT Token (Native App)

            if token:
                self.user = await get_user_from_token(token) # Gets The User From The JWT Token (Native App)

        if not self.user or not self.user.is_authenticated:
            await self.close() # Closes The Connection
            return

        self.user_group_name = f"user_{self.user.id}_notifications" # Sets The User Group Name

        # Adds The Group
        await self.channel_layer.group_add(
            self.user_group_name,
            self.channel_name
        )

        await self.accept()

    # Function For Disconnect
    async def disconnect(self, close_code):
        if hasattr(self, "user_group_name"):
            await self.channel_layer.group_discard(
                self.user_group_name,
                self.channel_name
            )

    # Function For Send Data Of The New Message Notification To The Front-End
    async def new_message_notification(self, event):
        await self.send(text_data = json.dumps({
            "action": "new_message_notification",
            "chat_id": event["chat_id"],
            "room_id": event.get("room_id"),
            "is_group": event.get("is_group", False),
            "room_name": event.get("room_name"),
            "message": event["message"],
            "sender_id": event["sender_id"],
            "sender_username": event["sender_username"],
            "sender_profile_picture_name": event["sender_profile_picture_name"]
        }))
