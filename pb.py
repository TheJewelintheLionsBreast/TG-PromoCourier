import asyncio
import json
import random
import os
from datetime import datetime, timedelta
from telethon import TelegramClient, events, utils
from telethon.errors import FloodWaitError, ChannelPrivateError, ChatForbiddenError, PeerFloodError, UserBannedInChannelError
from telethon.sessions import StringSession
from telethon.tl.custom import Button
from telethon.tl.functions.messages import (
    GetDialogFiltersRequest, UpdateDialogFilterRequest,
    SendMessageRequest, SendMediaRequest,
)
from telethon.tl.functions.channels import GetFullChannelRequest, GetParticipantRequest
from telethon.tl.types import MessageEntityCustomEmoji, MessageMediaWebPage, DialogFilter

# ======================
# CONFIG
# ======================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
USER_API_ID = int(os.getenv("USER_API_ID", "0"))
USER_API_HASH = os.getenv("USER_API_HASH", "YOUR_API_HASH_HERE")
USER_SESSION_STRING = os.getenv("USER_SESSION_STRING", "YOUR_SESSION_STRING_HERE")
ALLOWED_USERS = {int(uid.strip()) for uid in os.getenv("ALLOWED_USERS", "0").split(",")}
MY_GROUP_LINK = os.getenv("MY_GROUP_LINK", "https://t.me/YOUR_GROUP")

JOBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scheduled_jobs.json")

# ======================
# CLIENTS
# ======================
bot = TelegramClient("bot_session_promoter", USER_API_ID, USER_API_HASH)
user = TelegramClient(StringSession(USER_SESSION_STRING), USER_API_ID, USER_API_HASH)

# ======================
# HELPERS
# ======================
def safe_title(title): return getattr(title, "text", str(title))
def rand_id(): return random.getrandbits(63)
def create_spinner(step=0):
    spinners = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
    return spinners[step % len(spinners)]

def _extract_msg_id(updates):
    # UpdateShortSentMessage stores msg id directly on 'id'
    if type(updates).__name__ == "UpdateShortSentMessage":
        return updates.id
    if hasattr(updates, "message") and updates.message:
        return updates.message.id
    if hasattr(updates, "get_message"):
        msg = updates.get_message()
        return msg.id if msg else None
    return None

def _resolve_folder(user_input, folders):
    user_input = user_input.strip()
    if user_input.isdigit():
        idx = int(user_input)
        if 1 <= idx <= len(folders):
            return folders[idx - 1]
        return None
    for f in folders:
        if f.lower() == user_input.lower():
            return f
    return None

async def get_folder_peer_ids(folder_name):
    result = await user(GetDialogFiltersRequest())
    target = next((f for f in result.filters if hasattr(f, "title") and safe_title(f.title).lower() == folder_name.lower()), None)
    safe = folder_name.encode('ascii', errors='ignore').decode()
    if not target:
        print(f"[FOLDER] '{safe}' NOT FOUND")
        return set()

    print(f"[FOLDER] Found '{safe}', attrs={[a for a in dir(target) if not a.startswith('_')]}")

    if hasattr(target, "include_peers") and target.include_peers:
        peer_ids = {utils.get_peer_id(p) for p in target.include_peers if p}
        print(f"[FOLDER] include_peers: {len(peer_ids)} peers")
        return peer_ids
    if hasattr(target, "peers") and target.peers:
        peer_ids = {utils.get_peer_id(p) for p in target.peers if p}
        print(f"[FOLDER] peers: {len(peer_ids)} peers")
        return peer_ids

    print(f"[FOLDER] NO PEERS FOUND in folder '{safe}'")
    return set()

async def get_dialogs_in_folder(folder_name):
    peer_ids = await get_folder_peer_ids(folder_name)
    if not peer_ids: return []
    matched = []
    async for d in user.iter_dialogs():
        try: did = utils.get_peer_id(d.input_entity)
        except: did = d.id
        if did in peer_ids: matched.append(d)
    return matched

last_sent_messages = []

async def send_promo_to_chat(chat_id, promo_msg):
    if not promo_msg:
        print(f"[SEND] FAIL: no promo_msg")
        return None
    
    print(f"[SEND] chat_id={chat_id}")
    
    try:
        peer = await user.get_input_entity(chat_id)
        print(f"[SEND] peer={peer}")
    except Exception as e:
        print(f"[SEND] get_input_entity FAILED: {e}")
        raise
    
    text = promo_msg.raw_text or ""
    entities = promo_msg.entities or []
    media = promo_msg.media

    if media and not isinstance(media, MessageMediaWebPage):
        try:
            print(f"[SEND] Trying SendMediaRequest...")
            updates = await user(SendMediaRequest(
                peer=peer,
                media=utils.get_input_media(media),
                message=text,
                entities=entities,
                random_id=rand_id(),
            ))
            msg_id = _extract_msg_id(updates)
            print(f"[SEND] SendMediaRequest OK, msg_id={msg_id}")
            return msg_id
        except Exception as e:
            print(f"[SEND] SendMediaRequest FAILED: {e}")

    try:
        print(f"[SEND] Trying SendMessageRequest...")
        updates = await user(SendMessageRequest(
            peer=peer,
            message=text,
            entities=entities,
            random_id=rand_id(),
            no_webpage=False,
        ))
        msg_id = _extract_msg_id(updates)
        print(f"[SEND] SendMessageRequest OK, msg_id={msg_id}")
        return msg_id
    except Exception as e:
        print(f"[SEND] SendMessageRequest FAILED: {e}")
        return None

async def capture_promo_from_saved():
    msgs = await user.get_messages("me", limit=1)
    if msgs:
        return msgs[0]
    return None

# ======================
# STATE
# ======================
promo_msg = None
selected_folders = set()
awaiting_promo_creation = False
awaiting_folder_selection = False
awaiting_timing_selection = False
awaiting_repeat_interval = False
awaiting_repeat_count = False
awaiting_summary = False
schedule_run_time = None
repeat_interval_seconds = 0
repeat_count = 0
active_broadcasts = 0
promo_queue = []
previous_step = None
abort_broadcast = False

# ======================
# SCHEDULED JOBS
# ======================
def load_scheduled_jobs():
    if os.path.exists(JOBS_FILE):
        try:
            with open(JOBS_FILE, "r") as f:
                return json.load(f)
        except:
            return []
    return []

def save_scheduled_jobs(jobs):
    with open(JOBS_FILE, "w") as f:
        json.dump(jobs, f, indent=2, default=str)

scheduled_jobs = load_scheduled_jobs()

async def process_scheduled_job(job):
    global promo_msg, last_sent_messages
    folder_name = job["folder"]
    dialogs = await get_dialogs_in_folder(folder_name)
    if not dialogs:
        return {"folder": folder_name, "sent": 0, "failed": 0}
    
    if not promo_msg:
        promo_msg = await capture_promo_from_saved()
    if not promo_msg:
        return {"folder": folder_name, "sent": 0, "failed": 0}
    
    result = {"folder": folder_name, "sent": 0, "failed": 0}
    for d in dialogs:
        try:
            msg_id = await send_promo_to_chat(d.id, promo_msg)
            if msg_id is not None:
                result["sent"] += 1
                last_sent_messages.append((d.id, msg_id))
            else:
                result["failed"] += 1
        except FloodWaitError as fw:
            await asyncio.sleep(fw.seconds + 5)
            try:
                msg_id = await send_promo_to_chat(d.id, promo_msg)
                if msg_id is not None:
                    result["sent"] += 1
                    last_sent_messages.append((d.id, msg_id))
                else:
                    result["failed"] += 1
            except:
                result["failed"] += 1
        except:
            result["failed"] += 1
        await asyncio.sleep(1.0 + random.uniform(0, 0.5))
    
    return result

async def check_and_run_scheduled_jobs():
    now = datetime.now()
    to_run = []
    
    for job in scheduled_jobs:
        run_time = datetime.fromisoformat(job["run_time"])
        if run_time <= now and not job.get("completed"):
            to_run.append(job)
    
    if to_run:
        for job in to_run:
            result = await process_scheduled_job(job)
            job["completed"] = True
            job["result"] = result
            
            repeat_int = job.get("repeat_interval")
            repeat_cnt = job.get("repeat_count", 0)
            times_run = job.get("times_run", 0)
            
            if repeat_int and repeat_cnt and times_run < repeat_cnt:
                new_run_time = now + timedelta(seconds=repeat_int)
                new_job = {
                    "user_id": job["user_id"],
                    "folder": job["folder"],
                    "run_time": new_run_time.isoformat(),
                    "promo_data": job.get("promo_data", "Media"),
                    "completed": False,
                    "repeat_interval": repeat_int,
                    "repeat_count": repeat_cnt,
                    "times_run": times_run + 1
                }
                scheduled_jobs.append(new_job)
        
        save_scheduled_jobs(scheduled_jobs)
        
        for job in to_run:
            r = job.get("result", {})
            await bot.send_message(
                job.get("user_id", "me"),
                f"✅ **Broadcast Complete!**\n\n📁 {r.get('folder', job['folder'])}\n✅ {r.get('sent', 0)} | ❌ {r.get('failed', 0)}"
            )

