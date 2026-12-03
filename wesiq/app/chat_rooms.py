"""
Chat room helpers shared by the WebSocket consumer (app/consumers.py) and the native API (app/api/views.py).

Every conversation is a ChatRoom: a 1-on-1 DM is a room with is_group = False and exactly two members, a group
chat is a room with is_group = True. DM messages still fill Chat.receiver, so the website's chat pages (which
query sender / receiver) keep working.
"""

import io
import secrets

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from PIL import Image, ImageOps

from .models import Chat, ChatPoll, ChatPollOption, ChatPollVote, ChatRoom, ChatRoomMember, FollowRelation, Users
from .security import validate_uploaded_image

MAX_GROUP_NAME_LENGTH = ChatRoom._meta.get_field("name").max_length # 100
MAX_GROUP_MEMBERS = 50 # Including The Creator
MAX_GROUP_AVATAR_SIZE = 10 * 1000 * 1000 # Upload Limit (The Stored Photo Is Resized)
GROUP_AVATAR_DIMENSION = 512 # The Stored Photo Fits Into 512 x 512

MAX_POLL_QUESTION_LENGTH = ChatPoll._meta.get_field("question").max_length # 255
MAX_POLL_OPTION_LENGTH = ChatPollOption._meta.get_field("text").max_length # 100
MIN_POLL_OPTIONS = 2
MAX_POLL_OPTIONS = 8

class GroupChatError(ValueError):
    pass

class GroupAdminRequiredError(GroupChatError):
    pass

# Function For Get The Channel Group Name Of A Room
def room_group_name(room_id):
    return f"chat_room_{room_id}"

# Function For Format A Username As "@username" (Website Usernames Already Start With "@", App Usernames Don't)
def format_handle(username):
    return f"@{(username or '').lstrip('@')}"

# Function For Get (Or Create) The DM Room Of Two Users
def get_or_create_dm_room(user_a, user_b):
    if user_a.id == user_b.id:
        raise GroupChatError(_("Nemôžete si písať sami so sebou."))

    with transaction.atomic():
        chat_room = ChatRoom.objects.filter(is_group = False, members__user = user_a).filter(members__user = user_b).order_by("id").first()

        if chat_room:
            return chat_room

        chat_room = ChatRoom.objects.create(is_group = False, created_by = user_a)

        ChatRoomMember.objects.bulk_create([
            ChatRoomMember(room = chat_room, user = user_a, role = "member"),
            ChatRoomMember(room = chat_room, user = user_b, role = "member"),
        ])

        # Older DM Messages (Sent Before Rooms Existed) Move Into The Room
        Chat.objects.filter(room__isnull = True).filter(
            Q(sender = user_a, receiver = user_b) | Q(sender = user_b, receiver = user_a)
        ).update(room = chat_room)

        return chat_room

# Function For Get The Other Member Of A DM Room
def get_dm_partner(room, user):
    if room.is_group:
        return None

    member = ChatRoomMember.objects.filter(room = room).exclude(user = user).select_related("user").first()
    return member.user if member else None

# Function For Mark A Room As Changed (Sorts The Chat List) And As Read For The Sender
def touch_room(room, reader = None):
    now = timezone.now()
    ChatRoom.objects.filter(id = room.id).update(updated_at = now)

    if reader is not None:
        ChatRoomMember.objects.filter(room = room, user = reader).update(last_read_at = now)

# Function For Get The Users The Actor May Put Into A Group (Active Accounts; Private Accounts Only When The Actor Follows Them, Same Rule As DMs)
def get_addable_users(actor, user_ids):
    followed_ids = FollowRelation.objects.filter(from_user = actor, status = "accepted").values_list("to_user_id", flat = True)

    return list(
        Users.objects.filter(id__in = user_ids, account_status = "OK")
        .exclude(id = actor.id)
        .filter(Q(private_account = False) | Q(id__in = followed_ids))
        .order_by("id")
    )

# Function For Clean A List Of User IDs From The Request
def clean_user_ids(raw_ids):
    if not isinstance(raw_ids, list):
        raise GroupChatError(_("Vyberte aspoň jedného používateľa."))

    try:
        user_ids = list(dict.fromkeys(int(one_id) for one_id in raw_ids)) # Keeps The Order, Drops Duplicates

    except (TypeError, ValueError):
        raise GroupChatError(_("Vyberte aspoň jedného používateľa."))

    if not user_ids:
        raise GroupChatError(_("Vyberte aspoň jedného používateľa."))

    return user_ids

