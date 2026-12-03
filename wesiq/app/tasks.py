from pathlib import Path
from celery import shared_task
from django.utils import timezone
from datetime import timedelta
from app.models import Users, Reviews, Articles, Exercises, Activity, PostMedia, ChatAttachment, ChatSettings, RecordedActivityMedia
import os, shutil, io, subprocess, math, random, json, re, datetime
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import translation
from django.utils.translation import gettext as _
from django.core.cache import cache
from quickchart import QuickChart
from email.mime.image import MIMEImage
from django.db.models import Sum, Avg, Q
from django.db.models.functions import TruncDate
from django.core.files.base import ContentFile
from PIL import Image
from django.core.files import File
from django.core.files.storage import default_storage 
from django.db.models import F

# Functions

# Function For Capture The Message to The Logs
def captureMessage(message):
    with open(f"{settings.LOGS_DIR}/celery_tasks.log", mode = "a", encoding = "utf-8") as file:
        file.write(f"[{timezone.now().strftime("%d.%m. %Y %X %Z")}] - {message}\n")

# Function For Send Mail
def sendMail(
    user, 
    subject, 
    text_content, 
    html_content, 
    html_content_end, 
    html_content_middle = ""
):
    with translation.override(user.language):
        # Send Mail
        subject = f"Wesiq - {subject}"
        text_content = _("Ahoj %(username)s") % {"username": user.username} + f",\n{text_content}"
        sender = settings.DEFAULT_FROM_EMAIL # Sets The Sender (Wesiq <noreply@wesiq.com>)
        receiver = [user.email_address]
        html_content = f"""
            <h1>{_('Ahoj %(username)s') % {"username": user.username}},</h1>
            <p>{html_content}<p>
            <h1>{html_content_middle}</h1>
            <p>{html_content_end}<br>
            {_('Tím')} Wesiq.</p>
        """

        mail_message = EmailMultiAlternatives(subject, text_content, sender, receiver, reply_to=["support@wesiq.com"])
        mail_message.attach_alternative(html_content, "text/html")
        mail_message.send()

# Function For Send Weekly Report Mail
def sendWeeklyReportMail(user, activity_data):
    with translation.override(user.language):
        # Mail With No Activity Info
        if activity_data["average_activity_time"] == 0 and activity_data["previous_average_activity_time"] == 0:
            # Send Mail
            text_content = _("Ahoj %(username)s") % {"username": user.username} + ",\n" + _("V poslednej dobe sme nezaznamenali žiadnu aktivitu.") + "\n" + _("Začni týždeň s prvou aktivitou kliknutím na odkaz nižšie.") + "\n" + _("%(domain)s%(language)s/trening/" % {"domain": settings.DOMAIN_URL, "language": user.language} + "\n\n" + _("Tím") + "Wesiq.")

            html_content = f"""
                <h1>{_('Ahoj %(username)s') % {"first_name": user.username}},</h1>

                <p>{_('V poslednej dobe sme nezaznamenali žiadnu aktivitu.')}</p>

                <p>{_('Začni týždeň s prvou <a href="%(domain)s%(language)s/trening/" title="Začať tréning" target="_blank">aktivitou</a>.') % {"domain": settings.DOMAIN_URL, "language": user.language}}</p>

                <br>

                <img src='cid:weekly_chart'>
                <img src='cid:exercise_summary_chart'>

                <br>

                {_('Tím')} Wesiq.</p>
            """

        # Mail With No This Week's Activity Info
        elif activity_data["average_activity_time"] == 0 and activity_data["previous_average_activity_time"] > 0:
            # Send Mail
            text_content = _("Ahoj %(username)s") % {"username": user.username} + ",\n" + _("Minulý týždeň sme nezaznamenali žiadnu aktivitu.") + "\n" + _("Celkovo si dosiahol aktívneho času 0s - to je o 100%% horšie oproti predchádzajúcemu týždňu") + "\n" + _("Začni týždeň s prvou aktivitou kliknutím na odkaz nižšie.") + "\n" + _("%(domain)s%(language)s/trening/" % {"domain": settings.DOMAIN_URL, "language": user.language} + "\n\n" + _("Tím") + "Wesiq.")

            html_content = f"""
                <h1>{_('Ahoj %(username)s') % {"username": user.username}},</h1>

                <p>{_('Minulý týždeň sme nezaznamenali žiadnu aktivitu.')}</p>

                <h1>{_('Celkovo si dosiahol aktívneho času <span style="color: #df3535">0s</span> - to je o <span style="color: #df3535">100%</span> horšie oproti predchádzajúcemu týždňu')}</h1>

                <p>{_('Začni týždeň s prvou <a href="%(domain)s%(language)s/trening/" title="Začať tréning" target="_blank">aktivitou</a>.') % {"domain": settings.DOMAIN_URL, "language": user.language}}</p>

                <br>

                <img src='cid:weekly_chart'>
                <img src='cid:exercise_summary_chart'>

                <br>

                {_('Tím')} Wesiq.</p>
            """

        # Mail With Activity Info
        else:
            # Send Mail
            text_content = _("Ahoj %(username)s") % {"username": user.username} + ",\n" + _("Pozri sa na svoj prehľad aktivít za posledný týždeň.") + "\n" + _("Tvoj najviac aktívny deň bol %(most_active_day)s s celkovým časom aktivity %(most_active_day_time)s") % {"most_active_day": activity_data["most_active_day"], "most_active_day_time": getMinimalistFormattedTime(activity_data["most_active_day_time"])} + "\n" + _("Priemerná aktivita trvala %(average_activity_time)s") % {"average_activity_time": getMinimalistFormattedTime(activity_data["average_activity_time"])} + "\n" + _("Celkovo si dosiahol aktívneho času %(total_activity_time)s - %(activity_percentage_improvement)s") % {"total_activity_time": getMinimalistFormattedTime(activity_data["total_activity_time"]), "activity_percentage_improvement": getAverageActivityTimeImprovementText(activity_data["activity_percentage_improvement"], False)} + "\n" + _("Celkovo si zaznamenal %(total_activity_amount)s aktivity") % {"total_activity_amount": activity_data["total_activity_amount"]} + "\n" + getFavoriteExerciseText(activity_data["favorite_exercise"], user.language, styled = False) + "\n" + _("Začni týždeň s prvou aktivitou kliknutím na odkaz nižšie.") + "\n" + _("%(domain)s%(language)s/trening/" % {"domain": settings.DOMAIN_URL, "language": user.language} + "\n\n" + _("Tím") + "Wesiq.")

            html_content = f"""
                <h1>{_('Ahoj %(username)s') % {"username": user.username}},</h1>

                <p>{_('Pozri sa na svoj prehľad aktivít za posledný týždeň.')}</p>

                <p>{_('Tvoj najviac aktívny deň bol <strong>%(most_active_day)s</strong> s celkovým časom aktivity <strong>%(most_active_day_time)s</strong>') % {"most_active_day": activity_data["most_active_day"], "most_active_day_time": getMinimalistFormattedTime(activity_data["most_active_day_time"])}}</p>

                <h1>{_('Priemerná aktivita trvala <span style="color: #52cf20">%(average_activity_time)s</span>') % {"average_activity_time": getMinimalistFormattedTime(activity_data["average_activity_time"])}}</h1>

                <h1>{_('Celkovo si dosiahol aktívneho času <span style="color: #52cf20">%(total_activity_time)s</span> - %(activity_percentage_improvement)s') % {"total_activity_time": getMinimalistFormattedTime(activity_data["total_activity_time"]), "activity_percentage_improvement": getAverageActivityTimeImprovementText(activity_data["activity_percentage_improvement"])}}</h1>

                <h1>{_('Celkovo si zaznamenal <span style="color: #52cf20">%(total_activity_amount)s</span> aktivity') % {"total_activity_amount": activity_data["total_activity_amount"]}}</h1>

                <p>{getFavoriteExerciseText(activity_data["favorite_exercise"], user.language)}</p>

                <p>{_('Začni týždeň s prvou <a href="%(domain)s%(language)s/trening/" title="Začať tréning" target="_blank">aktivitou</a>.') % {"domain": settings.DOMAIN_URL, "language": user.language}}</p>

                <br>

                <img src='cid:weekly_chart'>
                <img src='cid:exercise_summary_chart'>

                <br>

                {_('Tím')} Wesiq.</p>
            """

        subject = f"Wesiq - Tvoj týždenný prehľad"
        sender = settings.EMAIL_HOST_USER
        receiver = [user.email_address]

        mail_message = EmailMultiAlternatives(subject, text_content, sender, receiver)
        mail_message.attach_alternative(html_content, "text/html")

        # Attaches The Weekly Activity Chart Image if is Available
        if activity_data["weekly_activity_chart_data"]:
            image = MIMEImage(activity_data["weekly_activity_chart_data"])
            image.add_header("Content-ID", "<weekly_chart>")
            image.add_header(
                "Content-Disposition",
                "inline",
                filename = f"Wesiq - Weekly Report {timezone.now().date()}.png"
            )

            mail_message.attach(image)

        # Attaches The Weekly Training Plan Summary Chart Image if is Available
        if activity_data["weekly_training_plan_summary_chart_data"]:
            image = MIMEImage(activity_data["weekly_training_plan_summary_chart_data"])
            image.add_header("Content-ID", "<exercise_summary_chart>")
            image.add_header(
                "Content-Disposition", 
                "inline", 
                filename = f"Wesiq - Weekly Report {timezone.now().date()}.png"
            )

            mail_message.attach(image)

        mail_message.send()