async def scheduler_loop():
    while True:
        await check_and_run_scheduled_jobs()
        await asyncio.sleep(30)

# ======================
# QUEUE
# ======================
def queue_promo(folder_list, msg_obj):
    promo_queue.append({"folders": folder_list, "msg": msg_obj})
    if active_broadcasts == 0:
        process_queue()

def process_queue():
    global active_broadcasts
    if promo_queue and active_broadcasts == 0:
        job = promo_queue.pop(0)
        asyncio.create_task(run_queued_promo(job))

async def run_queued_promo(job):
    global active_broadcasts, promo_msg, last_sent_messages
    active_broadcasts += 1
    promo_msg = job["msg"]
    folders = job["folders"]
    
    # Collect all dialogs from all folders
    all_dialogs = []
    for folder_name in folders:
        dialogs = await get_dialogs_in_folder(folder_name)
        all_dialogs.extend(dialogs)
    
    # Process in batches for better performance
    batch_size = 5
    for i in range(0, len(all_dialogs), batch_size):
        batch = all_dialogs[i:i+batch_size]
        batch_tasks = [send_promo_to_chat(d.id, promo_msg) for d in batch]
        results = await asyncio.gather(*batch_tasks, return_exceptions=True)
        for idx, result in enumerate(results):
            chat_id = batch[idx].id
            if not isinstance(result, Exception) and result is not None:
                last_sent_messages.append((chat_id, result))
        await asyncio.sleep(0.5 + random.uniform(0, 0.3))
    
    active_broadcasts -= 1
    process_queue()

# ======================
# KEYBOARDS
# ======================
def get_start_keyboard():
    return [
        [Button.inline("🔄 Repeat Last Run", b"repeat_last"), Button.inline("📅 Plan Promo Run", b"plan_promo")],
        [Button.url("👥 My Group", MY_GROUP_LINK)],
        [Button.inline("📂 Folder MGMT", b"folder_mgmt"), Button.inline("📊 Scan & Clean", b"scan_menu")],
    ]

def get_plan_promo_keyboard():
    return [
        [Button.inline("✏️ Compose Promo", b"create_promo"), Button.inline("📥 Load Saved Msg", b"plan_saved")],
        [Button.inline("⬅️ Go Back", b"start_over")],
    ]

def get_scan_menu_keyboard():
    return [
        [Button.inline("💀 Scan Dead Chats", b"scan_do_dead"), Button.inline("👑 Scan Admin", b"scan_do_admin")],
        [Button.inline("👥 Scan Groups", b"scan_do_groups"), Button.inline("📺 Scan Channels", b"scan_do_channels")],
        [Button.inline("📏 Scan Size", b"scan_do_size"), Button.inline("🔥 Scan Active", b"scan_do_active")],
        [Button.inline("📖 Scan Help", b"scan_do_help")],
        [Button.inline("🧹 Clean Dead Chats", b"scan_do_clean"), Button.inline("⬅️ Go Back", b"go_back")],
    ]

def get_timing_keyboard():
    return [
        [Button.inline("🚀 Broadcast Now", b"timing_now")],
        [Button.inline("⏰ in 30 min", b"timing_30")],
        [Button.inline("⏰ in 60 min", b"timing_60")],
    ]

def get_repeat_interval_keyboard():
    return [
        [Button.inline("Every 15 min", b"repeat_int_15")],
        [Button.inline("Every 30 min", b"repeat_int_30")],
        [Button.inline("Every 60 min", b"repeat_int_60")],
        [Button.inline("⏩ Don't Repeat", b"repeat_no")],
    ]

def get_repeat_count_keyboard():
    return [
        [Button.inline("2 times", b"repeat_cnt_2")],
        [Button.inline("3 times", b"repeat_cnt_3")],
        [Button.inline("5 times", b"repeat_cnt_5")],
    ]

def get_summary_keyboard():
    return [
        [Button.inline("🚀 Commence Promo Run", b"commence_run")],
        [Button.inline("🏠 Main Menu", b"start_over")],
    ]

def get_folder_keyboard(folders, selected=None):
    selected = selected or set()
    buttons = []
    for f in folders:
        mark = "✅" if f in selected else "⬜"
        buttons.append([Button.inline(f"{mark} 📁 {f}", f"folder_{f}".encode())])
    buttons.append([Button.inline("✅ Confirm Selection", b"confirm_folders")])
    return buttons

FOLDER_MGMT_BANNER = "🐉 LUNA FOREVER 🐉"

def get_folder_mgmt_keyboard():
    return [
        [Button.inline("🔗 Combine", b"fm_combine_mode"), Button.inline("✏️ Rename", b"fm_rename_mode"), Button.inline("🗑️ Remove", b"fm_remove_mode")],
        [Button.inline("🔄 Refresh", b"folder_mgmt"), Button.inline("🏠 Main Menu", b"start_over")],
    ]