# Function For The Text Of A "Members Added" System Message
def added_members_text(actor, added_users):
    handles = ", ".join(format_handle(user.username) for user in added_users)

    if len(added_users) == 1:
        return _("%(actor)s pridal používateľa %(users)s") % {"actor": format_handle(actor.username), "users": handles}

    return _("%(actor)s pridal používateľov %(users)s") % {"actor": format_handle(actor.username), "users": handles}

# Function For Save A System Message (Shown As A Centered Caption In The Chat)
def create_system_message(room, actor, text):
    system_message = Chat.objects.create(room = room, sender = actor, message_type = "system", content = text)
    touch_room(room, reader = actor)
    return system_message

# Function For Create A Group Chat (The Creator Becomes Its Admin)
def create_group_chat(creator, name, raw_member_ids):
    name = name.strip() if isinstance(name, str) else ""

    if not name:
        raise GroupChatError(_("Zadajte názov skupiny."))

    if len(name) > MAX_GROUP_NAME_LENGTH:
        raise GroupChatError(_("Názov skupiny je príliš dlhý."))

    member_ids = [one_id for one_id in clean_user_ids(raw_member_ids) if one_id != creator.id]

    if not member_ids:
        raise GroupChatError(_("Vyberte aspoň jedného používateľa."))

    if len(member_ids) + 1 > MAX_GROUP_MEMBERS:
        raise GroupChatError(_("Skupina môže mať najviac %(count)s členov.") % {"count": MAX_GROUP_MEMBERS})

    members = get_addable_users(creator, member_ids)

    if len(members) != len(member_ids):
        raise GroupChatError(_("Niektorých používateľov nie je možné pridať do skupiny."))

    with transaction.atomic():
        room = ChatRoom.objects.create(is_group = True, name = name, created_by = creator)

        ChatRoomMember.objects.bulk_create(
            [ChatRoomMember(room = room, user = creator, role = "admin")] +
            [ChatRoomMember(room = room, user = member, role = "member") for member in members]
        )

        system_message = create_system_message(room, creator, _("%(actor)s vytvoril skupinu %(name)s") % {"actor": format_handle(creator.username), "name": name})
        system_message.added_users = members

    return room, system_message

# Function For Add Members To A Group Chat (Any Member Can Add People)
def add_group_members(actor, room, raw_user_ids):
    if not room.is_group:
        raise GroupChatError(_("Do súkromnej konverzácie nie je možné pridávať ľudí."))

    if not ChatRoomMember.objects.filter(room = room, user = actor).exists():
        raise PermissionError("Not a member of the room.")

    existing_ids = set(ChatRoomMember.objects.filter(room = room).values_list("user_id", flat = True))
    user_ids = [one_id for one_id in clean_user_ids(raw_user_ids) if one_id not in existing_ids]

    if not user_ids:
        raise GroupChatError(_("Vybraní používatelia už sú v skupine."))

    if len(existing_ids) + len(user_ids) > MAX_GROUP_MEMBERS:
        raise GroupChatError(_("Skupina môže mať najviac %(count)s členov.") % {"count": MAX_GROUP_MEMBERS})

    added_users = get_addable_users(actor, user_ids)

    if len(added_users) != len(user_ids):
        raise GroupChatError(_("Niektorých používateľov nie je možné pridať do skupiny."))

    with transaction.atomic():
        ChatRoomMember.objects.bulk_create([ChatRoomMember(room = room, user = user, role = "member") for user in added_users])
        system_message = create_system_message(room, actor, added_members_text(actor, added_users))

    system_message.added_users = added_users
    return added_users, system_message

# Function For Get The Actor's Membership In A Group (Only Admins May Manage It)
def require_group_admin(actor, room):
    if not room.is_group:
        raise GroupChatError(_("Súkromnú konverzáciu nie je možné upravovať."))

    membership = ChatRoomMember.objects.filter(room = room, user = actor).first()

    if not membership:
        raise PermissionError("Not a member of the room.")

    if membership.role != "admin":
        raise GroupAdminRequiredError(_("Túto akciu môže vykonať iba admin skupiny."))

    return membership