# Function For Formatting Time
def getFormattedTime(unit = "seconds", elapsed_seconds = 0, leading_zero = False):
    # Formats Seconds
    if(unit == "seconds"):
        result = math.floor(elapsed_seconds % 60) # Number Value Of Elapsed Seconds
        return f"{result:02d}" if leading_zero else result # Returns Formatted Style Of Elapsed Seconds If Format Parameter Is Set As True

    # Formats Minutes
    if(unit == "minutes"):
        result = (math.floor(elapsed_seconds / 60) % 60) # Number Value Of Elapsed Minutes
        return f"{result:02d}" if leading_zero else result # Returns Formatted Style Of Elapsed Minutes If Format Parameter Is Set As True

    # Formats Minutes
    if(unit == "hours"):
        result = (math.floor(elapsed_seconds / 3600) % 60) # Number Value Of Elapsed Hours
        return f"{result:02d}" if leading_zero else result # Returns Formatted Style Of Elapsed Hours If Format Parameter Is Set As True

    else: return "00" if leading_zero else "0" # Default Values

# Function For Formatting Time To Minimalist Format
def getMinimalistFormattedTime(elapsed_time):
    # For Example Converts 3600 To 1h
    result = ""

    result += f"{getFormattedTime("hours", elapsed_time)}h " if getFormattedTime("hours", elapsed_time) != 0 else ""
    result += f"{getFormattedTime("minutes", elapsed_time)}m " if getFormattedTime("minutes", elapsed_time) != 0 else ""
    result += f"{getFormattedTime("seconds", elapsed_time)}s" if getFormattedTime("seconds", elapsed_time) != 0 else "0s"

    return result

# Function For Get User's Weekly Activity Data
def getWeeklyActivityData(user, weeks_before = 0):
    today = timezone.now().date() # Gets Today's Date
    end_date = today - timedelta(days = (weeks_before * 7) + 1) # End Date
    start_date = end_date - timedelta(days = 6) # Start Date

    # Gets Weekly Activity From Today's Date To Previous 7th Day And Counts Activity Elapsed Times For Each Date
    weekly_activity = (
        Activity.objects
        .filter(
            user_id = user.id,
            end_time__date__range = [start_date, end_date] # Every Date Between Those (Total of 7 Days)
        )
        .annotate(day = TruncDate("end_time"))
        .values("day")
        .annotate(total_elapsed_time = Sum("elapsed_time"))
    )

    # Creates Dictionary From Weekly Activity
    weekly_activity_dictionary = {
        one_day["day"]: one_day["total_elapsed_time"]
        for one_day in weekly_activity
    }

    with translation.override(user.language):
        weekday_labels = [_("PO"), _("UT"), _("ST"), _("ŠT"), _("PI"), _("SO"), _("NE")] # Weekday Labels For Each Day

    weekly_activity_data = [] # Gets Final Results Of Weekly Activity Days And Elapsed Time For Each Day (For Example: [{'day': 'ŠT', 'total_elapsed_time': 2872}, {'day': 'PI', 'total_elapsed_time': 1451}, {'day': 'SO', 'total_elapsed_time': 825}, {'day': 'NE', 'total_elapsed_time': 639}, {'day': 'PO', 'total_elapsed_time': 2104}, {'day': 'UT', 'total_elapsed_time': 2555}, {'day': 'ST', 'total_elapsed_time': 3000}])

    # Fills And Sorts Result From The Oldest Date To Today's Date
    for i in range(6, -1, -1):
        day = end_date - timedelta(days = i)
        label = weekday_labels[day.weekday()]

        weekly_activity_data.append({
            "day": label,
            "total_elapsed_time": weekly_activity_dictionary.get(day, 0)
        })

    return weekly_activity_data

# Function For Get Weekly Training Plan Summary
def getWeeklyTrainingPlanSummaryData(user_id, weeks_before = 0, amount = 5):
    today = timezone.now().date() # Gets Today's Date
    end_date = today - timedelta(days = (weeks_before * 7) + 1) # End Date
    start_date = end_date - timedelta(days = 6) # Start Date

    # Gets Weekly Training Plan Summary Values
    weekly_training_plan_summary_data = Activity.objects.filter(
        user_id = user_id,
        end_time__date__range = [start_date, end_date] # Every Date Between Those (Total of 7 Days)
    ).exclude(training_plan_summary__isnull = True).values("training_plan_summary")

    result_dict = {}

    for one_activity in weekly_training_plan_summary_data:
        for one_item in one_activity["training_plan_summary"]:
            exercise = one_item["exercise"]
            elapsed_time = one_item["elapsed_time"]

            if exercise not in result_dict:
                result_dict[exercise] = 0

            result_dict[exercise] += elapsed_time

    result = [
        {"color": randomColor(128, 255), "exercise": exercise, "elapsed_time": elapsed_time}
        for exercise, elapsed_time in result_dict.items()
    ]

    result.sort(key = lambda x: x["elapsed_time"], reverse = True) # Sorts The Exercises by The Longest Elapsed Time

    return result[:amount] # Gets Only The Amount of Exercises by Entered Value

# Function For Get Total Amount of Recorded Activity of the User
def getTotalActivityAmount(user_id, weeks_before = 0):
    today = timezone.now().date() # Gets Today's Date
    end_date = today - timedelta(days = (weeks_before * 7) + 1) # End Date
    start_date = end_date - timedelta(days = 6) # Start Date

    # Counts Amount Of User's Activity
    total_activity_amount = Activity.objects.filter(
        user_id = user_id,
        end_time__date__range = [start_date, end_date] # Every Date Between Those (Total of 7 Days)
    ).count()

    return total_activity_amount

# Function For Getting Average Activity Time Improvement Text
def getAverageActivityTimeImprovementText(activity_percentage_improvement, styled = True):
    if activity_percentage_improvement > 0:
        if styled:
            return _("to je o <span style='color: #52cf20'>%(value)s%%</span> lepšie oproti predchádzajúcemu týždňu") % {"value": round(activity_percentage_improvement)}

        else:
            return _("to je o %(value)s%% lepšie oproti predchádzajúcemu týždňu") % {"value": round(activity_percentage_improvement)}
        
    else:
        if styled:
            return _("to je o <span style='color: #df3535'>%(value)s%%</span> horšie oproti predchádzajúcemu týždňu") % {"value": abs(round(activity_percentage_improvement))}

        else:
            return _("to je o %(value)s%% horšie oproti predchádzajúcemu týždňu") % {"value": abs(round(activity_percentage_improvement))}

# Function For Getting Favorite Exercise Text Text
def getFavoriteExerciseText(favorite_exercise, language, styled = True):
    if favorite_exercise:
        if styled:
            favorite_exercise_text = _('Tvoj obľúbený cvik týždňa bol <span style="color: %(color)s">%(exercise)s</span>') % {"color": favorite_exercise["color"],"exercise": favorite_exercise["exercise"]}

        else:
            favorite_exercise_text = _('Tvoj obľúbený cvik týždňa bol %(exercise)s') % {"exercise": favorite_exercise["exercise"]}

    else:
        if styled:
            favorite_exercise_text = _('Vytvor si <a href="%(domain)s%(language)s/my-training-plans/?create" title="Vytvoriť tréningový plán" target="_blank">tréningový plán</a> pre získanie viac štatistík.') % {"domain": settings.DOMAIN_URL, "language": language}

        else:
            favorite_exercise_text = _('Vytvor si tréningový plán kliknutím na href="%(domain)s%(language)s/my-training-plans/?create pre získanie viac štatistík.') % {"domain": settings.DOMAIN_URL, "language": language}

    return favorite_exercise_text

# Function To Set Theme Of Bars In The Chart Based On Values
def setBarTheme(data):
    bar_theme = {
        "background_color": [],
        "border_color": [],
        "border_width": []
    }
    
    for value in data:
        if value != 0:
            # Sets Bar Theme To Green
            bar_theme["background_color"].append("rgb(195, 240, 175)")
            bar_theme["border_color"].append("#52cf20")
            bar_theme["border_width"].append(1)

        else:
            # Sets Bar Theme To Red
            bar_theme["background_color"].append("#df3535")
            bar_theme["border_color"].append("#df3535")
            bar_theme["border_width"].append(0)

    return bar_theme

# Function For Generate Random Color In The Specific Range
def randomColor(from_ = 0, to = 255):
    return f"rgb({random.randint(from_, to)},{random.randint(from_, to)},{random.randint(from_, to)})"

