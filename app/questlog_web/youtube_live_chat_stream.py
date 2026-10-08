"""Minimal gRPC client for YouTube ``liveChatMessages.streamList``.

Google publishes the streaming API as a protobuf service, but does not ship a
Python client for it.  Building the small descriptor at import time keeps the
checked-in integration limited to the fields QuestLog actually consumes and
avoids committing generated source for message types the arena never reads.
"""

from __future__ import annotations

from contextlib import contextmanager

import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory


YOUTUBE_LIVE_CHAT_TARGET = "dns:///youtube.googleapis.com:443"
STREAM_LIST_METHOD = (
    "/youtube.api.v3.V3DataLiveChatMessageService/StreamList"
)


def _field(message, name, number, field_type, *, label=None, type_name=None):
    value = message.field.add()
    value.name = name
    value.number = number
    value.type = field_type
    value.label = label or descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
    if type_name:
        value.type_name = type_name


def _message_classes():
    file_descriptor = descriptor_pb2.FileDescriptorProto(
        name="questlog_youtube_stream_list.proto",
        package="youtube.api.v3",
        syntax="proto2",
    )

    request = file_descriptor.message_type.add()
    request.name = "LiveChatMessageListRequest"
    _field(request, "live_chat_id", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(request, "page_token", 99, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(
        request,
        "part",
        100,
        descriptor_pb2.FieldDescriptorProto.TYPE_STRING,
        label=descriptor_pb2.FieldDescriptorProto.LABEL_REPEATED,
    )

    text_details = file_descriptor.message_type.add()
    text_details.name = "LiveChatTextMessageDetails"
    _field(text_details, "message_text", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)

    super_chat = file_descriptor.message_type.add()
    super_chat.name = "LiveChatSuperChatDetails"
    _field(super_chat, "amount_micros", 1, descriptor_pb2.FieldDescriptorProto.TYPE_UINT64)
    _field(super_chat, "currency", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(super_chat, "amount_display_string", 3, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(super_chat, "user_comment", 4, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(super_chat, "tier", 5, descriptor_pb2.FieldDescriptorProto.TYPE_UINT32)

    super_sticker = file_descriptor.message_type.add()
    super_sticker.name = "LiveChatSuperStickerDetails"
    _field(super_sticker, "amount_micros", 1, descriptor_pb2.FieldDescriptorProto.TYPE_UINT64)
    _field(super_sticker, "currency", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(super_sticker, "amount_display_string", 3, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(super_sticker, "tier", 4, descriptor_pb2.FieldDescriptorProto.TYPE_UINT32)

    sponsor = file_descriptor.message_type.add()
    sponsor.name = "LiveChatNewSponsorDetails"
    _field(sponsor, "member_level_name", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(sponsor, "is_upgrade", 2, descriptor_pb2.FieldDescriptorProto.TYPE_BOOL)

    milestone = file_descriptor.message_type.add()
    milestone.name = "LiveChatMemberMilestoneChatDetails"
    _field(milestone, "member_level_name", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(milestone, "member_month", 2, descriptor_pb2.FieldDescriptorProto.TYPE_UINT32)
    _field(milestone, "user_comment", 3, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)

    gifting = file_descriptor.message_type.add()
    gifting.name = "LiveChatMembershipGiftingDetails"
    _field(gifting, "gift_memberships_count", 1, descriptor_pb2.FieldDescriptorProto.TYPE_INT32)
    _field(gifting, "gift_memberships_level_name", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)

    gift_received = file_descriptor.message_type.add()
    gift_received.name = "LiveChatGiftMembershipReceivedDetails"
    _field(gift_received, "member_level_name", 1, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(gift_received, "gifter_channel_id", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(gift_received, "associated_membership_gifting_message_id", 3, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)

    snippet = file_descriptor.message_type.add()
    snippet.name = "LiveChatMessageSnippet"
    _field(snippet, "type", 1, descriptor_pb2.FieldDescriptorProto.TYPE_INT32)
    _field(snippet, "live_chat_id", 201, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(snippet, "author_channel_id", 301, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(snippet, "published_at", 4, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(snippet, "display_message", 16, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(
        snippet,
        "text_message_details",
        19,
        descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
        type_name=".youtube.api.v3.LiveChatTextMessageDetails",
    )
    for field_name, number, type_name in (
        ("super_chat_details", 27, "LiveChatSuperChatDetails"),
        ("super_sticker_details", 28, "LiveChatSuperStickerDetails"),
        ("new_sponsor_details", 29, "LiveChatNewSponsorDetails"),
        ("member_milestone_chat_details", 30, "LiveChatMemberMilestoneChatDetails"),
        ("membership_gifting_details", 31, "LiveChatMembershipGiftingDetails"),
        ("gift_membership_received_details", 32, "LiveChatGiftMembershipReceivedDetails"),
    ):
        _field(
            snippet, field_name, number,
            descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
            type_name=f".youtube.api.v3.{type_name}",
        )

    author = file_descriptor.message_type.add()
    author.name = "LiveChatMessageAuthorDetails"
    _field(author, "channel_id", 10101, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(author, "display_name", 103, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(author, "is_chat_owner", 5, descriptor_pb2.FieldDescriptorProto.TYPE_BOOL)
    _field(author, "is_chat_sponsor", 6, descriptor_pb2.FieldDescriptorProto.TYPE_BOOL)
    _field(author, "is_chat_moderator", 7, descriptor_pb2.FieldDescriptorProto.TYPE_BOOL)

    message = file_descriptor.message_type.add()
    message.name = "LiveChatMessage"
    _field(message, "id", 101, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(
        message,
        "snippet",
        2,
        descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
        type_name=".youtube.api.v3.LiveChatMessageSnippet",
    )
    _field(
        message,
        "author_details",
        3,
        descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
        type_name=".youtube.api.v3.LiveChatMessageAuthorDetails",
    )

    response = file_descriptor.message_type.add()
    response.name = "LiveChatMessageListResponse"
    _field(response, "offline_at", 2, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(response, "next_page_token", 100602, descriptor_pb2.FieldDescriptorProto.TYPE_STRING)
    _field(
        response,
        "items",
        1007,
        descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE,
        label=descriptor_pb2.FieldDescriptorProto.LABEL_REPEATED,
        type_name=".youtube.api.v3.LiveChatMessage",
    )

    pool = descriptor_pool.DescriptorPool()
    pool.Add(file_descriptor)
    return (
        message_factory.GetMessageClass(pool.FindMessageTypeByName(
            "youtube.api.v3.LiveChatMessageListRequest"
        )),
        message_factory.GetMessageClass(pool.FindMessageTypeByName(
            "youtube.api.v3.LiveChatMessageListResponse"
        )),
    )


LiveChatMessageListRequest, LiveChatMessageListResponse = _message_classes()


def message_to_item(message):
    """Convert a streamed protobuf message to the existing REST-shaped input."""
    snippet = message.snippet
    author = message.author_details
    message_text = snippet.text_message_details.message_text
    type_names = {
        1: "textMessageEvent", 7: "newSponsorEvent",
        15: "superChatEvent", 16: "superStickerEvent",
        17: "memberMilestoneChatEvent", 18: "membershipGiftingEvent",
        19: "giftMembershipReceivedEvent",
    }
    item = {
        "id": message.id,
        "snippet": {
            "type": type_names.get(snippet.type, "unsupportedEvent"),
            "publishedAt": snippet.published_at,
            "displayMessage": snippet.display_message,
            "authorChannelId": snippet.author_channel_id,
            "textMessageDetails": {"messageText": message_text},
        },
        "authorDetails": {
            "channelId": author.channel_id,
            "displayName": author.display_name,
            "isChatOwner": bool(author.is_chat_owner),
            "isChatSponsor": bool(author.is_chat_sponsor),
            "isChatModerator": bool(author.is_chat_moderator),
        },
    }
    target = item["snippet"]
    if snippet.type == 15:
        details = snippet.super_chat_details
        target["superChatDetails"] = {
            "amountMicros": str(details.amount_micros),
            "currency": details.currency,
            "amountDisplayString": details.amount_display_string,
            "userComment": details.user_comment,
            "tier": int(details.tier),
        }
    elif snippet.type == 16:
        details = snippet.super_sticker_details
        target["superStickerDetails"] = {
            "amountMicros": str(details.amount_micros),
            "currency": details.currency,
            "amountDisplayString": details.amount_display_string,
            "tier": int(details.tier),
        }
    elif snippet.type == 7:
        details = snippet.new_sponsor_details
        target["newSponsorDetails"] = {
            "memberLevelName": details.member_level_name,
            "isUpgrade": bool(details.is_upgrade),
        }
    elif snippet.type == 17:
        details = snippet.member_milestone_chat_details
        target["memberMilestoneChatDetails"] = {
            "memberLevelName": details.member_level_name,
            "memberMonth": int(details.member_month),
            "userComment": details.user_comment,
        }
    elif snippet.type == 18:
        details = snippet.membership_gifting_details
        target["membershipGiftingDetails"] = {
            "giftMembershipsCount": int(details.gift_memberships_count),
            "giftMembershipsLevelName": details.gift_memberships_level_name,
        }
    elif snippet.type == 19:
        details = snippet.gift_membership_received_details
        target["giftMembershipReceivedDetails"] = {
            "memberLevelName": details.member_level_name,
            "gifterChannelId": details.gifter_channel_id,
            "associatedMembershipGiftingMessageId": details.associated_membership_gifting_message_id,
        }
    return item


@contextmanager
def live_chat_stream(access_token, live_chat_id, page_token=None, timeout=3300):
    """Yield Google's server-streamed live-chat response iterator."""
    credentials = grpc.ssl_channel_credentials()
    channel = grpc.secure_channel(YOUTUBE_LIVE_CHAT_TARGET, credentials)
    try:
        stream_list = channel.unary_stream(
            STREAM_LIST_METHOD,
            request_serializer=lambda value: value.SerializeToString(),
            response_deserializer=LiveChatMessageListResponse.FromString,
        )
        request = LiveChatMessageListRequest(
            live_chat_id=str(live_chat_id),
            part=["id", "snippet", "authorDetails"],
        )
        if page_token:
            request.page_token = str(page_token)
        responses = stream_list(
            request,
            metadata=(("authorization", f"Bearer {access_token}"),),
            timeout=max(30, int(timeout)),
        )
        yield responses
    finally:
        channel.close()
