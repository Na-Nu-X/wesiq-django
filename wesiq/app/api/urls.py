from django.urls import path
from . import views
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

urlpatterns = [
    # Authentication (JWT)
    
    path("token/", TokenObtainPairView.as_view(), name = "token_obtain_pair"),
    path("token/refresh/", TokenRefreshView.as_view(), name = "token_refresh"),

    # API (Native App)

    path("login/", views.login, name='login_url'),
    path("auth/google/", views.google_login, name = "google_login"),
    path("auth/apple/", views.apple_login, name = "apple_login"),
    path("register/", views.register, name = "register_url"),
    path("get-logged-in-user/", views.get_logged_in_user, name = "get_logged_in_user_url"),

    # Subscriptions (Google Play / App Store Through RevenueCat)
    path("revenuecat-webhook/", views.revenuecat_webhook, name = "revenuecat_webhook_url"),
    path("sync-subscription/", views.sync_subscription, name = "sync_subscription_url"),

    path("load-first-users/", views.load_first_users, name = "load_first_users_url"),
    path("search-users/", views.search_users, name = "search_users_url"),
    path("toggle-follow/", views.toggle_follow, name = "toggle_follow_url"),
    path("get-posts/", views.get_posts, name = "get_posts_url"),
    path("mark-post-as-seen/", views.mark_post_as_seen, name = "mark_post_as_seen_url"),
    path("update-video-watch-time/", views.update_video_watch_time, name = "native_update_video_watch_time_url"),
    path("stream-video/<int:user_id>/<int:media_id>/<path:filename>", views.stream_video, name = "native_stream_video_url"),
    path("toggle-post-like/", views.toggle_post_like, name = "toggle_post_like_url"),
    path("get-users-who-liked-post/", views.get_users_who_liked_post, name = "get_users_who_liked_post_url"),
    path("toggle-post-save/", views.toggle_post_save, name = "toggle_post_save_url"),
    path("report-post/", views.report_post, name = "report_post_url"),
    path("edit-post-settings/", views.edit_post_settings, name = "edit_post_settings_url"),
    path("delete-post/", views.delete_post, name = "delete_post_url"),
    path("get-post-comments/", views.get_post_comments, name = "get_post_comments_url"),
    path("add-comment/", views.add_comment, name = "add_comment_url"),
    path("toggle-post-comment-like/", views.toggle_post_comment_like, name = "toggle_post_comment_like_url"),
    path("report-post-comment/", views.report_post_comment, name = "report_post_comment_url"),
    path("delete-post-comment/", views.delete_post_comment, name = "delete_post_comment_url"),
    path("upload-post/", views.upload_post, name = "upload_post_url"),
    path("tag-user/", views.tag_user, name = "tag_user_url"),
    path("get-processing-posts/", views.get_processing_posts, name = "get_processing_posts_url"),
    path("get-upload-progress/<str:task_id>/", views.get_upload_progress, name = "get_upload_progress_url"),
    path("get-friends/", views.get_friends, name = "get_friends_url"),

    path("get-post/<str:post_id>/", views.get_post, name = "get_post_url"),

    path("get-training-plans/", views.get_training_plans, name = "get_training_plans_url"),
    path("get-activity/", views.get_activity, name = "get_activity_url"),
    path("get-weekly-activity/", views.get_weekly_activity, name = "get_weekly_activity_url"),
    path("get-official-tasks/", views.get_official_tasks, name = "get_official_tasks_url"),
    path("complete-official-task/", views.complete_official_task, name = "complete_official_task_url"),
    path("get-custom-tasks/", views.get_custom_tasks, name = "get_custom_tasks_url"),
    path("toggle-complete-custom-task/", views.toggle_complete_custom_task, name = "toggle_complete_custom_task_url"),
    path("add-custom-task/", views.add_custom_task, name = "add_custom_task_url"),
    path("delete-custom-task/", views.delete_custom_task, name = "delete_custom_task_url"),
    path("delete-completed-custom-tasks/", views.delete_completed_custom_tasks, name = "delete_completed_custom_tasks_url"),
    path("change-custom-tasks-order/", views.change_custom_tasks_order, name = "change_custom_tasks_order_url"),
    path("get-activity-history/", views.get_activity_history, name = "get_activity_history_url"),
    path("get-xp-boost/", views.get_xp_boost, name = "get_xp_boost_url"),
    path("use-xp-boost/", views.use_xp_boost, name = "use_xp_boost_url"),
    path("new-activity/", views.new_activity, name = "new_activity_url"),

    path("get-exercises/", views.get_exercises, name = "get_exercises_url"),
    path("manage-training-plan/", views.manage_training_plan, name = "manage_training_plan_url"),
    path("get-official-training-plans/", views.get_official_training_plans, name = "get_official_training_plans_url"),
    path("copy-training-plan/", views.copy_training_plan, name = "copy_training_plan_url"),

    path("get-profile/<str:username>/", views.get_profile, name = "get_profile_url"),
    path("remove-follower/", views.remove_follower, name = "remove_follower_url"),
    path("approve-follow-request/", views.approve_follow_request, name = "approve_follow_request_url"),
    path("reject-follow-request/", views.reject_follow_request, name = "reject_follow_request_url"),
    path("edit-account/", views.edit_account, name = "edit_account_url"),
    path("report-user/", views.report_user, name = "report_user_url"),
    path("suspend-user/", views.suspend_user, name = "suspend_user_url"),

    path("get-chats/", views.get_chats, name = "get_chats_url"),
    path("get-chat/<str:username>/", views.get_chat, name = "get_chat_url"),
    path("get-chat-room/<int:room_id>/", views.get_chat_room, name = "get_chat_room_url"),
    path("create-group-chat/", views.create_group_chat, name = "create_group_chat_url"),
    path("add-chat-room-members/", views.add_chat_room_members, name = "add_chat_room_members_url"),
    path("remove-chat-room-member/", views.remove_chat_room_member, name = "remove_chat_room_member_url"),
    path("change-chat-room-avatar/", views.change_chat_room_avatar, name = "change_chat_room_avatar_url"),
    path("toggle-mute-user/", views.toggle_mute_user, name = "toggle_mute_user_url"),
    path("get-chat-settings/", views.get_chat_settings, name = "get_chat_settings_url"),
    path("change-chat-background-image/", views.change_chat_background_image, name = "change_chat_background_image_url"),
    path("delete-chat-background-image/", views.delete_chat_background_image, name = "delete_chat_background_image_url"),
    path("send-chat-attachment/", views.send_chat_attachment, name = "send_chat_attachment_url"),
    path("send-voice-message/", views.send_voice_message, name = "send_voice_message_url"),

    path("get-articles/", views.get_articles, name = "get_articles_url"),

    path("get-article/<str:theme>/", views.get_article, name = "get_article_url"),
    path("get-article-comments/", views.get_article_comments, name = "get_article_comments_url"),
    path("add-article-rating/", views.add_article_rating, name = "add_article_rating_url"),
    path("add-article-comment/", views.add_article_comment, name = "add_article_comment_url"),
    path("toggle-article-comment-like/", views.toggle_article_comment_like, name = "toggle_article_comment_like_url"),
    path("report-article-comment/", views.report_article_comment, name = "report_article_comment_url"),
    path("delete-article-comment/", views.delete_article_comment, name = "delete_article_comment_url"),

    path("get-password-reset-code/", views.get_password_reset_code, name = "get_password_reset_code_url"),
    path("password-reset/", views.password_reset, name = "native_password_reset_url"),
]