@shared_task
def modelsWarmUp():
    reviews = list(Reviews.objects.filter(status = "approved").order_by("-creation_time")) # Gets All Approved Reviews

    # Gets All Articles
    articles = list(
        Articles.objects.all().annotate(
            average_rating = Avg("articlerating__rating"),
        ).order_by(
            F("html_filename").desc(nulls_last = True), 
            "-creation_time"
        )
    )

    exercises = list(Exercises.objects.all().order_by("exercise")) # Gets All Exercises
    
    cache.set("cached_reviews", reviews, timeout = settings.CACHE_TTL) # Caches Reviews
    cache.set("cached_articles", articles, timeout = settings.CACHE_TTL) # Caches Articles
    cache.set("cached_exercises", exercises, timeout = settings.CACHE_TTL) # Caches Exercises

    # Sets Message
    message = "Redis Cache With Models Has Been Updated"
    captureMessage(message)
    return message

@shared_task(name = "app.tasks.cleanupSuspendedUsers")
def cleanupSuspendedUsers():
    # Gets Users From Database Which Are Suspended And Their Last Login Is Older Than 30 Days Or Suspension Time Is Older Than 7 Days
    users_for_deletion = Users.objects.filter(
        account_status = "suspended"
    ).filter(
        Q(last_login__lt = timezone.now() - timedelta(days = 30)) |
        Q(suspension_time__lt = timezone.now() - timedelta(days = 7))
    )
    
    users_for_deletion_count = users_for_deletion.count() # Gets Amount Of Users For Deletion
    
    if users_for_deletion_count > 0:
        users_with_profile_picture = users_for_deletion.exclude(profile_picture_name__in = ["", None]) # Gets Users With Profile Picture

        # Deletes Profile Picture Files (A Missing File Must Not Abort The Whole Cleanup, Otherwise It Would Fail Forever)
        for user in users_with_profile_picture:
            path = os.path.join(settings.MEDIA_ROOT, f"images/{str(user.id)}")

            try:
                os.remove(os.path.join(path, os.path.basename(user.profile_picture_name)))

                # Deletes The Whole Folder If There Are No Files
                if os.path.isdir(path) and len(os.listdir(path)) == 0:
                    shutil.rmtree(path)

            except OSError as error:
                captureMessage(f"Could Not Delete Profile Picture Of User {user.id}: {error}")

        # Send Mail
        for user in users_for_deletion:
            try:
                sendMail(
                    user,
                    _("Odstránenie účtu"), # Subject
                    _("oznamujeme vám, že váš používateľský účet bol trvalo odstránený. Opätovné prihlásenie do pôvodného účtu už nie je možné.\n\n%(domain)s%(language)s/registracia/\n\nAk by ste sa chceli v budúcnosti vrátiť, budeme radi, ak si vytvoríte nový.\nTím Wesiq.") % {"domain": settings.DOMAIN_URL, "language": user.language}, # Text Content
                    _('oznamujeme vám, že váš používateľský účet bol trvalo odstránený. Opätovné prihlásenie do pôvodného účtu už nie je možné.'), # HTML Content
                    _('Ak by ste sa chceli v budúcnosti vrátiť, budeme radi, ak si <a href="%(domain)s%(language)s/registracia/" title="Vytvoriť účet" target="_blank">vytvoríte nový</a>.') % {"domain": settings.DOMAIN_URL, "language": user.language} # End Of HTML Content
                )

            except Exception as error:
                captureMessage(f"Could Not Send Account Deletion Mail To User {user.id}: {error}")

        users_for_deletion.delete() # Deletes Users

        # Sets Message
        message = f"{users_for_deletion_count} Suspended User Has Been Deleted" if users_for_deletion_count == 1 else f"{users_for_deletion_count} Suspended Users Has Been Deleted"
        captureMessage(message)
        return message

    # Sets Message
    message = "No Suspended Users Has Been Deleted"
    captureMessage(message)
    return message

@shared_task(name = "app.tasks.cleanupUnverifiedUsers")
def cleanupUnverifiedUsers():
    # Gets Users From Database Which Are Unverified And Their Creation Time Is Older Than 1 Days
    users_for_deletion = Users.objects.filter(
        account_status = "unverified",
        creation_time__lt = timezone.now() - timedelta(days = 1)
    )
    
    users_for_deletion_count = users_for_deletion.count() # Gets Amount Of Users For Deletion
    
    if users_for_deletion_count > 0:
        users_for_deletion.delete() # Deletes Users

        # Sets Message
        message = f"{users_for_deletion_count} Unverified User Has Been Deleted" if users_for_deletion_count == 1 else f"{users_for_deletion_count} Unverified Users Has Been Deleted"
        captureMessage(message)
        return message

    # Sets Message
    message = "No Unverified Users Has Been Deleted"
    captureMessage(message)
    return message

LOG_RETENTION_DAYS = 730 # 24 Months, Matches The Retention Period Stated In The Privacy Policy
LOG_ENTRY_DATE_PATTERN = re.compile(r"^\[(\d{2})\.(\d{2})\. (\d{4}) ") # Start Of Every Entry Written By "captureError", "captureLogin" And "captureMessage" (E.g. "[19.11. 2026 19:15:26 UTC] - ...")

# Function For Remove The Entries Older Than The Cutoff From One Log File (Indented Lines Belong To The Entry Above Them)
def pruneLogFile(path, cutoff_date):
    with open(path, mode = "rb") as file:
        content = file.read()

    kept_lines = []
    removed_entries = 0
    is_keeping = True # Lines Before The First Dated Entry Are Kept

    for line in content.decode("utf-8", errors = "replace").splitlines(keepends = True):
        match = LOG_ENTRY_DATE_PATTERN.match(line)

        if match:
            day, month, year = (int(value) for value in match.groups())

            try:
                is_keeping = datetime.date(year, month, day) >= cutoff_date

            except ValueError:
                is_keeping = True # Keeps Entries With An Unexpected Date

            if not is_keeping:
                removed_entries += 1

        if is_keeping:
            kept_lines.append(line)

    if removed_entries == 0:
        return 0

    temporary_path = f"{path}.tmp"

    with open(temporary_path, mode = "w", encoding = "utf-8") as file:
        file.write("".join(kept_lines))

    # Copies Entries The Views Appended While The File Was Being Pruned (They Write Without Any Lock)
    with open(path, mode = "rb") as file:
        file.seek(len(content))
        appended = file.read()

    if appended:
        with open(temporary_path, mode = "ab") as file:
            file.write(appended)

    shutil.copymode(path, temporary_path)
    os.replace(temporary_path, path) # Swaps The Files Atomically

    return removed_entries

@shared_task(name = "app.tasks.cleanupOldLogs")
def cleanupOldLogs():
    cutoff_date = (timezone.now() - timedelta(days = LOG_RETENTION_DAYS)).date() # Gets The Oldest Date That Is Kept
    removed_entries = 0

    for path in Path(settings.LOGS_DIR).glob("*.log"):
        try:
            removed_entries += pruneLogFile(path, cutoff_date)

        except OSError as error:
            captureMessage(f"Log File {path.name} Couldn't Be Pruned: {error}")

    # Sets Message
    message = f"{removed_entries} Old Log Entries Have Been Deleted" if removed_entries != 1 else "1 Old Log Entry Has Been Deleted"
    captureMessage(message)
    return message

@shared_task(name = "app.tasks.cleanupRejectedReviews")
def cleanupRejectedReviews():
    one_week_ago = timezone.now() - timedelta(days = 7) # Gets The 1 Week Ago Time

    # Gets And Deletes The Denied Reviews Which Are Older Than 1 Week
    rejected_reviews = Reviews.objects.filter(
        status = "denied",
        rejection_time__lt = one_week_ago
    ).delete()

    rejected_reviews_count = rejected_reviews[0]
    
    # Sets Message
    message = f"{rejected_reviews_count} Denied Review Older Than 1 Week Has Been Deleted" if rejected_reviews_count == 1 else f"{rejected_reviews_count} Denied Reviews Older Than 1 Week Have Been Deleted"
    captureMessage(message)
    return message