# ======================
# COMMANDS
# ======================
@bot.on(events.NewMessage(pattern="/start"))
async def cmd_start(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    global promo_msg, selected_folders, awaiting_folder_action, folder_action_target, folder_combine_sources
    promo_msg = None
    selected_folders = set()
    awaiting_folder_action = None
    folder_action_target = None
    folder_combine_sources = []
    await e.reply(
        "📨 **What would you like to do?**",
        buttons=get_start_keyboard()
    )

@bot.on(events.CallbackQuery)
async def callback_handler(e):
    global promo_msg, selected_folders, awaiting_promo_creation, awaiting_folder_selection, awaiting_timing_selection, awaiting_repeat_interval, awaiting_repeat_count, awaiting_summary, schedule_run_time, repeat_interval_seconds, repeat_count, previous_step, abort_broadcast, last_sent_messages, last_run_folders

    if e.sender_id not in ALLOWED_USERS:
        return

    data = e.data.decode() if isinstance(e.data, bytes) else str(e.data)
    
    if data == "cancel" or data == "start_over":
        promo_msg = None
        selected_folders = set()
        awaiting_promo_creation = False
        awaiting_folder_selection = False
        awaiting_timing_selection = False
        awaiting_repeat_interval = False
        awaiting_repeat_count = False
        awaiting_summary = False
        schedule_run_time = None
        repeat_interval_seconds = 0
        repeat_count = 0
        last_sent_messages = []
        last_run_folders = []
        awaiting_folder_action = None
        folder_action_target = None
        folder_combine_sources = []
        previous_step = None
        await e.edit(
            "📨 **What would you like to do?**",
            buttons=get_start_keyboard()
        )
        return

    if data == "go_back":
        if previous_step == "start":
            await e.edit(
                "📨 **What would you like to do?**",
                buttons=get_start_keyboard()
            )
        elif previous_step == "folder_mgmt":
            await goto_folder_mgmt(e)
        elif previous_step == "folders":
            await goto_folder_selection(e)
        elif previous_step == "timing":
            await goto_timing_selection(e)
        elif previous_step == "repeat_interval":
            await goto_repeat_interval(e)
        elif previous_step == "plan_promo":
            await e.edit(
                "📅 **Plan Promo Run**\n\nChoose how to provide your promo content:",
                buttons=get_plan_promo_keyboard()
            )
        else:
            await e.edit(
                "📨 **What would you like to do?**",
                buttons=get_start_keyboard()
            )
        return

    if data == "abort_run":
        global abort_broadcast
        abort_broadcast = True
        await e.edit(
            "🛑 **Broadcast aborted!**",
            buttons=[[Button.inline("🏠 Main Menu", b"start_over")]]
        )
        return

    if data == "folder_mgmt":
        await goto_folder_mgmt(e)
        return

    if data == "scan_menu":
        await goto_scan_menu(e)
        return

    if data.startswith("scan_do_"):
        action = data[8:]
        await _dispatch_scan_action(e, action)
        return

    if data == "fm_remove_mode":
        awaiting_folder_action = "remove"
        result = await user(GetDialogFiltersRequest())
        folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
        lines = [f"{i+1}. `{f}`" for i, f in enumerate(folders)]
        await e.edit(
            "🗑️ **Remove Folder**\n\nSend the **number** or **exact name** of the folder to remove:\n\n" + "\n".join(lines),
            buttons=[[Button.inline("📂 Back", b"folder_mgmt"), Button.inline("🏠 Main Menu", b"start_over")]]
        )
        return

    if data == "fm_rename_mode":
        awaiting_folder_action = "rename"
        result = await user(GetDialogFiltersRequest())
        folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
        lines = [f"{i+1}. `{f}`" for i, f in enumerate(folders)]
        await e.edit(
            "✏️ **Rename Folder**\n\nSend: `number > new_name`  or  `old_name > new_name`\n\n" + "\n".join(lines),
            buttons=[[Button.inline("📂 Back", b"folder_mgmt"), Button.inline("🏠 Main Menu", b"start_over")]]
        )
        return

    if data == "fm_combine_mode":
        awaiting_folder_action = "combine_select"
        folder_combine_sources = []
        result = await user(GetDialogFiltersRequest())
        folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
        lines = [f"{i+1}. `{f}`" for i, f in enumerate(folders)]
        await e.edit(
            "🔗 **Combine Folders**\n\nSend numbers or names to combine, then a name for the new folder.\nFormat: `1, 2 > NewFolderName`\n\n" + "\n".join(lines),
            buttons=[[Button.inline("📂 Back", b"folder_mgmt"), Button.inline("🏠 Main Menu", b"start_over")]]
        )
        return

    if data == "plan_promo":
        previous_step = "plan_promo"
        await e.edit(
            "📅 **Plan Promo Run**\n\nChoose how to provide your promo content:",
            buttons=get_plan_promo_keyboard()
        )
        return

    if data == "create_promo":
        awaiting_promo_creation = True
        await e.edit(
            "📨 **Send your promo now.**",
            buttons=[[Button.inline("❌ Cancel", b"cancel")]]
        )
        return

    if data == "plan_saved":
        promo_msg = await capture_promo_from_saved()
        if not promo_msg:
            await e.answer("Saved Messages is empty", alert=True)
            return
        previous_step = "plan_promo"
        await e.reply(promo_msg)
        await goto_folder_selection(e)
        return

    if data == "repeat_last":
        if not last_run_folders:
            await e.answer("No previous run to repeat", alert=True)
            return
        if not promo_msg:
            promo_msg = await capture_promo_from_saved()
            if not promo_msg:
                await e.answer("No promo available. Compose one first.", alert=True)
                return
        await e.edit(
            f"🔄 **Repeating last run:**\n\n📁 Folders: `{', '.join(last_run_folders[:5])}`{' and ' + str(len(last_run_folders) - 5) + ' more' if len(last_run_folders) > 5 else ''}\n\nStarting broadcast...",
            buttons=[[Button.inline("🛑 Abort", b"abort_run"), Button.inline("❌ Cancel", b"cancel")]]
        )
        asyncio.create_task(_execute_promo_run(list(last_run_folders), promo_msg))
        return

    if data == "promo_done":
        awaiting_promo_creation = False
        return

    if data == "pull_saved":
        promo_msg = await capture_promo_from_saved()
        if not promo_msg:
            await e.answer("Saved Messages is empty", alert=True)
            return
        previous_step = "start"
        await e.reply(promo_msg)
        await goto_folder_selection(e)
        return
        previous_step = "start"
        try:
            await e.edit(
                "✅ **Promo loaded!** Tap below to select folders.",
                buttons=[[Button.inline("📁 Select Folders", b"goto_folders")]]
            )
        except:
            pass
        await e.reply(promo_msg, buttons=[[Button.inline("📁 Select Folders", b"goto_folders"), Button.inline("⬅️ Go Back", b"go_back")]])
        return

    if data == "goto_folders":
        await goto_folder_selection(e)
        return
    
    if data == "confirm_folders":
        if not selected_folders:
            await e.answer("Select at least one folder", alert=True)
            return
        await goto_timing_selection(e)
        return
    
    if data.startswith("timing_"):
        if not awaiting_timing_selection:
            return
        
        timing = data.replace("timing_", "")
        now = datetime.now()
        
        if timing == "now":
            schedule_run_time = now
        elif timing == "30":
            schedule_run_time = now + timedelta(minutes=30)
        elif timing == "60":
            schedule_run_time = now + timedelta(hours=1)
        else:
            schedule_run_time = now
        
        previous_step = "timing"
        await goto_repeat_interval(e)
        return
    
    if data.startswith("repeat_int_"):
        if not awaiting_repeat_interval:
            return
        
        interval = data.replace("repeat_int_", "")
        repeat_interval_seconds = int(interval) * 60
        
        awaiting_repeat_interval = False
        awaiting_repeat_count = True
        previous_step = "repeat_interval"
        await e.edit(
            f"🔁 **Repeat every {interval} minutes**\n\nHow many times?",
            buttons=get_repeat_count_keyboard() + [
                [Button.inline("⬅️ Go Back", b"go_back"), Button.inline("🏠 Main Menu", b"start_over")]
            ]
        )
        return
    
    if data == "repeat_no":
        repeat_interval_seconds = 0
        repeat_count = 0
        previous_step = "timing"
        await goto_summary(e)
        return
    
    if data.startswith("repeat_cnt_"):
        if not awaiting_repeat_count:
            return
        
        repeat_count = int(data.replace("repeat_cnt_", ""))
        awaiting_repeat_count = False
        await goto_summary(e)
        return
    
    if data == "commence_run":
        folders_list = list(selected_folders)
        last_run_folders = folders_list

        if schedule_run_time <= datetime.now():
            if active_broadcasts > 0:
                queue_promo(folders_list, promo_msg)
                await e.edit(
                    f"📋 **Promo queued!**\n\n📁 Targets: {', '.join(folders_list)}\n⏳ Position: {len(promo_queue)} in queue",
                    buttons=[[Button.inline("🏠 Main Menu", b"start_over")]]
                )
                # Reset state after queuing
                selected_folders = set()
                awaiting_summary = False
                schedule_run_time = None
                return  # Important: return early to prevent double execution
            else:
                status_msg = await e.respond(
                    f"🚀 **Broadcast started!**\n📁 Targets: {', '.join(folders_list)}"
                )
                asyncio.create_task(_execute_promo_run(folders_list, status_msg))
                await e.edit(
                    f"🚀 **Broadcast running...**",
                    buttons=[[Button.inline("🏠 Main Menu", b"start_over")]]
                )
            # Note: Don't clear promo_msg here - let the async task complete first
            # promo_msg = None  # Moved to _execute_promo_run
        else:
            for folder_name in folders_list:
                job = {
                    "user_id": e.sender_id,
                    "folder": folder_name,
                    "run_time": schedule_run_time.isoformat(),
                    "promo_data": promo_msg.raw_text[:100] if promo_msg and promo_msg.raw_text else "Media",
                    "completed": False,
                    "repeat_interval": repeat_interval_seconds,
                    "repeat_count": repeat_count,
                    "times_run": 0
                }
                scheduled_jobs.append(job)
            save_scheduled_jobs(scheduled_jobs)
            
            await e.edit(
                f"✅ **Promo scheduled!**\n\n📁 Targets: {', '.join(folders_list)}\n⏰ {schedule_run_time.strftime('%H:%M')}",
                buttons=[[Button.inline("🏠 Main Menu", b"start_over")]]
            )
        
        # Don't clear promo_msg here - scheduled job needs it
        # promo_msg = None  # Will be cleared when job runs
        selected_folders = set()
        awaiting_summary = False
        schedule_run_time = None
        repeat_interval_seconds = 0
        repeat_count = 0
        return
    
    if data.startswith("folder_"):
        folder_name = data[7:]
        
        if awaiting_folder_selection:
            if folder_name in selected_folders:
                selected_folders.discard(folder_name)
            else:
                selected_folders.add(folder_name)
            
            result = await user(GetDialogFiltersRequest())
            folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
            await e.edit(
                "📁 **Select destination folders.**\n\n"
                f"Selected: {len(selected_folders)} folder(s)",
                buttons=get_folder_keyboard(folders, selected_folders) + [
                    [Button.inline("⬅️ Go Back", b"go_back"), Button.inline("🏠 Main Menu", b"start_over")]
                ]
            )
        return


async def _get_folder_list_text(result):
    folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
    if not folders:
        return None, []
    lines = [f"{i+1}. `{f}`" for i, f in enumerate(folders)]
    return "\n".join(lines), folders

async def goto_folder_mgmt(e):
    global previous_step
    previous_step = "folder_mgmt"
    result = await user(GetDialogFiltersRequest())
    list_text, folders = await _get_folder_list_text(result)
    if not list_text:
        await e.edit("📂 **No folders found.**", buttons=[[Button.inline("🏠 Main Menu", b"start_over")]])
        return
    text = (
        f"{FOLDER_MGMT_BANNER}\n"
        f"📁 **FOLDERS ({len(folders)})**\n\n"
        f"{list_text}\n\n"
        f"Use numbers to reference folders in commands below."
    )
    await e.edit(text, buttons=get_folder_mgmt_keyboard())


async def goto_folder_selection(e):
    global selected_folders, awaiting_folder_selection, previous_step
    
    result = await user(GetDialogFiltersRequest())
    folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
    
    if not folders:
        await e.reply("❌ **No folders found.**")
        return
    
    selected_folders = set()
    awaiting_folder_selection = True
    previous_step = "start"
    await e.reply(
        "📁 **Select destination folders.**",
        buttons=get_folder_keyboard(folders) + [
            [Button.inline("⬅️ Go Back", b"go_back"), Button.inline("🏠 Main Menu", b"start_over")]
        ]
    )


async def goto_timing_selection(e):
    global awaiting_folder_selection, awaiting_timing_selection, previous_step
    
    awaiting_folder_selection = False
    awaiting_timing_selection = True
    previous_step = "folders"
    
    folders_list = list(selected_folders)
    await e.reply(
        f"📡 **Broadcast now, or set up for later?**\n\n📁 Targets: {', '.join(folders_list)}",
        buttons=get_timing_keyboard() + [
            [Button.inline("⬅️ Go Back", b"go_back"), Button.inline("🏠 Main Menu", b"start_over")]
        ]
    )


async def goto_repeat_interval(e):
    global awaiting_timing_selection, awaiting_repeat_interval, previous_step
    awaiting_timing_selection = False
    awaiting_repeat_interval = True
    previous_step = "timing"
    await e.reply("🔁 **Repeat this broadcast?**\n\nAt what intervals?", buttons=get_repeat_interval_keyboard() + [
        [Button.inline("⬅️ Go Back", b"go_back"), Button.inline("🏠 Main Menu", b"start_over")]
    ])


async def goto_summary(e):
    global awaiting_repeat_count, awaiting_summary, schedule_run_time, repeat_interval_seconds, repeat_count, promo_msg, previous_step
    
    awaiting_repeat_count = False
    awaiting_summary = True
    previous_step = "timing"
    
    folders_list = list(selected_folders)
    
    if schedule_run_time <= datetime.now():
        time_text = "Now"
    else:
        time_text = schedule_run_time.strftime("%H:%M")
    
    if repeat_count > 0:
        interval_min = repeat_interval_seconds // 60
        time_text += f"\n🔁 {repeat_count}x every {interval_min} min"
    
    await e.reply(
        f"📋 **Promo Summary**\n\n📁 **Destinations:** {', '.join(folders_list)}\n⏰ **{time_text}**",
        buttons=get_summary_keyboard() + [[Button.inline("⬅️ Go Back", b"go_back")]]
    )


async def _execute_promo_run(folders_list, status_msg):
    global promo_msg, active_broadcasts, abort_broadcast, last_sent_messages
    abort_broadcast = False
    last_sent_messages = []
    step = 0
    
    all_dialogs = []
    for folder_name in folders_list:
        dialogs = await get_dialogs_in_folder(folder_name)
        all_dialogs.extend([(folder_name, d) for d in dialogs])
    
    total = len(all_dialogs)
    if total == 0:
        await status_msg.edit("❌ No chats found.", buttons=[[Button.inline("🏠 Main Menu", b"start_over")]])
        return
    
    sent = 0
    failed = 0
    current_folder = None
    
    # Process in batches of 5 for better performance
    batch_size = 5
    for i in range(0, len(all_dialogs), batch_size):
        if abort_broadcast:
            abort_broadcast = False
            active_broadcasts -= 1
            process_queue()
            promo_msg = None
            selected_folders.clear()
            schedule_run_time = None
            repeat_interval_seconds = 0
            repeat_count = 0
            await status_msg.edit(
                f"🛑 **Broadcast aborted at {i}/{total}**\n\n✅ Sent: {sent} | ❌ Failed: {failed}\n\nUse /undo to delete sent messages.",
                buttons=[[Button.inline("🏠 Main Menu", b"start_over")]]
            )
            return
        
        batch = all_dialogs[i:i+batch_size]
        batch_tasks = []
        
        # Create tasks for all chats in this batch
        for folder_name, d in batch:
            batch_tasks.append(send_promo_to_chat(d.id, promo_msg))
        
        # Update progress display
        if batch:
            current_folder = batch[0][0]
            await status_msg.edit(
                f"🚀 **{current_folder}**\n\n📤 Progress: {i}/{total}\n⏳ {create_spinner(step)}",
                buttons=[[Button.inline("🛑 Abort", b"abort_run")]]
            )
        
        # Execute all tasks in the batch concurrently
        results = await asyncio.gather(*batch_tasks, return_exceptions=True)
        
        # Count successes and failures, track message IDs
        for idx, result in enumerate(results):
            chat_id = batch[idx][1].id
            if isinstance(result, Exception):
                failed += 1
            elif result is not None:
                sent += 1
                last_sent_messages.append((chat_id, result))
            else:
                failed += 1
        
        step += len(batch)
        
        # Update progress after each batch
        cur = min(i + batch_size, len(all_dialogs))
        bar = "█" * (cur * 10 // max(total, 1))
        space = "░" * (10 - cur * 10 // max(total, 1))
        await status_msg.edit(
            f"🚀 **Broadcasting...**\n\n[{bar}{space}]\n📤 {cur}/{total} | ✅ {sent} | ❌ {failed}\n⏳ {create_spinner(step)}",
            buttons=[[Button.inline("🛑 Abort", b"abort_run")]]
        )
        
        # Small delay between batches to avoid overwhelming the server
        await asyncio.sleep(0.5 + random.uniform(0, 0.3))
    
    active_broadcasts -= 1
    process_queue()
    
    # Clear promo_msg after broadcast is done
    promo_msg = None
    
    await status_msg.edit(
        f"✨ **Broadcast Complete!**\n\n✅ Sent: {sent} | ❌ Failed: {failed}\n\nUse /undo to delete sent messages.",
        buttons=[[Button.inline("🏠 Main Menu", b"start_over")]]
    )


@bot.on(events.NewMessage(func=lambda e: e.is_private and not e.text.startswith("/")))
async def handle_text_input(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    global promo_msg, awaiting_promo_creation, previous_step, awaiting_folder_action, folder_action_target, folder_combine_sources

    user_text = e.text.strip()

    if _awaiting_scan_create:
        name = user_text
        scan_type = _awaiting_scan_create["type"]
        top_n = _awaiting_scan_create.get("top_n")

        if scan_type == "all":
            chats = await _get_all_unique_chats()
            if top_n:
                chats = chats[:top_n]
            success, result = await _create_folder_from_chats(name, chats)
        elif scan_type in _scan_cache and _scan_cache[scan_type]:
            if scan_type == "dead":
                chats_list = [d for d, r, det in _scan_cache[scan_type]]
            elif scan_type == "admin":
                chats_list = [d for d, t, r in _scan_cache[scan_type]]
            else:
                chats_list = [d for d, ent in _scan_cache[scan_type]]
            if top_n:
                chats_list = chats_list[:top_n]
            success, result = await _create_folder_from_chats(name, chats_list)
        else:
            await e.reply(f"\u274c No cached scan for `{scan_type}`. Run `/scan {scan_type}` first.")
            _awaiting_scan_create = None
            return

        _awaiting_scan_create = None
        await e.reply(f"{'\u2705' if success else '\u274c'} {result}")
        return

    if awaiting_folder_action == "remove":
        result = await user(GetDialogFiltersRequest())
        folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
        matched = _resolve_folder(user_text, folders)
        if matched:
            old_filter = next((f for f in result.filters if hasattr(f, "title") and safe_title(f.title) == matched), None)
            if old_filter:
                try:
                    await user(UpdateDialogFilterRequest(id=old_filter.id, filter=None))
                    awaiting_folder_action = None
                    await e.reply(f"\U0001f5d1\ufe0f **Removed '{matched}'**", buttons=[[Button.inline("\U0001f4c2 Folder Management", b"folder_mgmt"), Button.inline("\U0001f3e0 Main Menu", b"start_over")]])
                    return
                except Exception as ex:
                    await e.reply(f"\u274c Failed: {ex}")
                    return
        await e.reply(f"\u274c Folder not found. Send the **number** or **exact name**.")
        return

    if awaiting_folder_action == "rename":
        if " > " not in user_text:
            await e.reply("\u274c Format: `old_name > new_name`  or  `1 > new_name`")
            return
        parts = user_text.split(" > ", 1)
        old_name = parts[0].strip()
        new_name = parts[1].strip()
        result = await user(GetDialogFiltersRequest())
        folders = [safe_title(f.title) for f in result.filters if hasattr(f, "title")]
        matched = _resolve_folder(old_name, folders)
        if matched:
            old_filter = next((f for f in result.filters if hasattr(f, "title") and safe_title(f.title) == matched), None)
            if old_filter:
                try:
                    old_filter.title = new_name
                    await user(UpdateDialogFilterRequest(old_filter))
                    awaiting_folder_action = None
                    await e.reply(f"\u2705 **Renamed '{matched}' to '{new_name}'**", buttons=[[Button.inline("\U0001f4c2 Folder Management", b"folder_mgmt"), Button.inline("\U0001f3e0 Main Menu", b"start_over")]])
                    return
                except Exception as ex:
                    await e.reply(f"\u274c Failed: {ex}")
                    return
    await e.reply("\u274c Folder not found.")


# ======================
# SCAN / CREATE SYSTEM
# ======================

# Cached scan results to avoid re-scanning before actions
_scan_cache = {}

async def _get_all_unique_chats():
    result = await user(GetDialogFiltersRequest())
    seen_ids = set()
    unique = []

    for f in result.filters:
        if not hasattr(f, "title"):
            continue
        dialogs = await get_dialogs_in_folder(safe_title(f.title))
        for d in dialogs:
            try:
                pid = utils.get_peer_id(d.input_entity)
            except:
                pid = d.id
            if pid not in seen_ids:
                seen_ids.add(pid)
                unique.append(d)
    return unique

async def _scan_for_dead(chats, progress_cb=None):
    dead = []
    alive = []
    skipped = 0

    for i, d in enumerate(chats):
        if progress_cb:
            await progress_cb(i + 1, len(chats))

        try:
            entity = await user.get_entity(d.input_entity)
            if hasattr(entity, "restricted") and entity.restricted:
                dead.append((d, "restricted", getattr(entity, "restriction_reason", [""])[0] if entity.restriction_reason else "restricted"))
            elif hasattr(entity, "left") and entity.left:
                dead.append((d, "left", "You left or were removed"))
            elif hasattr(entity, "broadcast") and entity.broadcast and hasattr(entity, "participants_count"):
                if entity.participants_count == 0 and getattr(entity, "verified", False) is False:
                    dead.append((d, "suspicious", "Zero members, unverified"))
                else:
                    alive.append((d, entity))
            else:
                alive.append((d, entity))
        except ChannelPrivateError:
            dead.append((d, "private", "Channel is private or you were removed"))
        except ChatForbiddenError:
            dead.append((d, "forbidden", "Access forbidden"))
        except PeerFloodError:
            skipped += 1
            await asyncio.sleep(2)
        except UserBannedInChannelError:
            dead.append((d, "banned", "You are banned from this channel"))
        except Exception as e:
            err_str = str(e).lower()
            if "violated" in err_str or "terms" in err_str or "banned" in err_str:
                dead.append((d, "banned", str(e)[:80]))
            else:
                skipped += 1

        await asyncio.sleep(0.3)

    return dead, alive, skipped

async def _scan_for_admin(chats, progress_cb=None):
    admin_chats = []
    non_admin = []
    skipped = 0

    for i, d in enumerate(chats):
        if progress_cb:
            await progress_cb(i + 1, len(chats))

        try:
            entity = await user.get_entity(d.input_entity)
            if hasattr(entity, "broadcast") and entity.broadcast:
                try:
                    result = await user(GetParticipantRequest(channel=entity, participant="me"))
                    from telethon.tl.types import ChannelParticipantAdmin, ChannelParticipantCreator
                    if isinstance(result.participant, (ChannelParticipantAdmin, ChannelParticipantCreator)):
                        title = entity.title if hasattr(entity, "title") else str(d.id)
                        admin_chats.append((d, title, "admin" if isinstance(result.participant, ChannelParticipantAdmin) else "owner"))
                    else:
                        non_admin.append((d, entity.title if hasattr(entity, "title") else str(d.id)))
                except:
                    non_admin.append((d, entity.title if hasattr(entity, "title") else str(d.id)))
            else:
                non_admin.append((d, entity.title if hasattr(entity, "title") else str(d.id)))
        except Exception:
            skipped += 1

        await asyncio.sleep(0.3)

    return admin_chats, non_admin, skipped

async def _remove_from_all_folders(peer_ids):
    if not peer_ids:
        return 0, 0

    result = await user(GetDialogFiltersRequest())
    removed_total = 0
    failed_total = 0

    for f in result.filters:
        if not hasattr(f, "title") or not f.include_peers:
            continue

        old_peers = list(f.include_peers)
        new_peers = []
        removed = 0

        for p in old_peers:
            try:
                pid = utils.get_peer_id(p)
            except:
                new_peers.append(p)
                continue
            if pid in peer_ids:
                removed += 1
            else:
                new_peers.append(p)

        if removed > 0:
            new_filter = DialogFilter(
                id=f.id,
                title=f.title,
                include_peers=new_peers,
                pinned_peers=getattr(f, "pinned_peers", []),
                exclude_peers=getattr(f, "exclude_peers", []),
            )
            try:
                await user(UpdateDialogFilterRequest(id=f.id, filter=new_filter))
                removed_total += removed
            except:
                failed_total += removed

    return removed_total, failed_total

async def _create_folder_from_chats(name, chats_list, peer_extractor=None):
    peers = []
    seen = set()
    for d in chats_list:
        try:
            if peer_extractor:
                p = peer_extractor(d)
            else:
                p = d.input_entity
            pid = utils.get_peer_id(p)
            if pid not in seen:
                seen.add(pid)
                peers.append(p)
        except:
            pass

    if not peers:
        return False, "No valid chats found."

    result = await user(GetDialogFiltersRequest())
    new_id = max((f.id for f in result.filters if hasattr(f, "id")), default=0) + 1

    new_filter = DialogFilter(
        id=new_id,
        title=name,
        include_peers=peers,
        pinned_peers=[],
        exclude_peers=[],
    )
    await user(UpdateDialogFilterRequest(id=new_id, filter=new_filter))
    return True, f"Folder created: `{name}` with {len(peers)} chats."

async def _show_scan_progress(e, total):
    msg = await e.reply(f"\ud83d\udd0d **Scanning {total} unique chats...**\n\n\u23f3 0/{total} (0%)")
    async def update(current, total):
        pct = int(current / total * 100)
        bar_len = 20
        filled = int(bar_len * current / total)
        bar = "\u2588" * filled + "\u2591" * (bar_len - filled)
        try:
            await msg.edit(f"\ud83d\udd0d **Scanning {total} unique chats...**\n\n\u23f3 {current}/{total} ({pct}%)\n[{bar}]")
        except:
            pass
        await asyncio.sleep(0.1)
    return msg, update

# Inline callback state for scan actions
scan_result_data = {}

async def goto_scan_menu(e):
    global previous_step
    previous_step = "start"
    await e.edit(
        "📊 **Scan & Clean Menu**\n\n"
        "Tap a scan type or use commands:\n"
        "• `/scan dead` → find inaccessible chats\n"
        "• `/scan size` → sort by members\n"
        "• `/scan active` → sort by activity\n"
        "• `/scanhelp` → full reference",
        buttons=get_scan_menu_keyboard()
    )

async def _dispatch_scan_action(e, action):
    mapping = {
        "dead": "dead",
        "admin": "admin",
        "groups": "groups",
        "channels": "channels",
        "size": "size",
        "active": "active",
        "help": None,
        "clean": "clean",
    }

    scan_type = mapping.get(action)

    if action == "help":
        await cmd_scanhelp_inner(e)
        return

    if action == "clean":
        await _run_clean_dead(e)
        return

    if scan_type:
        await e.answer(f"Scanning {scan_type}...")
        await _run_scan(e, scan_type)
    else:
        await e.answer("Unknown scan type", alert=True)

async def _run_scan(e, scan_type):
    global scan_result_data
    scan_result_data = {}

    if scan_type == "dead":
        chats = await _get_all_unique_chats()
        dead, alive, skipped = await _scan_for_dead(chats)
        _scan_cache["dead"] = dead
        if not dead:
            await e.edit(f"✅ **Scan complete!**\n\n🎉 All `{len(alive)}` chats are accessible.\n⏭️ Skipped: {skipped}", buttons=[[Button.inline("📊 Scan Menu", b"scan_menu")]])
            return
        lines = []
        for d, reason, detail in dead[:30]:
            title = getattr(d, "title", None) or getattr(d, "name", None) or str(d.id)
            detail_str = getattr(detail, "reason", None) or str(detail)
            lines.append(f"• `{title}` — {reason}: {detail_str[:60]}")
        result_text = (
            f"⚠️ **Dead Chats: {len(dead)}/{len(chats)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(dead) - 30) + ' more\n\n' if len(dead) > 30 else ''}"
            f"✅ Alive: {len(alive)} | ⏭️ Skipped: {skipped}"
        )
        await e.edit(result_text, buttons=[
            [Button.inline("🧹 Clean Dead", b"scan_do_clean")],
            [Button.inline("📁 Create Folder from Dead", b"scan_create_dead")],
            [Button.inline("📊 Back", b"scan_menu"), Button.inline("🏠 Menu", b"start_over")],
        ])

    elif scan_type == "admin":
        chats = await _get_all_unique_chats()
        admin_chats, non_admin, skipped = await _scan_for_admin(chats)
        _scan_cache["admin"] = admin_chats
        if not admin_chats:
            await e.edit(f"📭 **No admin chats found.**\n\n✅ Scanned {len(non_admin)} chats. Skipped: {skipped}", buttons=[[Button.inline("📊 Scan Menu", b"scan_menu")]])
            return
        lines = []
        for d, title, role in admin_chats[:30]:
            lines.append(f"• `{title}` — {role}")
        result_text = (
            f"👑 **Admin Chats: {len(admin_chats)}/{len(chats)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(admin_chats) - 30) + ' more\n\n' if len(admin_chats) > 30 else ''}"
            f"📋 Non-admin: {len(non_admin)} | ⏭️ Skipped: {skipped}"
        )
        await e.edit(result_text, buttons=[
            [Button.inline("📁 Create Folder from Admin", b"scan_create_admin")],
            [Button.inline("📊 Back", b"scan_menu"), Button.inline("🏠 Menu", b"start_over")],
        ])

    elif scan_type == "groups":
        chats = await _get_all_unique_chats()
        groups = []
        channels = []
        for d in chats:
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "megagroup") and entity.megagroup:
                    groups.append((d, entity))
                elif hasattr(entity, "broadcast") and entity.broadcast:
                    channels.append((d, entity))
                else:
                    groups.append((d, entity))
            except:
                pass
        _scan_cache["groups"] = groups
        lines = []
        for d, g in groups[:30]:
            title = g.title if hasattr(g, "title") else str(g.id)
            members = getattr(g, "participants_count", "N/A")
            lines.append(f"• `{title}` — {members} members")
        result_text = (
            f"👥 **Groups: {len(groups)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(groups) - 30) + ' more\n\n' if len(groups) > 30 else ''}"
            f"📺 Channels: {len(channels)}"
        )
        await e.edit(result_text, buttons=[
            [Button.inline("📁 Create Folder from Groups", b"scan_create_groups")],
            [Button.inline("📊 Back", b"scan_menu"), Button.inline("🏠 Menu", b"start_over")],
        ])

    elif scan_type == "size":
        chats = await _get_all_unique_chats()
        groups = []
        for d in chats:
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "megagroup") and entity.megagroup:
                    groups.append((d, entity))
                elif not (hasattr(entity, "broadcast") and entity.broadcast):
                    groups.append((d, entity))
            except:
                pass
        _scan_cache["size"] = groups
        sorted_groups = sorted(groups, key=lambda x: getattr(x[1], "participants_count", 0) or 0, reverse=True)
        lines = []
        for d, g in sorted_groups[:30]:
            title = g.title if hasattr(g, "title") else str(g.id)
            members = getattr(g, "participants_count", "N/A")
            lines.append(f"• `{title}` — {members} members")
        result_text = (
            f"📏 **Groups by Size: {len(groups)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(sorted_groups) - 30) + ' more\n\n' if len(sorted_groups) > 30 else ''}"
        )
        await e.edit(result_text, buttons=[
            [Button.inline("📁 Folder All", b"scan_create_size"), Button.inline("📁 Top 50", b"scan_create_size_50"), Button.inline("📁 Top 100", b"scan_create_size_100")],
            [Button.inline("📊 Back", b"scan_menu"), Button.inline("🏠 Menu", b"start_over")],
        ])

    elif scan_type == "active":
        chats = await _get_all_unique_chats()
        groups = []
        for d in chats:
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "megagroup") and entity.megagroup:
                    groups.append((d, entity))
                elif not (hasattr(entity, "broadcast") and entity.broadcast):
                    groups.append((d, entity))
            except:
                pass
        _scan_cache["active"] = groups
        sorted_groups = sorted(groups, key=lambda x: getattr(x[1], "date", None) or 0, reverse=True)
        lines = []
        for d, g in sorted_groups[:30]:
            title = g.title if hasattr(g, "title") else str(g.id)
            dt = getattr(g, "date", None)
            ago = "Unknown"
            if dt:
                now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
                diff = now - dt
                if diff.days > 0:
                    ago = f"{diff.days}d ago"
                elif diff.seconds > 3600:
                    ago = f"{diff.seconds // 3600}h ago"
                else:
                    ago = f"{diff.seconds // 60}m ago"
            lines.append(f"• `{title}` — {ago}")
        result_text = (
            f"🔥 **Groups by Activity: {len(groups)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(sorted_groups) - 30) + ' more\n\n' if len(sorted_groups) > 30 else ''}"
        )
        await e.edit(result_text, buttons=[
            [Button.inline("📁 Folder All", b"scan_create_active"), Button.inline("📁 Top 50", b"scan_create_active_50"), Button.inline("📁 Top 100", b"scan_create_active_100")],
            [Button.inline("📊 Back", b"scan_menu"), Button.inline("🏠 Menu", b"start_over")],
        ])

    elif scan_type == "channels":
        chats = await _get_all_unique_chats()
        channels = []
        for d in chats:
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "broadcast") and entity.broadcast:
                    channels.append((d, entity))
            except:
                pass
        _scan_cache["channels"] = channels
        lines = []
        for d, c in channels[:30]:
            title = c.title if hasattr(c, "title") else str(c.id)
            subs = getattr(c, "participants_count", "N/A")
            lines.append(f"• `{title}` — {subs} subscribers")
        result_text = (
            f"📺 **Channels: {len(channels)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(channels) - 30) + ' more' if len(channels) > 30 else ''}"
        )
        await e.edit(result_text, buttons=[
            [Button.inline("📁 Create Folder from Channels", b"scan_create_channels")],
            [Button.inline("📊 Back", b"scan_menu"), Button.inline("🏠 Menu", b"start_over")],
        ])