# Function For Remove A Member From A Group (Admins Only; Other Admins And The Admin Themself Can't Be Removed This Way)
def remove_group_member(actor, room, raw_user_id):
    require_group_admin(actor, room)

    try:
        user_id = int(raw_user_id)

    except (TypeError, ValueError):
        raise GroupChatError(_("Používateľ nie je členom skupiny."))

    if user_id == actor.id:
        raise GroupChatError(_("Seba zo skupiny odstrániť nemôžete."))

    membership = ChatRoomMember.objects.filter(room = room, user_id = user_id).select_related("user").first()

    if not membership:
        raise GroupChatError(_("Používateľ nie je členom skupiny."))

    if membership.role == "admin":
        raise GroupChatError(_("Admina skupiny nie je možné odstrániť."))

    removed_user = membership.user

    with transaction.atomic():
        membership.delete()
        system_message = create_system_message(room, actor, _("%(actor)s odstránil používateľa %(user)s") % {"actor": format_handle(actor.username), "user": format_handle(removed_user.username)})

    system_message.removed_user_ids = [removed_user.id]
    return removed_user, system_message

# Function For Turn An Uploaded Image Into The Stored Group Photo (Upright, Max 512 x 512, JPEG)
def process_group_avatar(uploaded_file):
    validate_uploaded_image(uploaded_file, max_size = MAX_GROUP_AVATAR_SIZE) # Raises ValidationError For Anything That Isn't A Real Image

    try:
        with Image.open(uploaded_file) as image:
            image = ImageOps.exif_transpose(image) # Phones Store The Rotation In EXIF
            image.thumbnail((GROUP_AVATAR_DIMENSION, GROUP_AVATAR_DIMENSION))

            if image.mode != "RGB":
                image = image.convert("RGB")

            output = io.BytesIO()
            image.save(output, format = "JPEG", quality = 85, optimize = True)

    except (OSError, Image.DecompressionBombError):
        raise ValidationError("File is not a valid image.")

    return ContentFile(output.getvalue())

# Function For Set Or Remove The Group Photo (Admins Only)
def change_group_avatar(actor, room, uploaded_file):
    require_group_admin(actor, room)

    new_avatar = process_group_avatar(uploaded_file) if uploaded_file else None
    old_avatar_name = room.avatar.name if room.avatar else None

    if not new_avatar and not old_avatar_name:
        raise GroupChatError(_("Skupina nemá fotku."))

    with transaction.atomic():
        if new_avatar:
            room.avatar.save(f"{room.id}_{secrets.token_hex(8)}.jpg", new_avatar, save = False) # Random Name, So Clients Never Show A Cached Old Photo

        else:
            room.avatar = None

        room.save(update_fields = ["avatar", "updated_at"])

        text = _("%(actor)s zmenil fotku skupiny") if new_avatar else _("%(actor)s odstránil fotku skupiny")
        system_message = create_system_message(room, actor, text % {"actor": format_handle(actor.username)})

    # The Old File Goes Only After The New One Is Saved
    if old_avatar_name:
        try:
            room.avatar.storage.delete(old_avatar_name)

        except Exception:
            pass

    system_message.room_avatar_changed = True
    return system_message

# Function For The Data Of A Room Member
def serialize_member(member):
    user = member.user
    subscription = getattr(user, "subscription", None)

    return {
        "id": user.id,
        "username": user.username,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "profile_picture_name": user.profile_picture_name,
        "subscription": {"is_active": subscription.is_active} if subscription else None,
        "role": member.role,
    }

# Function For The Data Of A Room (Header, Group Info)
def serialize_room(room, user):
    members = list(ChatRoomMember.objects.filter(room = room).select_related("user__subscription").order_by("joined_at", "id"))
    my_member = next((member for member in members if member.user_id == user.id), None)

    return {
        "id": room.id,
        "is_group": room.is_group,
        "name": room.name,
        "avatar": room.avatar.url if room.avatar else None,
        "created_by_id": room.created_by_id,
        "my_role": my_member.role if my_member else None,
        "members_count": len(members),
        "members": [serialize_member(member) for member in members],
    }

# Function For The Live Event Of A System Message
def system_event(room, system_message):
    return {
        "type": "system", # Calls ChatConsumer.system
        "room_id": room.id,
        "message_id": system_message.id,
        "message": system_message.content,
        "formatted_time": system_message.formatted_time,
        "sender_id": system_message.sender_id,
        "added_users": [{"id": user.id, "username": user.username, "profile_picture_name": user.profile_picture_name} for user in getattr(system_message, "added_users", [])],
        "removed_user_ids": getattr(system_message, "removed_user_ids", []),
        "avatar_changed": getattr(system_message, "room_avatar_changed", False),
        "avatar": room.avatar.url if room.avatar else None,
    }

# Function For Send A System Message To Everyone Connected To The Room (A Failing Channel Layer Must Not Undo The Saved Change)
def broadcast_system_message(room, system_message):
    channel_layer = get_channel_layer()

    if channel_layer is None:
        return False

    try:
        async_to_sync(channel_layer.group_send)(room_group_name(room.id), system_event(room, system_message))
        return True

    except Exception:
        return False