@shared_task(name = "app.tasks.weeklyReport")
def weeklyReport():
    users = Users.objects.filter(account_status = "OK") # Gets All Users With Valid Account Status (Was Hard-Coded To A Single Test User)

    for user in users:
        # Weekly Activity Chart

        weekly_activity_data = getWeeklyActivityData(user) # Gets The Weekly Activity Data

        # Extracts Data From Weekly Activity Data
        bar_chart_labels = [one_item["day"] for one_item in weekly_activity_data] # Gets Days As Labels
        bar_chart_data = [one_item["total_elapsed_time"] for one_item in weekly_activity_data] # Gets Total Elapsed Time For Each Day As Data

        # Generates The Weekly Activity Chart Image
        bar_chart = QuickChart()

        bar_chart.version = "3"
        bar_chart.width = 500
        bar_chart.height = 250
        bar_chart.device_pixel_ratio = 2.0
        bar_chart.background_color = "transparent"

        bar_chart.config = f"""{{
            type: "bar",

            data: {{
                labels: {json.dumps(bar_chart_labels)},

                datasets: [{{
                    data: {json.dumps(bar_chart_data)},
                    borderRadius: 0,
                    minBarLength: 2,
                    backgroundColor: {json.dumps(setBarTheme(bar_chart_data)["background_color"])},
                    borderColor: {json.dumps(setBarTheme(bar_chart_data)["border_color"])},
                    borderWidth: {json.dumps(setBarTheme(bar_chart_data)["border_width"])}
                }}]
            }},

            options: {{
                animation: false,

                scales: {{
                    y: {{
                        display: false
                    }},

                    x: {{
                        ticks: {{
                            color: "#cccccc",

                            font: {{
                                family: "'Balsamiq Sans', sans-serif",
                                size: 15
                            }}
                        }},

                        grid: {{
                            display: false
                        }}
                    }}
                }},

                plugins: {{
                    legend: {{
                        display: false
                    }},

                    datalabels: {{
                        anchor: "end",
                        align: "bottom",
                        color: "#52cf20",

                        font: {{
                            family: "'Balsamiq Sans', sans-serif",
                            size: 12
                        }},

                        formatter: function(value) {{
                            if(value < 60) return ""

                            else {{
                                const hours = Math.floor(value / 3600)
                                const minutes = Math.floor((value % 3600) / 60)
                                
                                let result = ""

                                result += hours + "h "
                                result += minutes + "m"

                                return result
                            }}
                        }}
                    }}
                }}
            }},
        }}"""

        weekly_activity_chart_data = bar_chart.get_bytes() # Gets The Chart Data

        # Weekly Training Plan Summary Chart

        weekly_training_plan_summary_data = getWeeklyTrainingPlanSummaryData(user.id) # Gets The Weekly Activity Data

        if len(weekly_training_plan_summary_data) > 0:
            favorite_exercise = max(weekly_training_plan_summary_data, key = lambda x: x["elapsed_time"]) # Gets the Exercise From The Weekly Training Plan Summary With Longest Elapsed Time

            # Extracts Data From Weekly Training Plan Summary Data
            doughnut_chart_colors = [one_item["color"] for one_item in weekly_training_plan_summary_data] # Gets Color For Each Exercise
            doughnut_chart_labels = [one_item["exercise"] for one_item in weekly_training_plan_summary_data] # Gets Exercises As Labels
            doughnut_chart_data = [one_item["elapsed_time"] for one_item in weekly_training_plan_summary_data] # Gets Elapsed Time For Each Exercise As Data

            # Generates The Training Plan Summary Chart Image
            doughnut_chart = QuickChart()

            doughnut_chart.version = "3"
            doughnut_chart.width = 250
            doughnut_chart.height = 250
            doughnut_chart.device_pixel_ratio = 2.0
            doughnut_chart.background_color = "transparent"

            doughnut_chart.config = {
                "type": "doughnut",

                "data": {
                    "labels": doughnut_chart_labels,

                    "datasets": [{
                        "data": doughnut_chart_data,
                        "backgroundColor": doughnut_chart_colors,
                        "borderColor": "#cccccc",
                        "borderWidth": 2,
                        "borderRadius": 5,
                        "offset": 10
                    }]
                },

                "options": {
                    "plugins": {
                        "legend": {
                            "display": True,
                            "position": "top",

                            "labels": {
                                "boxWidth": 0,
                                "fontSize": 5,
                                "fontStyle": "bold",
                                "color": "#cccccc",
                                "padding": 5,
                            }
                        },

                        "datalabels": {
                            "display": False
                        }
                    },

                    "cutout": "50%"
                }
            }

            weekly_training_plan_summary_chart_data = doughnut_chart.get_bytes() # Gets The Chart Data

        # Weekly Activity Data
        most_active_day = (max(weekly_activity_data, key = lambda x: x["total_elapsed_time"])).get("day") # Gets The Most Active Day Of Week
        most_active_day_time = (max(weekly_activity_data, key = lambda x: x["total_elapsed_time"])).get("total_elapsed_time") # Gets The Value Of The Most Active Day Of Week
        average_activity_time = sum(bar_chart_data) / len(bar_chart_data) # Gets The Weekly Average Activity Time
        total_activity_time = sum(bar_chart_data) # Gets The Total Activity Time

        # Previous Weekly Activity Data
        previous_weekly_activity_data = getWeeklyActivityData(user, 1) # Gets The Previous Weekly Activity Data
        previous_doughnut_chart_data = [one_item["total_elapsed_time"] for one_item in previous_weekly_activity_data] # Gets Total Elapsed Time For Each Day As Data
        previous_average_activity_time = sum(previous_doughnut_chart_data) / len(previous_doughnut_chart_data) # Gets The Previous Weekly Average Activity Time

        activity_percentage_improvement = ((average_activity_time - previous_average_activity_time) / previous_average_activity_time) * 100 if previous_average_activity_time != 0 else 100 # Gets The Activity Percentage Improvement / Decrease

        # Stores All of the Activity Data
        activity_data = {
            "most_active_day": most_active_day, # Stores The Most Active Day
            "most_active_day_time": most_active_day_time, # Stores The Most Active Day Time
            "average_activity_time": average_activity_time, # Stores The Average Activity Time
            "previous_average_activity_time": previous_average_activity_time, # Stores The Previous Average Activity Time
            "total_activity_time": total_activity_time, # Stores The Total Activity Time
            "activity_percentage_improvement": activity_percentage_improvement, # Stores The Activity Percentage Improvement or Decrease
            "total_activity_amount": getTotalActivityAmount(user.id), # Stores The Total Activity Amount
            "weekly_activity_chart_data": weekly_activity_chart_data, # Stores The Weekly Activity Chart Data
            "weekly_training_plan_summary_chart_data": weekly_training_plan_summary_chart_data, # Stores The Weekly Training Plan Summary Chart Data
            "favorite_exercise": favorite_exercise # Stores The Favorite Exercise
        }

        # One Failing Mailbox Must Not Stop The Report For Everyone Else
        try:
            sendWeeklyReportMail(user, activity_data) # Sends Weekly Report Mail

        except Exception as error:
            captureMessage(f"Could Not Send Weekly Report To User {user.id}: {error}")

    # Sets Message
    message = f"Weekly Report Has Been Sent To {len(users)} User" if len(users) == 1 else f"Weekly Report Has Been Sent To {len(users)} Users"
    captureMessage(message)
    return message

@shared_task(name = "app.tasks.cleanupOldActivities")
def cleanupOldActivities():
    two_weeks_ago = timezone.now() - timedelta(days = 14) # Gets The 2 Weeks Ago Time
    old_activities = Activity.objects.filter(end_time__lt = two_weeks_ago).delete() # Gets And Deletes The Activities Which Are Older Than 2 Weeks
    old_activities_count = old_activities[0]
    
    # Sets Message
    message = f"{old_activities_count} Activity Older Than 2 Weeks Has Been Deleted" if old_activities_count == 1 else f"{old_activities_count} Activities Older Than 2 Weeks Have Been Deleted"
    captureMessage(message)
    return message

@shared_task
def resetActivityStreak():
    two_days_ago = timezone.now() - timedelta(days = 2) # Gets The 2 Days Ago Time

    # Gets The Users With Expired Streaks (2 Days Without Activity)
    users_with_expired_streaks = Users.objects.filter(
        activity_streak__gt = 0,
        last_activity_streak_increase_time__lt = two_days_ago
    )

    users_with_expired_streaks_count = users_with_expired_streaks.count() # Gets The Number Of Users With Expired Streaks

    # Resets The Activity Streak For Every User With Expired Streak
    if users_with_expired_streaks_count > 0:
        users_with_expired_streaks.update(activity_streak = 0)

    # Sets Message
    message = f"{users_with_expired_streaks_count} User Activity Streak Has Been Reset" if users_with_expired_streaks_count == 1 else f"{users_with_expired_streaks_count} Users Activity Streaks Has Been Reset"
    captureMessage(message)
    return message