async def cmd_scanhelp_inner(e):
    await e.edit(
        "📊 **Scan Command Reference**\n\n"
        "**Scans:**\n"
        "`/scan dead` - Find banned/restricted/inaccessible chats\n"
        "`/scan admin` - Find chats where you are admin/owner\n"
        "`/scan groups` - List all group-type chats\n"
        "`/scan channels` - List all channel-type chats\n"
        "`/scan size` - Sort groups by member count (largest first)\n"
        "`/scan active` - Sort groups by recent activity\n\n"
        "**Create folders from scans:**\n"
        "`/scan dead create <name>` - Folder from dead chats\n"
        "`/scan admin create <name>` - Folder from admin chats\n"
        "`/scan groups create <name>` - Folder from all groups\n"
        "`/scan channels create <name>` - Folder from all channels\n"
        "`/scan size create <name>` - Folder from all groups sorted by size\n"
        "`/scan size top50 create <name>` - Top 50 largest groups\n"
        "`/scan active create <name>` - Folder from all active groups\n"
        "`/scan active top50 create <name>` - Top 50 most active\n"
        "`/scan all create <name>` - Folder from ALL unique chats\n\n"
        "**Cleanup:**\n"
        "`/clean dead` - Remove dead chats from all folders\n\n"
        "*Tip: After a scan, use the inline buttons to create a folder without typing.*",
        buttons=[[Button.inline("📊 Scan Menu", b"scan_menu"), Button.inline("🏠 Main Menu", b"start_over")]]
    )