# Function For The Quoted Preview Of The Message Being Replied To (Same Shape In The WebSocket And The Native API)
def serialize_reply_preview(reply_on):
    if reply_on is None:
        return None

    return {
        "id": reply_on.id,
        "message_type": reply_on.message_type,
        "content": reply_on.content,
        "has_attachments": bool(reply_on.attachments.all()), # Uses The Prefetch Cache When Present

        "sender": {
            "id": reply_on.sender.id,
            "username": reply_on.sender.username
        } if reply_on.sender else None
    }

# ---------- Polls (Group Chats Only) ----------

# Function For Clean The Poll From The Request (Returns None When Anything Is Invalid)
def clean_poll_input(raw_question, raw_options, raw_allow_multiple):
    if not isinstance(raw_question, str) or not isinstance(raw_options, list) or not isinstance(raw_allow_multiple, bool):
        return None

    question = raw_question.strip()

    if not question or len(question) > MAX_POLL_QUESTION_LENGTH:
        return None

    if not MIN_POLL_OPTIONS <= len(raw_options) <= MAX_POLL_OPTIONS:
        return None

    options = []

    for raw_option in raw_options:
        if not isinstance(raw_option, str):
            return None

        option = raw_option.strip()

        if not option or len(option) > MAX_POLL_OPTION_LENGTH:
            return None

        options.append(option)

    # Two Identical Answers Would Split The Votes
    if len({option.casefold() for option in options}) != len(options):
        return None

    return question, options, raw_allow_multiple

# Function For Save The Poll And Its Options For An Already Created Poll Message
def create_poll_for_chat(chat, question, options, allow_multiple):
    poll = ChatPoll.objects.create(chat = chat, question = question, allow_multiple = allow_multiple)
    ChatPollOption.objects.bulk_create([ChatPollOption(poll = poll, text = text, order = index) for index, text in enumerate(options)])
    return poll

# Function For Get A Poll With Everything serialize_poll Reads
def get_poll_with_votes(poll_id):
    return ChatPoll.objects.prefetch_related("options__votes").get(id = poll_id)

# Function For Vote For An Option, Or Take The Vote Back When The User Already Voted For It (Returns False When The Poll Is Closed Or The Option Isn't In It)
def toggle_poll_vote(poll, option_id, user):
    with transaction.atomic():
        poll = ChatPoll.objects.select_for_update().get(id = poll.id) # Two Taps At Once Can't Leave Two Votes In A Single-Choice Poll

        if poll.is_closed:
            return False

        option = ChatPollOption.objects.filter(id = option_id, poll = poll).first()

        if option is None:
            return False

        deleted, _deleted_per_model = ChatPollVote.objects.filter(option = option, user = user).delete()

        if deleted:
            return True

        if not poll.allow_multiple:
            ChatPollVote.objects.filter(option__poll = poll, user = user).delete() # A Single-Choice Vote Moves To The New Option

        ChatPollVote.objects.create(option = option, user = user)

    return True

# Function For The Data Of A Poll (Same Shape In The WebSocket And The Native API; Needs options__votes Prefetched)
def serialize_poll(poll):
    options = list(poll.options.all())
    voter_ids_per_option = [[vote.user_id for vote in option.votes.all()] for option in options]

    return {
        "id": poll.id,
        "question": poll.question,
        "allow_multiple": poll.allow_multiple,
        "is_closed": poll.is_closed,
        "total_voters": len({user_id for voter_ids in voter_ids_per_option for user_id in voter_ids}), # People, Not Votes (A Multiple-Choice Voter Counts Once)

        "options": [
            {
                "id": option.id,
                "text": option.text,
                "votes_count": len(voter_ids),
                "voter_ids": voter_ids
            }

            for option, voter_ids in zip(options, voter_ids_per_option)
        ]
    }

# Function For Get The Poll Of A Poll Message (None For Other Messages Or A Poll Without Its Data)
def get_chat_poll(chat):
    if chat.message_type != "poll":
        return None

    return getattr(chat, "poll", None) # The Reverse One-To-One Raises (An AttributeError Subclass) When It's Missing

# Function For The Chat List Preview Of A Poll Message
def poll_preview_text(chat):
    poll = get_chat_poll(chat)

    if poll is None or chat.sender is None:
        return chat.content

    return f"{chat.sender.username}: 📊 {poll.question}"