@shared_task(bind = True)
def compressImage(self, post_media_id, logged_in_user_id):
    try:
        self.update_state(state = "PROGRESS", meta = {"percentage": 10}) # 10%

        media_object = PostMedia.objects.get(id = post_media_id)

        # Idempotency: A Retried / Duplicated Task Must Not Re-Compress (And Delete) An Already Processed File
        if media_object.is_processed:
            return "Image Was Already Processed."
        
        # If The File Was Not Found
        if not media_object.file:
            message = "The Image To Compress Was Not Found."
            raise Exception(message)

        old_file_path = media_object.file.path # Stores The File Path Of The Original File
        original_size = media_object.file.size # Gets The Original Size

        self.update_state(state = "PROGRESS", meta = {"percentage": 50}) # 50%

        with Image.open(media_object.file) as image:
            # Resizes The Image
            max_width = 1920

            if image.width > max_width:
                ratio = max_width / float(image.width)
                new_height = int(float(image.height) * float(ratio))
                image = image.resize((max_width, new_height), Image.Resampling.LANCZOS)

            # Converts The Image To RGB Format
            if image.mode in ("RGBA", "P"):
                image = image.convert("RGB")

            # Image Quality
            logged_in_user = Users.objects.get(id = logged_in_user_id) # Gets The Logged In User
            subscription = None

            if hasattr(logged_in_user, "subscription") and logged_in_user.subscription and logged_in_user.subscription.is_active:
                # Sets The Subscription
                subscription = {
                    "plan": logged_in_user.subscription.plan
                }

            subscription_plan = subscription.get("plan", "free") if subscription else "free"

            quality = 40 # 40% For No Subscribers

            if subscription_plan == "basic":
                quality = 70 # 70% For Subscribers With Basic Plan

            elif subscription_plan == "premium":
                quality = 90 # 90% For Subscribers With Premium Plan
            
            # Stores To Memory
            buffer = io.BytesIO()
            image.save(buffer, format = "JPEG", quality = quality, optimize = True, progressive = True) # Compresses The Image

            compressed_size = buffer.tell() # Gets The Compressed Size
            
            new_file_name = f"IMG-{post_media_id}.jpg"

            # Saves The Data To The Database
            media_object.file.save(new_file_name, ContentFile(buffer.getvalue()), save = False)
            media_object.is_processed = True
            media_object.original_size = original_size # Saves The Original Size
            media_object.compressed_size = compressed_size # Saves The Compressed Size
            media_object.save()

        media_object.file.close()
        
        # Removes Original Image File From Disk
        if os.path.exists(old_file_path):
            os.remove(old_file_path)

        message = "Image Was Successfully Compressed."
        return message
        
    except PostMedia.DoesNotExist:
        message = "Image Does Not Exist."
        raise Exception(message)

    except Exception:
        message = "An Error Occurred During Image Compression."
        raise Exception(message)