async def _run_clean_dead(e):
    chats = await _get_all_unique_chats()
    msg_text = "🔄 **Scanning for dead chats...**"
    await e.edit(msg_text)
    dead, alive, skipped = await _scan_for_dead(chats)
    peer_ids = set()
    for d, r, det in dead:
        try:
            peer_ids.add(utils.get_peer_id(d.input_entity))
        except:
            pass
    if not peer_ids:
        await e.edit(f"✅ No dead chats found to remove.\n\n✅ Alive: {len(alive)} | ⏭️ Skipped: {skipped}", buttons=[[Button.inline("📊 Scan Menu", b"scan_menu")]])
        return
    removed, failed = await _remove_from_all_folders(peer_ids)
    await e.edit(
        f"✅ **Cleanup complete!**\n\n"
        f"🧹 Removed `{removed}` dead chats from folders.\n"
        f"❌ Failed: {failed}",
        buttons=[[Button.inline("📊 Scan Menu", b"scan_menu"), Button.inline("🏠 Main Menu", b"start_over")]]
    )

@bot.on(events.NewMessage(pattern=r"/scan"))
async def cmd_scan(e):
    print(f"[SCAN] Received: {e.text} from {e.sender_id}")
    if e.sender_id not in ALLOWED_USERS:
        print(f"[SCAN] Not allowed: {e.sender_id}")
        return

    global scan_result_data
    scan_result_data = {}
    args = e.message.text.split(maxsplit=1)
    scan_type = args[1].strip().lower() if len(args) > 1 else None

    if not scan_type:
        chats = await _get_all_unique_chats()
        if not chats:
            return await e.reply("\ud83d\udceD **No chats found in any folder.**")

        return await e.reply(
            f"\ud83d\udcca **Scan Dashboard**\n\n"
            f"\ud83d\udcc1 Found `{len(chats)}` unique chats across all folders.\n\n"
            f"**Scan & Create:**\n"
            f"\u2022 `/scan dead` - Find dead chats \u2192 clean or create folder\n"
            f"\u2022 `/scan admin` - Find admin chats \u2192 create folder\n"
            f"\u2022 `/scan groups` - List groups \u2192 combine into folder\n"
            f"\u2022 `/scan channels` - List channels \u2192 combine into folder\n"
            f"\u2022 `/scan size` - Sort groups by member count \u2192 combine top groups\n"
            f"\u2022 `/scan active` - Sort groups by recent activity \u2192 combine top groups\n\n"
            f"**Quick Actions:**\n"
            f"\u2022 `/clean dead` - Remove dead chats from all folders\n"
            f"\u2022 `/scan all create NewFolder` - Create folder from ALL unique chats\n"
            f"\u2022 `/scan size top50 create <name>` - Top 50 largest groups\n"
            f"\u2022 `/scan active top50 create <name>` - Top 50 most active"
        )

    if scan_type == "dead":
        chats = await _get_all_unique_chats()
        msg, update = await _show_scan_progress(e, len(chats))
        dead, alive, skipped = await _scan_for_dead(chats, update)

        _scan_cache["dead"] = dead

        if not dead:
            await msg.edit(f"\u2705 **Scan complete!**\n\n\ud83c\udf89 All `{len(alive)}` chats are accessible.\n\u26a0\ufe0f Skipped: {skipped}")
            return

        lines = []
        for d, reason, detail in dead[:30]:
            title = getattr(d, "title", None) or getattr(d, "name", None) or str(d.id)
            detail_str = getattr(detail, "reason", None) or str(detail)
            lines.append(f"\u2022 `{title}` \u2014 {reason}: {detail_str[:60]}")

        scan_result_data["dead"] = len(dead)

        result_text = (
            f"\u26a0\ufe0f **Dead Chats: {len(dead)}/{len(chats)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(dead) - 30) + ' more\n\n' if len(dead) > 30 else ''}"
            f"\u2705 Alive: {len(alive)} | \u23ed\ufe0f Skipped: {skipped}"
        )
        await msg.edit(result_text, buttons=[
            [Button.inline("\ud83e\uddf9 Clean Dead", b"scan_clean_dead")],
            [Button.inline("\ud83d\udcc1 Create Folder from Dead", b"scan_create_dead")],
        ])

    elif scan_type == "admin":
        chats = await _get_all_unique_chats()
        msg, update = await _show_scan_progress(e, len(chats))
        admin_chats, non_admin, skipped = await _scan_for_admin(chats, update)

        _scan_cache["admin"] = admin_chats

        if not admin_chats:
            await msg.edit(f"\ud83d\udceD **No admin chats found.**\n\n\u2705 Scanned {len(non_admin)} chats. Skipped: {skipped}")
            return

        lines = []
        for d, title, role in admin_chats[:30]:
            lines.append(f"\u2022 `{title}` \u2014 {role}")

        scan_result_data["admin"] = len(admin_chats)

        result_text = (
            f"\ud83d\udc51 **Admin Chats: {len(admin_chats)}/{len(chats)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(admin_chats) - 30) + ' more\n\n' if len(admin_chats) > 30 else ''}"
            f"\ud83d\udccb Non-admin: {len(non_admin)} | \u23ed\ufe0f Skipped: {skipped}"
        )
        await msg.edit(result_text, buttons=[
            [Button.inline("\ud83d\udcc1 Create Folder from Admin", b"scan_create_admin")],
        ])

    elif scan_type == "groups":
        chats = await _get_all_unique_chats()
        msg, update = await _show_scan_progress(e, len(chats))
        groups = []
        channels = []
        for i, d in enumerate(chats):
            if update:
                await update(i + 1, len(chats))
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "megagroup") and entity.megagroup:
                    groups.append((d, entity))
                elif hasattr(entity, "broadcast") and entity.broadcast:
                    channels.append((d, entity))
                else:
                    groups.append((d, entity))
            except:
                pass

        _scan_cache["groups"] = groups

        lines = []
        for d, g in groups[:30]:
            title = g.title if hasattr(g, "title") else str(g.id)
            members = getattr(g, "participants_count", "N/A")
            lines.append(f"\u2022 `{title}` \u2014 {members} members")

        result_text = (
            f"\ud83d\udc65 **Groups: {len(groups)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(groups) - 30) + ' more\n\n' if len(groups) > 30 else ''}"
            f"\ud83d\udcfa Channels: {len(channels)}\n\n"
            f"**Action:**\n"
            f"\u2022 `/scan groups create <name>` - Combine all {len(groups)} groups into one folder"
        )
        try:
            await msg.edit(result_text)
        except:
            await e.reply(result_text)

    elif scan_type == "size":
        chats = await _get_all_unique_chats()
        msg, update = await _show_scan_progress(e, len(chats))
        groups = []
        for i, d in enumerate(chats):
            if update:
                await update(i + 1, len(chats))
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "megagroup") and entity.megagroup:
                    groups.append((d, entity))
                elif not (hasattr(entity, "broadcast") and entity.broadcast):
                    groups.append((d, entity))
            except:
                pass

        _scan_cache["size"] = groups

        sorted_groups = sorted(groups, key=lambda x: getattr(x[1], "participants_count", 0) or 0, reverse=True)

        lines = []
        for d, g in sorted_groups[:30]:
            title = g.title if hasattr(g, "title") else str(g.id)
            members = getattr(g, "participants_count", "N/A")
            lines.append(f"\u2022 `{title}` \u2014 {members} members")

        result_text = (
            f"\ud83d\udccf **Groups by Size: {len(groups)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(sorted_groups) - 30) + ' more\n\n' if len(sorted_groups) > 30 else ''}"
            f"**Actions:**\n"
            f"\u2022 `/scan size create <name>` - Combine top groups into folder\n"
            f"\u2022 `/scan size top50 create <name>` - Combine top 50 largest into folder"
        )
        try:
            await msg.edit(result_text)
        except:
            await e.reply(result_text)

    elif scan_type == "active":
        chats = await _get_all_unique_chats()
        msg, update = await _show_scan_progress(e, len(chats))
        groups = []
        for i, d in enumerate(chats):
            if update:
                await update(i + 1, len(chats))
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "megagroup") and entity.megagroup:
                    groups.append((d, entity))
                elif not (hasattr(entity, "broadcast") and entity.broadcast):
                    groups.append((d, entity))
            except:
                pass

        _scan_cache["active"] = groups

        sorted_groups = sorted(groups, key=lambda x: getattr(x[1], "date", None) or 0, reverse=True)

        lines = []
        for d, g in sorted_groups[:30]:
            title = g.title if hasattr(g, "title") else str(g.id)
            dt = getattr(g, "date", None)
            ago = "Unknown"
            if dt:
                now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
                diff = now - dt
                if diff.days > 0:
                    ago = f"{diff.days}d ago"
                elif diff.seconds > 3600:
                    ago = f"{diff.seconds // 3600}h ago"
                else:
                    ago = f"{diff.seconds // 60}m ago"
            lines.append(f"\u2022 `{title}` \u2014 {ago}")

        result_text = (
            f"\ud83d\udd25 **Groups by Activity: {len(groups)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(sorted_groups) - 30) + ' more\n\n' if len(sorted_groups) > 30 else ''}"
            f"**Actions:**\n"
            f"\u2022 `/scan active create <name>` - Combine active groups into folder\n"
            f"\u2022 `/scan active top50 create <name>` - Combine top 50 most active"
        )
        try:
            await msg.edit(result_text)
        except:
            await e.reply(result_text)

    elif scan_type == "channels":
        chats = await _get_all_unique_chats()
        msg, update = await _show_scan_progress(e, len(chats))
        channels = []
        groups = []
        for i, d in enumerate(chats):
            if update:
                await update(i + 1, len(chats))
            try:
                entity = await user.get_entity(d.input_entity)
                if hasattr(entity, "broadcast") and entity.broadcast:
                    channels.append((d, entity))
                else:
                    groups.append((d, entity))
            except:
                pass

        _scan_cache["channels"] = channels

        lines = []
        for d, c in channels[:30]:
            title = c.title if hasattr(c, "title") else str(c.id)
            subs = getattr(c, "participants_count", "N/A")
            lines.append(f"\u2022 `{title}` \u2014 {subs} subscribers")

        result_text = (
            f"\ud83d\udcfa **Channels: {len(channels)}**\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"{'...and ' + str(len(channels) - 30) + ' more\n\n' if len(channels) > 30 else ''}"
            f"\ud83d\udc65 Groups: {len(groups)}\n\n"
            f"**Action:**\n"
            f"\u2022 `/scan channels create <name>` - Combine all {len(channels)} channels into one folder"
        )
        try:
            scan_result_data["channels"] = len(channels)
            await msg.edit(result_text, buttons=[
                [Button.inline("\ud83d\udcc1 Create Folder from Channels", b"scan_create_channels")],
            ])
        except:
            await e.reply(result_text, buttons=[
                [Button.inline("\ud83d\udcc1 Create Folder from Channels", b"scan_create_channels")],
            ])

    elif scan_type == "all" and len(args) > 1 and "create" in args[1].lower():
        chats = await _get_all_unique_chats()
        parts = args[1].split(maxsplit=1)
        if len(parts) < 2:
            return await e.reply("\u270f\ufe0f Usage: `/scan all create FolderName`")
        name = parts[1].strip()
        if not name:
            return await e.reply("\u270f\ufe0f Usage: `/scan all create FolderName`")

        success, result = await _create_folder_from_chats(name, chats)
        await e.reply(f"{'\u2705' if success else '\u274c'} {result}")

    else:
        parts = scan_type.split(maxsplit=1)
        scan_cat = parts[0]
        rest = parts[1] if len(parts) > 1 else ""

        if "create" in rest and scan_cat in ("dead", "admin", "groups", "channels", "size", "active"):
            name_part = rest.replace("create", "").strip()
            if not name_part:
                return await e.reply(f"\u270f\ufe0f Usage: `/scan {scan_cat} create FolderName`")

            if scan_cat not in _scan_cache or not _scan_cache[scan_cat]:
                return await e.reply(f"\u274c No cached scan for `{scan_cat}`. Run `/scan {scan_cat}` first.")

            top_n = None
            for prefix in ["top50 ", "top100 ", "top200 ", "top "]:
                if name_part.startswith(prefix):
                    try:
                        top_n = int(prefix.split()[1])
                        name_part = name_part[len(prefix):].strip()
                    except:
                        top_n = None
                        name_part = name_part[len(prefix):].strip()
                    break

            if scan_cat == "dead":
                chats_list = [d for d, r, det in _scan_cache[scan_cat]]
            elif scan_cat == "admin":
                chats_list = [d for d, t, r in _scan_cache[scan_cat]]
            elif scan_cat in ("groups", "channels", "size", "active"):
                chats_list = [d for d, e in _scan_cache[scan_cat]]
            else:
                chats_list = []

            if top_n:
                chats_list = chats_list[:top_n]

            success, result = await _create_folder_from_chats(name_part, chats_list)
            await e.reply(f"{'\u2705' if success else '\u274c'} {result}")

