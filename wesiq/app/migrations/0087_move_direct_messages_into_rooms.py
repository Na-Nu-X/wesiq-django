# Moves Every 1-on-1 Conversation Written Before Chat Rooms Existed Into Its Own DM Room,
# So The Room-Based Chat List And History Show It. Messages Keep Their Sender / Receiver.

from django.db import migrations
from django.db.models import Max, Q
from django.utils import timezone

def move_direct_messages_into_rooms(apps, schema_editor):
    Chat = apps.get_model("app", "Chat")
    ChatRoom = apps.get_model("app", "ChatRoom")
    ChatRoomMember = apps.get_model("app", "ChatRoomMember")

    pairs = set()

    for sender_id, receiver_id in Chat.objects.filter(room__isnull = True, sender__isnull = False, receiver__isnull = False).values_list("sender_id", "receiver_id").distinct():
        if sender_id != receiver_id: # Messages To Oneself Stay Without A Room
            pairs.add(tuple(sorted((sender_id, receiver_id))))

    now = timezone.now()

    for user_a_id, user_b_id in sorted(pairs):
        chat_room = ChatRoom.objects.filter(is_group = False, members__user_id = user_a_id).filter(members__user_id = user_b_id).order_by("id").first()

        if not chat_room:
            chat_room = ChatRoom.objects.create(is_group = False, created_by_id = user_a_id)

            ChatRoomMember.objects.bulk_create([
                ChatRoomMember(room = chat_room, user_id = user_a_id, role = "member", last_read_at = now),
                ChatRoomMember(room = chat_room, user_id = user_b_id, role = "member", last_read_at = now),
            ])

        messages = Chat.objects.filter(room__isnull = True).filter(
            Q(sender_id = user_a_id, receiver_id = user_b_id) | Q(sender_id = user_b_id, receiver_id = user_a_id)
        )

        last_message_time = messages.aggregate(last = Max("created_at"))["last"]
        messages.update(room = chat_room)

        # The Chat List Is Sorted By The Latest Activity (update() Skips auto_now)
        if last_message_time and (chat_room.updated_at is None or last_message_time > chat_room.updated_at):
            ChatRoom.objects.filter(id = chat_room.id).update(updated_at = last_message_time)

class Migration(migrations.Migration):

    dependencies = [
        ("app", "0086_chat_room"),
    ]

    operations = [
        migrations.RunPython(move_direct_messages_into_rooms, migrations.RunPython.noop),
    ]