@shared_task(bind = True)
def compressVideo(self, logged_in_user_id, post_media_id, custom_thumbnail_path = None):
    try:
        media_object = PostMedia.objects.get(id = post_media_id) # Gets The Media Object

        # Idempotency: A Retried / Duplicated Task Must Not Re-Compress (And Delete) An Already Processed File
        if media_object.is_processed:
            return "Video Was Already Processed."
        
        # If The File Was Not Found
        if not media_object.file:
            message = "The Video To Compress Was Not Found."
            raise Exception(message)

        input_path = media_object.file.path # Gets The Input Path
        old_file_path = input_path # Stores The File Path Of The Original File

        # Thumbnail Generation

        # Custom Thumbnail
        if custom_thumbnail_path and default_storage.exists(custom_thumbnail_path):
            try:
                with default_storage.open(custom_thumbnail_path, "rb") as f:
                    media_object.thumbnail.save(f"THUMB-{post_media_id}.jpg", ContentFile(f.read()), save = False)

                PostMedia.objects.filter(id = post_media_id).update(thumbnail = media_object.thumbnail.name)

                default_storage.delete(custom_thumbnail_path) # Deletes Temporary Thumbnail Path From The Default Storage

            except Exception:
                custom_thumbnail_path = None # Fallback For Default Auto-Generated Thumbnail

        # Auto-Generated Thumbnail
        if not custom_thumbnail_path:
            thumb_temp_path = os.path.join(settings.MEDIA_ROOT, "temp", f"thumb_{post_media_id}.jpg")
            os.makedirs(os.path.dirname(thumb_temp_path), exist_ok = True)

            # Gets The Frame From The First Second Of The Video
            thumb_command = [
                "ffmpeg", "-y", "-ss", "00:00:01", "-i", input_path,
                "-vframes", "1", "-q:v", "2", thumb_temp_path
            ]

            try:
                subprocess.run(thumb_command, check = True, stdout = subprocess.DEVNULL, stderr = subprocess.DEVNULL)

                with open(thumb_temp_path, "rb") as f:
                    media_object.thumbnail.save(f"THUMB-{post_media_id}.jpg", ContentFile(f.read()), save = False)

                PostMedia.objects.filter(id = post_media_id).update(thumbnail = media_object.thumbnail.name)

            except subprocess.CalledProcessError:
                message = "Video Is Shorter Than 1 Second."
                raise Exception(message)

            finally:
                # Removes Temporary Thumbnail Image File From Disk
                if os.path.exists(thumb_temp_path):
                    os.remove(thumb_temp_path)

        # Progress Calculation

        duration_cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", input_path]
        duration_result = subprocess.run(duration_cmd, stdout = subprocess.PIPE, stderr = subprocess.STDOUT)
        total_duration = float(duration_result.stdout.decode().strip())

        # Checks If The Video Has An Audio Stream (Videos Without Audio Must Use The Muted Command, Otherwise The HLS Stream Map Fails)
        audio_cmd = ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", input_path]
        audio_result = subprocess.run(audio_cmd, stdout = subprocess.PIPE, stderr = subprocess.DEVNULL)
        has_audio = bool(audio_result.stdout.decode().strip())

        # Video Scrubber Preview Images Generation

        interval = 5  # Sets Video Scrubber Preview Interval For Every 5 Seconds
        scrubber_preview_width, scrubber_preview_height = 160, 90  # Sets Video Scrubber Preview Resolution
        columns = 5 # Sets Video Scrubber Preview Columns

        total_frames = max(1, math.ceil(total_duration / interval)) # Calculates Total Frames Of Video Scrubber Preview Images
        rows = math.ceil(total_frames / columns) # Gets Video Scrubber Preview Rows

        sprite_filename = f"sprite_{post_media_id}.jpg" # Sets Video Scrubber Preview JPG Filename
        vtt_filename = f"sprite_{post_media_id}.vtt" # Sets Video Scrubber Preview VTT Filename

        sprite_temp_path = os.path.join(settings.MEDIA_ROOT, "temp", sprite_filename) # Sets The Sprite Temporary Path
        vtt_temp_path = os.path.join(settings.MEDIA_ROOT, "temp", vtt_filename) # Sets The VTT Temporary Path

        os.makedirs(os.path.dirname(sprite_temp_path), exist_ok = True)

        # Gets The Sprite Grid Of Video Scrubber Preview Images
        sprite_command = [
            "ffmpeg", "-y", "-i", input_path,
            "-vf", f"fps=1/{interval},scale={scrubber_preview_width}:{scrubber_preview_height},tile={columns}x{rows}",
            sprite_temp_path
        ]

        try:
            subprocess.run(sprite_command, check = True, stdout = subprocess.DEVNULL, stderr = subprocess.DEVNULL)

            # Generates The Web VTT Map (Time On X, Y Coordinates)
            def format_vtt_time(seconds):
                delta = datetime.timedelta(seconds = seconds)
                hours, remainder = divmod(delta.seconds, 3600)
                minutes, secs = divmod(remainder, 60)
                milliseconds = delta.microseconds // 1000

                return f"{hours:02d}:{minutes:02d}:{secs:02d}.{milliseconds:03d}"

            with open(vtt_temp_path, "w") as vtt:
                vtt.write("WEBVTT\n\n")

                for i in range(total_frames):
                    start_time = i * interval
                    end_time = min((i + 1) * interval, total_duration)

                    # Calculates Coordinates In Grid
                    col = i % columns
                    row = i // columns
                    x = col * scrubber_preview_width
                    y = row * scrubber_preview_height

                    vtt.write(f"{format_vtt_time(start_time)} --> {format_vtt_time(end_time)}\n")
                    vtt.write(f"{sprite_filename}#xywh={x},{y},{scrubber_preview_width},{scrubber_preview_height}\n\n")

            with open(sprite_temp_path, "rb") as f:
                media_object.sprite_sheet.save(sprite_filename, ContentFile(f.read()), save = False)

            with open(vtt_temp_path, "rb") as f:
                media_object.vtt_file.save(vtt_filename, ContentFile(f.read()), save = False)

        except Exception as error:
            print(f"Scrubber generation failed for post {post_media_id}: {error}")

        finally:
            # Removes Sprite File From Disk
            if os.path.exists(sprite_temp_path): 
                os.remove(sprite_temp_path)
            
            # Removes VTT File From Disk
            if os.path.exists(vtt_temp_path): 
                os.remove(vtt_temp_path)

        # Video Compression And HLS Video Format Conversion
        
        temp_hls_path = os.path.join(settings.MEDIA_ROOT, "temp", f"hls_{post_media_id}")

        os.makedirs(temp_hls_path, exist_ok = True)
        playlist_path = os.path.join(temp_hls_path, "index.m3u8")
        segment_pattern = os.path.join(temp_hls_path, "v%v_segment_%03d.ts")
        variant_playlist_pattern = os.path.join(temp_hls_path, "v%v_index.m3u8")

        # Video Quality
        logged_in_user = Users.objects.get(id = logged_in_user_id) # Gets The Logged In User
        
        subscription = None # Stores The Subscription

        if hasattr(logged_in_user, "subscription") and logged_in_user.subscription and logged_in_user.subscription.is_active:
            # Sets The Subscription
            subscription = {
                "plan": logged_in_user.subscription.plan
            }

        subscription_plan = subscription.get("plan", "free") if subscription else "free"

        crf_480 = "34" # 34 CRF Quality Of 480p Video Segment For No Subscribers
        crf_720 = "32" # 32 CRF Quality Of 720p Video Segment For No Subscribers
        crf_1080 = "30" # 30 CRF Quality Of 1080p Video Segment For No Subscribers
        audio_bitrate = "96k" # 96k Video's Audio Bitrate For No Subscribers

        if subscription_plan == "basic":
            crf_480 = "28" # 28 CRF Quality Of 480p Video Segment For Subscribers With Basic Plan
            crf_720 = "26" # 26 CRF Quality Of 720p Video Segment For Subscribers With Basic Plan
            crf_1080 = "24" # 24 CRF Quality Of 1080p Video Segment For Subscribers With Basic Plan
            audio_bitrate = "128k" # 128k Video's Audio Bitrate For Subscribers With Basic Plan

        elif subscription_plan == "premium":
            crf_480 = "23" # 23 CRF Quality Of 480p Video Segment For Subscribers With Premium Plan
            crf_720 = "21" # 21 CRF Quality Of 720p Video Segment For Subscribers With Premium Plan
            crf_1080 = "19" # 19 CRF Quality Of 1080p Video Segment For Subscribers With Premium Plan
            audio_bitrate = "192k" # 192k Video's Audio Bitrate For Subscribers With Premium Plan

        # HLS Settings Command
        hls_settings = [
            # HLS Multi-Variant Settings
            "-f", "hls",
            "-hls_time", "4",
            "-hls_playlist_type", "vod",

            # Output For Segments And Playlists
            "-hls_segment_filename", segment_pattern,
            variant_playlist_pattern
        ]

        if media_object.is_muted or not has_audio:
            # FFmpeg Compression And HLS Command For Video Without Audio
            command = [
                "ffmpeg", "-y", "-i", input_path,
                "-progress", "pipe:1",
        
                # Mapping The Video For Each Quality
                "-map", "0:v:0", "-map", "0:v:0", "-map", "0:v:0", 
                "-an",
                
                # 480p (Stream v:0 a a:0)
                "-filter:v:0", "scale=w=-2:h=480", "-c:v:0", "libx264", "-crf:v:0", crf_480, "-preset", "fast",
                
                # 720p (Stream v:1 a a:1)
                "-filter:v:1", "scale=w=-2:h=720", "-c:v:1", "libx264", "-crf:v:1", crf_720, "-preset", "fast",
                
                # 1080p (Stream v:2 a a:2)
                "-filter:v:2", "scale=w=-2:h=1080", "-c:v:2", "libx264", "-crf:v:2", crf_1080, "-preset", "fast",
                
                "-var_stream_map", "v:0 v:1 v:2", # Maps The Video Variants: v:0 With a:0, v:1 With a:1 etc.
                "-master_pl_name", "index.m3u8", # Main Map File For Segments
            ] + hls_settings

        else:
            # FFmpeg Compression And HLS Command For Video With Audio
            command = [
                "ffmpeg", "-y", "-i", input_path,
                "-progress", "pipe:1",
        
                # Mapping The Video For Each Quality
                "-map", "0:v:0", "-map", "0:v:0", "-map", "0:v:0", 
                "-map", "0:a?", "-map", "0:a?", "-map", "0:a?", 
                
                # 480p (Stream v:0 a a:0)
                "-filter:v:0", "scale=w=-2:h=480", "-c:v:0", "libx264", "-crf:v:0", crf_480, "-preset", "fast",
                "-c:a:0", "aac", "-b:a:0", audio_bitrate,
                
                # 720p (Stream v:1 a a:1)
                "-filter:v:1", "scale=w=-2:h=720", "-c:v:1", "libx264", "-crf:v:1", crf_720, "-preset", "fast",
                "-c:a:1", "aac", "-b:a:1", audio_bitrate,
                
                # 1080p (Stream v:2 a a:2)
                "-filter:v:2", "scale=w=-2:h=1080", "-c:v:2", "libx264", "-crf:v:2", crf_1080, "-preset", "fast",
                "-c:a:2", "aac", "-b:a:2", audio_bitrate,
                
                "-var_stream_map", "v:0,a:0 v:1,a:1 v:2,a:2", # Maps The Video Variants: v:0 With a:0, v:1 With a:1 etc.
                "-master_pl_name", "index.m3u8", # Main Map File For Segments
            ] + hls_settings

        process = subprocess.Popen(
            command, 
            stdout = subprocess.PIPE, 
            stderr = subprocess.DEVNULL, 
            universal_newlines = True,
            bufsize = 1
        )

        with process.stdout:
            for one_line in iter(process.stdout.readline, ""):
                one_line = one_line.strip()

                if one_line.startswith("out_time_ms="):
                    try:
                        time_ms_string = one_line.split("=")[1].strip() # Gets The Time In MS In String Format

                        if time_ms_string.isdigit():
                            time_ms = int(time_ms_string) # Gets The Time In MS
                            current_time = time_ms / 1000000.0 # Gets The Current Time
                            percentage = min(99, int((current_time / total_duration) * 100)) # Gets The Percentage

                            self.update_state(state = "PROGRESS", meta={"percentage": percentage})

                    except Exception:
                        pass

        return_code = process.wait()

        if return_code != 0:
            raise subprocess.CalledProcessError(return_code, command)

        original_size = os.path.getsize(input_path) # Gets The Original Size

        # Sums All Of The .ts File Video Segments In The Temp Directory
        compressed_size = sum(
            os.path.getsize(os.path.join(temp_hls_path, f)) 
            for f in os.listdir(temp_hls_path) 
            if os.path.isfile(os.path.join(temp_hls_path, f))
        )

        # Copies The Master Playlist File
        with open(playlist_path, "rb") as f:
            media_object.file.save("index.m3u8", File(f), save = False)
        
        final_hls_path = os.path.dirname(media_object.file.path)
        os.makedirs(final_hls_path, exist_ok = True)

        # Copies All Temp HLS Files (Exept The Master Playlist File)
        for filename in os.listdir(temp_hls_path):
            if filename != "index.m3u8":
                shutil.copy(
                    os.path.join(temp_hls_path, filename), 
                    os.path.join(final_hls_path, filename)
                )

        # Saves The Data To The Database
        media_object.is_processed = True
        media_object.original_size = original_size
        media_object.compressed_size = compressed_size
        media_object.save()

        # Removes Original Video File From Disk
        if os.path.exists(old_file_path):
            os.remove(old_file_path)

        # Removes Temporary Video Files From Disk
        if os.path.exists(temp_hls_path):
            shutil.rmtree(temp_hls_path, ignore_errors = True)

        return "Video Was Successfully Compressed To HLS."

    except PostMedia.DoesNotExist as error:
        message = "Video Does Not Exist."
        raise Exception(message) from error

    except subprocess.CalledProcessError as error:
        message = "FFmpeg Error Occurred During Video Compression."
        raise Exception(message) from error

    except Exception as error:
        message = "An Error Occurred During Video Compression."
        raise Exception(message) from error

@shared_task(bind = True)
def compressImageAttachment(self, chat_attachment_id, logged_in_user_id):
    try:
        self.update_state(state = "PROGRESS", meta = {"percentage": 10}) # 10%

        chat_attachment_object = ChatAttachment.objects.get(id = chat_attachment_id) # Gets The Chat Attachment

        # Idempotency: A Retried / Duplicated Task Must Not Re-Compress (And Delete) An Already Processed File
        if chat_attachment_object.is_processed:
            return "Image Attachment Was Already Processed."
        
        # If The File Was Not Found
        if not chat_attachment_object.file:
            message = "The Image To Compress Was Not Found."
            raise Exception(message)

        old_file_path = chat_attachment_object.file.path # Stores The File Path Of The Original File
        original_size = chat_attachment_object.file.size # Gets The Original Size

        with Image.open(chat_attachment_object.file) as image:
            # Resizes The Image
            max_width = 1920

            if image.width > max_width:
                ratio = max_width / float(image.width)
                new_height = int(float(image.height) * float(ratio))
                image = image.resize((max_width, new_height), Image.Resampling.LANCZOS)

            # Converts The Image To RGB Format
            if image.mode in ("RGBA", "P"):
                image = image.convert("RGB")

            # Image Quality
            logged_in_user = Users.objects.get(id = logged_in_user_id) # Gets The Logged In User
            subscription = None

            if hasattr(logged_in_user, "subscription") and logged_in_user.subscription and logged_in_user.subscription.is_active:
                # Sets The Subscription
                subscription = {
                    "plan": logged_in_user.subscription.plan
                }

            subscription_plan = subscription.get("plan", "free") if subscription else "free"

            quality = 40 # 40% For No Subscribers

            if subscription_plan == "basic":
                quality = 70 # 70% For Subscribers With Basic Plan

            elif subscription_plan == "premium":
                quality = 90 # 90% For Subscribers With Premium Plan
            
            # Stores To Memory
            buffer = io.BytesIO()
            image.save(buffer, format = "JPEG", quality = quality, optimize = True, progressive = True) # Compresses The Image

            compressed_size = buffer.tell() # Gets The Compressed Size
            
            new_file_name = f"IMG-{chat_attachment_id}.jpg"

            chat_attachment_object.file.save(new_file_name, ContentFile(buffer.getvalue()), save = False)

            # Saves The Data To The Database
            chat_attachment_object.file.save(new_file_name, ContentFile(buffer.getvalue()), save = False)
            chat_attachment_object.is_processed = True
            chat_attachment_object.original_size = original_size # Saves The Original Size
            chat_attachment_object.compressed_size = compressed_size # Saves The Compressed Size
            chat_attachment_object.save(update_fields = ["file", "is_processed", "original_size", "compressed_size"]) # Saves The Updated Chat Attachment Object

        chat_attachment_object.file.close()
        
        # Removes Original Image File From Disk
        if os.path.exists(old_file_path):
            os.remove(old_file_path)

        message = "Image Was Successfully Compressed."
        return message
        
    except ChatAttachment.DoesNotExist:
        message = "Image Does Not Exist."
        raise Exception(message)

    except Exception:
        message = "An Error Occurred During Image Compression."
        raise Exception(message)