@bot.on(events.NewMessage(pattern="/clean"))
async def cmd_clean(e):
    if e.sender_id not in ALLOWED_USERS:
        return

    args = e.message.text.split(maxsplit=1)
    clean_type = args[1].strip().lower() if len(args) > 1 else None

    if clean_type != "dead":
        return await e.reply(
            f"\ud83e\uddf9 **Clean Folders**\n\n"
            f"\u2022 `/clean dead` - Remove dead/banned chats from all folders"
        )

    msg = await e.reply("\ud83d\udd04 **Scanning before cleanup...**")
    chats = await _get_all_unique_chats()
    dead, alive, skipped = await _scan_for_dead(chats)

    peer_ids_to_remove = set()
    for d, reason, detail in dead:
        try:
            peer_ids_to_remove.add(utils.get_peer_id(d.input_entity))
        except:
            pass

    if not peer_ids_to_remove:
        return await msg.edit(f"\u2705 No dead chats found to remove.")

    await msg.edit(f"\ud83e\uddf9 **Removing {len(peer_ids_to_remove)} dead chats from all folders...**")

    removed, failed = await _remove_from_all_folders(peer_ids_to_remove)

    await msg.edit(
        f"\u2705 **Cleanup complete!**\n\n"
        f"\ud83e\uddf9 Removed `{removed}` dead chats from folders.\n"
        f"\u274c Failed: {failed}"
    )


@bot.on(events.NewMessage(pattern="/scanhelp"))
async def cmd_scanhelp(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    await e.reply(
        "\ud83d\udcca **Scan Command Reference**\n\n"
        "**Scans:**\n"
        "`/scan` - Show dashboard with unique chat count\n"
        "`/scan dead` - Find banned/restricted/inaccessible chats\n"
        "`/scan admin` - Find chats where you are admin/owner\n"
        "`/scan groups` - List all group-type chats\n"
        "`/scan channels` - List all channel-type chats\n"
        "`/scan size` - Sort groups by member count (largest first)\n"
        "`/scan active` - Sort groups by recent activity\n\n"
        "**Create folders from scans:**\n"
        "`/scan dead create <name>` - Folder from dead chats\n"
        "`/scan admin create <name>` - Folder from admin chats\n"
        "`/scan groups create <name>` - Folder from all groups\n"
        "`/scan channels create <name>` - Folder from all channels\n"
        "`/scan size create <name>` - Folder from all groups sorted by size\n"
        "`/scan size top50 create <name>` - Top 50 largest groups\n"
        "`/scan active create <name>` - Folder from all active groups\n"
        "`/scan active top50 create <name>` - Top 50 most active\n"
        "`/scan all create <name>` - Folder from ALL unique chats\n\n"
        "**Cleanup:**\n"
        "`/clean dead` - Remove dead chats from all folders\n\n"
        "*Tip: Run any scan first, then use the inline buttons below it to create a folder without typing the full command.*"
    )



# SCAN CALLBACK HANDLERS
# ======================

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_clean_dead"))
async def cb_scan_clean_dead(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    dead = _scan_cache.get("dead")
    if not dead:
        return await e.answer("Run /scan dead first", alert=True)
    peer_ids = set()
    for d, r, det in dead:
        try:
            peer_ids.add(utils.get_peer_id(d.input_entity))
        except:
            pass
    if not peer_ids:
        return await e.answer("No dead chats to remove", alert=True)
    await e.answer("Removing dead chats...")
    await e.edit(e.text + "\n\n\ud83e\uddf9 *Running cleanup...*", buttons=None)
    removed, failed = await _remove_from_all_folders(peer_ids)
    await e.edit(e.text + f"\n\n\u2705 Removed {removed} dead chats. Failed: {failed}", buttons=None)

async def _await_folder_name(e, scan_type, top_n=None):
    await e.answer("Send the folder name for this scan")
    global _awaiting_scan_create
    _awaiting_scan_create = {"type": scan_type, "top_n": top_n}

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_all"))
async def cb_scan_create_all(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    chats = await _get_all_unique_chats()
    if not chats:
        return await e.answer("No chats found", alert=True)
    await _await_folder_name(e, "all")

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_dead"))
async def cb_scan_create_dead(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "dead" not in _scan_cache or not _scan_cache["dead"]:
        return await e.answer("Run /scan dead first", alert=True)
    await _await_folder_name(e, "dead")

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_admin"))
async def cb_scan_create_admin(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "admin" not in _scan_cache or not _scan_cache["admin"]:
        return await e.answer("Run /scan admin first", alert=True)
    await _await_folder_name(e, "admin")

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_groups"))
async def cb_scan_create_groups(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "groups" not in _scan_cache or not _scan_cache["groups"]:
        return await e.answer("Run /scan groups first", alert=True)
    await _await_folder_name(e, "groups")

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_channels"))
async def cb_scan_create_channels(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "channels" not in _scan_cache or not _scan_cache["channels"]:
        return await e.answer("Run /scan channels first", alert=True)
    await _await_folder_name(e, "channels")

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_size"))
async def cb_scan_create_size(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "size" not in _scan_cache or not _scan_cache["size"]:
        return await e.answer("Run /scan size first", alert=True)
    await _await_folder_name(e, "size")

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_size_50"))
async def cb_scan_create_size_50(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "size" not in _scan_cache or not _scan_cache["size"]:
        return await e.answer("Run /scan size first", alert=True)
    await _await_folder_name(e, "size", top_n=50)

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_size_100"))
async def cb_scan_create_size_100(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "size" not in _scan_cache or not _scan_cache["size"]:
        return await e.answer("Run /scan size first", alert=True)
    await _await_folder_name(e, "size", top_n=100)

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_active"))
async def cb_scan_create_active(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "active" not in _scan_cache or not _scan_cache["active"]:
        return await e.answer("Run /scan active first", alert=True)
    await _await_folder_name(e, "active")

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_active_50"))
async def cb_scan_create_active_50(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "active" not in _scan_cache or not _scan_cache["active"]:
        return await e.answer("Run /scan active first", alert=True)
    await _await_folder_name(e, "active", top_n=50)

@bot.on(events.callbackquery.CallbackQuery(data=b"scan_create_active_100"))
async def cb_scan_create_active_100(e):
    if e.sender_id not in ALLOWED_USERS:
        return
    if "active" not in _scan_cache or not _scan_cache["active"]:
        return await e.answer("Run /scan active first", alert=True)
    await _await_folder_name(e, "active", top_n=100)

# Handle folder name input after inline button press
_awaiting_scan_create = None

# ======================
# RUN
# ======================
async def main():
    print("Starting user client...")
    await user.start()
    print("Starting bot client...")
    await bot.start(bot_token=BOT_TOKEN)
    
    asyncio.create_task(scheduler_loop())
    
    print("PromoCourier is READY!")
    await bot.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())