@shared_task(bind = True)
def compressVideoAttachment(self, logged_in_user_id, chat_attachment_id):
    try:
        chat_attachment_object = ChatAttachment.objects.get(id = chat_attachment_id) # Gets The Chat Attachment

        # Idempotency: A Retried / Duplicated Task Must Not Re-Compress (And Delete) An Already Processed File
        if chat_attachment_object.is_processed:
            return "Video Attachment Was Already Processed."
        
        # If The File Was Not Found
        if not chat_attachment_object.file:
            message = "The Video To Compress Was Not Found."
            raise Exception(message)

        input_path = chat_attachment_object.file.path
        old_file_path = input_path # Stores The File Path Of The Original File

        # Thumbnail Generation

        # Auto-Generated Thumbnail
        thumb_temp_path = os.path.join(settings.MEDIA_ROOT, "temp", f"thumb_{chat_attachment_id}.jpg")
        os.makedirs(os.path.dirname(thumb_temp_path), exist_ok = True)
        
        # Gets The Frame From The First Second Of The Video
        thumb_command = [
            "ffmpeg", "-y", "-ss", "00:00:01", "-i", input_path,
            "-vframes", "1", "-q:v", "2", thumb_temp_path
        ]

        try:
            subprocess.run(thumb_command, check = True, stdout = subprocess.PIPE, stderr = subprocess.PIPE)

            with open(thumb_temp_path, "rb") as f:
                chat_attachment_object.thumbnail.save(f"THUMB-{chat_attachment_id}.jpg", ContentFile(f.read()), save = False)

            ChatAttachment.objects.filter(id = chat_attachment_id).update(thumbnail = chat_attachment_object.thumbnail.name)

        except subprocess.CalledProcessError:
            message = "Video Is Shorter Than 1 Second."
            raise Exception(message)

        finally:
            # Removes Temporary Thumbnail Image File From Disk
            if os.path.exists(thumb_temp_path):
                os.remove(thumb_temp_path)


        # Video Compression

        # Video Quality
        logged_in_user = Users.objects.get(id = logged_in_user_id) # Gets The Logged In User
        subscription = None

        if hasattr(logged_in_user, "subscription") and logged_in_user.subscription and logged_in_user.subscription.is_active:
            # Sets The Subscription
            subscription = {
                "plan": logged_in_user.subscription.plan
            }

        subscription_plan = subscription.get("plan", "free") if subscription else "free"

        crf = "32" # 32 CRF Quality Of Video For No Subscribers
        audio_bitrate = "96k" # 96k Video's Audio Bitrate For No Subscribers

        if subscription_plan == "basic":
            crf = "26" # 26 CRF Quality Of Video For Subscribers With Basic Plan
            audio_bitrate = "128k" # 128k Video's Audio Bitrate For Subscribers With Basic Plan

        elif subscription_plan == "premium":
            crf = "21" # 21 CRF Quality Of Video For Subscribers With Premium Plan
            audio_bitrate = "192k" # 192k Video's Audio Bitrate For Subscribers With Premium Plan

        video_temp_path = os.path.join(settings.MEDIA_ROOT, "temp", f"video_{chat_attachment_id}.mp4")

        # FFmpeg Compression Command For Video With Audio
        command = [
            "ffmpeg", "-y", "-i", input_path,
            "-c:v", "libx264", # Video Codec
            "-crf", crf, # Video Quality
            "-preset", "fast", # Fast Compression
            "-vf", "scale=-2:720",
            "-c:a", "aac", # Audio Codec
            "-b:a", audio_bitrate, # Audio Bitrate
            video_temp_path
        ]

        subprocess.run(command, check = True, stdout = subprocess.PIPE, stderr = subprocess.PIPE)

        original_size = os.path.getsize(input_path) # Gets The Original Size
        compressed_size = os.path.getsize(video_temp_path) # Gets The Compressed Size

        original_extension = Path(input_path).suffix.lower() # Gets The Original Extension
        new_filename = os.path.basename(input_path) # Gets The New Filename
        
        # Converts The File To MP4 Format
        if original_extension != ".mp4":
            new_filename = new_filename.replace(original_extension, ".mp4")

        with open(video_temp_path, "rb") as f:
            chat_attachment_object.file.save(new_filename, ContentFile(f.read()), save = False)

        # Saves The Data To The Database
        chat_attachment_object.is_processed = True
        chat_attachment_object.original_size = original_size
        chat_attachment_object.compressed_size = compressed_size
        chat_attachment_object.save(update_fields = ["is_processed", "original_size", "compressed_size"]) # Saves The Updated Chat Attachment Object

        # Removes Original Video File From Disk
        if os.path.exists(old_file_path) and old_file_path != chat_attachment_object.file.path:
            os.remove(old_file_path)

        # Removes Temporary Video File From Disk
        if os.path.exists(video_temp_path):
            os.remove(video_temp_path)

        message = "Video Was Successfully Compressed."
        return message

    except ChatAttachment.DoesNotExist as error:
        message = "Video Does Not Exist."
        raise Exception(message) from error

    except subprocess.CalledProcessError as error:
        message = "FFmpeg Error Occurred During Video Compression."
        raise Exception(message) from error

    except Exception as error:
        message = "An Error Occurred During Video Compression."
        raise Exception(message) from error

# Function For Get The Subscription Plan Of The User ("free", "basic" Or "premium")
def getSubscriptionPlan(user_id):
    user = Users.objects.select_related("subscription").get(id = user_id) # Gets The User

    if hasattr(user, "subscription") and user.subscription and user.subscription.is_active:
        return user.subscription.plan or "free"

    return "free"

@shared_task(bind = True)
def compressActivityImage(self, activity_media_id, logged_in_user_id):
    try:
        self.update_state(state = "PROGRESS", meta = {"percentage": 10}) # 10%

        media_object = RecordedActivityMedia.objects.select_related("activity").get(id = activity_media_id) # Gets The Activity Media

        # Idempotency: A Retried / Duplicated Task Must Not Re-Compress (And Delete) An Already Processed File
        if media_object.is_processed:
            return "Activity Image Was Already Processed."

        # If The File Was Not Found
        if not media_object.file:
            message = "The Image To Compress Was Not Found."
            raise Exception(message)

        old_file_path = media_object.file.path # Stores The File Path Of The Original File
        original_size = media_object.file.size # Gets The Original Size

        self.update_state(state = "PROGRESS", meta = {"percentage": 50}) # 50%

        with Image.open(media_object.file) as image:
            # Resizes The Image
            max_width = 1920

            if image.width > max_width:
                ratio = max_width / float(image.width)
                new_height = int(float(image.height) * float(ratio))
                image = image.resize((max_width, new_height), Image.Resampling.LANCZOS)

            # Converts The Image To RGB Format
            if image.mode in ("RGBA", "P"):
                image = image.convert("RGB")

            subscription_plan = getSubscriptionPlan(logged_in_user_id) # Gets The Subscription Plan
            quality = 90 if subscription_plan == "premium" else 70 if subscription_plan == "basic" else 40 # 40% For No Subscribers, 70% For Basic, 90% For Premium

            # Stores To Memory
            buffer = io.BytesIO()
            image.save(buffer, format = "JPEG", quality = quality, optimize = True, progressive = True) # Compresses The Image

            compressed_size = buffer.tell() # Gets The Compressed Size

            # Saves The Data To The Database
            media_object.file.save(f"IMG-{activity_media_id}.jpg", ContentFile(buffer.getvalue()), save = False)
            media_object.is_processed = True
            media_object.original_size = original_size # Saves The Original Size
            media_object.compressed_size = compressed_size # Saves The Compressed Size
            media_object.save(update_fields = ["file", "is_processed", "original_size", "compressed_size"])

        media_object.file.close()

        # Removes Original Image File From Disk
        if os.path.exists(old_file_path) and old_file_path != media_object.file.path:
            os.remove(old_file_path)

        return "Activity Image Was Successfully Compressed."

    except RecordedActivityMedia.DoesNotExist as error:
        message = "Activity Image Does Not Exist."
        raise Exception(message) from error

    except Exception as error:
        message = "An Error Occurred During Activity Image Compression."
        raise Exception(message) from error

@shared_task(bind = True)
def compressActivityVideo(self, logged_in_user_id, activity_media_id, custom_thumbnail_path = None):
    try:
        media_object = RecordedActivityMedia.objects.select_related("activity").get(id = activity_media_id) # Gets The Activity Media

        # Idempotency: A Retried / Duplicated Task Must Not Re-Compress (And Delete) An Already Processed File
        if media_object.is_processed:
            return "Activity Video Was Already Processed."

        # If The File Was Not Found
        if not media_object.file:
            message = "The Video To Compress Was Not Found."
            raise Exception(message)

        self.update_state(state = "PROGRESS", meta = {"percentage": 10}) # 10%

        input_path = media_object.file.path # Gets The Input Path
        old_file_path = input_path # Stores The File Path Of The Original File

        # Thumbnail Generation

        # Custom Thumbnail
        if custom_thumbnail_path and default_storage.exists(custom_thumbnail_path):
            try:
                with default_storage.open(custom_thumbnail_path, "rb") as f:
                    media_object.thumbnail.save(f"THUMB-{activity_media_id}.jpg", ContentFile(f.read()), save = False)

                RecordedActivityMedia.objects.filter(id = activity_media_id).update(thumbnail = media_object.thumbnail.name)
                default_storage.delete(custom_thumbnail_path) # Deletes Temporary Thumbnail Path From The Default Storage

            except Exception:
                custom_thumbnail_path = None # Fallback For Default Auto-Generated Thumbnail

        # Auto-Generated Thumbnail
        if not custom_thumbnail_path:
            thumb_temp_path = os.path.join(settings.MEDIA_ROOT, "temp", f"activity_thumb_{activity_media_id}.jpg")
            os.makedirs(os.path.dirname(thumb_temp_path), exist_ok = True)

            # Gets The Frame From The First Second Of The Video
            thumb_command = [
                "ffmpeg", "-y", "-ss", "00:00:01", "-i", input_path,
                "-vframes", "1", "-q:v", "2", thumb_temp_path
            ]

            try:
                subprocess.run(thumb_command, check = True, stdout = subprocess.DEVNULL, stderr = subprocess.DEVNULL)

                with open(thumb_temp_path, "rb") as f:
                    media_object.thumbnail.save(f"THUMB-{activity_media_id}.jpg", ContentFile(f.read()), save = False)

                RecordedActivityMedia.objects.filter(id = activity_media_id).update(thumbnail = media_object.thumbnail.name)

            except subprocess.CalledProcessError:
                message = "Video Is Shorter Than 1 Second."
                raise Exception(message)

            finally:
                # Removes Temporary Thumbnail Image File From Disk
                if os.path.exists(thumb_temp_path):
                    os.remove(thumb_temp_path)

        self.update_state(state = "PROGRESS", meta = {"percentage": 30}) # 30%

        # Video Compression

        subscription_plan = getSubscriptionPlan(logged_in_user_id) # Gets The Subscription Plan
        crf = "21" if subscription_plan == "premium" else "26" if subscription_plan == "basic" else "32" # Video Quality (Lower Is Better)
        audio_bitrate = "192k" if subscription_plan == "premium" else "128k" if subscription_plan == "basic" else "96k" # Video's Audio Bitrate

        video_temp_path = os.path.join(settings.MEDIA_ROOT, "temp", f"activity_video_{activity_media_id}.mp4")

        # FFmpeg Compression Command (Muted Videos Drop The Audio Stream)
        command = [
            "ffmpeg", "-y", "-i", input_path,
            "-c:v", "libx264", # Video Codec
            "-crf", crf, # Video Quality
            "-preset", "fast", # Fast Compression
            "-vf", "scale=-2:'min(720,ih)'", # Max. 720p, Never Upscales
            "-pix_fmt", "yuv420p", # Plays On Every Device
            "-movflags", "+faststart", # Starts Playing Before The Whole File Is Downloaded
        ] + (["-an"] if media_object.is_muted else ["-c:a", "aac", "-b:a", audio_bitrate]) + [video_temp_path]

        try:
            subprocess.run(command, check = True, stdout = subprocess.DEVNULL, stderr = subprocess.DEVNULL)

            original_size = os.path.getsize(input_path) # Gets The Original Size
            compressed_size = os.path.getsize(video_temp_path) # Gets The Compressed Size

            self.update_state(state = "PROGRESS", meta = {"percentage": 90}) # 90%

            with open(video_temp_path, "rb") as f:
                media_object.file.save(f"VID-{activity_media_id}.mp4", ContentFile(f.read()), save = False)

        finally:
            # Removes Temporary Video File From Disk
            if os.path.exists(video_temp_path):
                os.remove(video_temp_path)

        # Saves The Data To The Database
        media_object.is_processed = True
        media_object.original_size = original_size
        media_object.compressed_size = compressed_size
        media_object.save(update_fields = ["file", "is_processed", "original_size", "compressed_size"])

        # Removes Original Video File From Disk
        if os.path.exists(old_file_path) and old_file_path != media_object.file.path:
            os.remove(old_file_path)

        return "Activity Video Was Successfully Compressed."

    except RecordedActivityMedia.DoesNotExist as error:
        message = "Activity Video Does Not Exist."
        raise Exception(message) from error

    except subprocess.CalledProcessError as error:
        message = "FFmpeg Error Occurred During Activity Video Compression."
        raise Exception(message) from error

    except Exception as error:
        message = "An Error Occurred During Activity Video Compression."
        raise Exception(message) from error

@shared_task(bind = True)
def compressChatBackgroundImage(self, chat_settings_id, logged_in_user_id):
    try:
        background_image_object = ChatSettings.objects.get(id = chat_settings_id)

        # Idempotency: A Retried / Duplicated Task Must Not Re-Compress (And Delete) An Already Processed File
        if background_image_object.is_processed:
            return "Chat Background Image Was Already Processed."
        
        # If The File Was Not Found
        if not background_image_object.background_image:
            message = "The Image To Compress Was Not Found."
            raise Exception(message)

        old_file_path = background_image_object.background_image.path # Stores The File Path Of The Original File
        original_size = background_image_object.background_image.size # Gets The Original Size

        self.update_state(state = "PROGRESS", meta = {"percentage": 50}) # 50%

        with Image.open(background_image_object.background_image) as image:
            # Resizes The Image
            max_width = 1920

            if image.width > max_width:
                ratio = max_width / float(image.width)
                new_height = int(float(image.height) * float(ratio))
                image = image.resize((max_width, new_height), Image.Resampling.LANCZOS)

            # Converts The Image To RGB Format
            if image.mode in ("RGBA", "P"):
                image = image.convert("RGB")

            # Image Quality
            logged_in_user = Users.objects.get(id = logged_in_user_id) # Gets The Logged In User
            subscription = None

            if hasattr(logged_in_user, "subscription") and logged_in_user.subscription and logged_in_user.subscription.is_active:
                # Sets The Subscription
                subscription = {
                    "plan": logged_in_user.subscription.plan
                }

            subscription_plan = subscription.get("plan", "free") if subscription else "free"

            quality = 40 # 40% For No Subscribers

            if subscription_plan == "basic":
                quality = 70 # 70% For Subscribers With Basic Plan

            elif subscription_plan == "premium":
                quality = 90 # 90% For Subscribers With Premium Plan
            
            # Stores To Memory
            buffer = io.BytesIO()
            image.save(buffer, format = "JPEG", quality = quality, optimize = True, progressive = True) # Compresses The Image

            compressed_size = buffer.tell() # Gets The Compressed Size
            
            new_file_name = f"IMG-{chat_settings_id}.jpg"

            # Saves The Data To The Database
            background_image_object.background_image.save(new_file_name, ContentFile(buffer.getvalue()), save = False)
            background_image_object.is_processed = True
            background_image_object.original_size = original_size # Saves The Original Size
            background_image_object.compressed_size = compressed_size # Saves The Compressed Size
            background_image_object.save()

        background_image_object.background_image.close()
        
        # Removes Original Image File From Disk
        if os.path.exists(old_file_path):
            os.remove(old_file_path)

        message = "Image Was Successfully Compressed."
        return message
        
    except ChatSettings.DoesNotExist:
        message = "Image Does Not Exist."
        raise Exception(message)

    except Exception:
        message = "An Error Occurred During Image Compression."
        raise Exception(message)